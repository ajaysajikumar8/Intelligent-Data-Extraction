"""
retention.py — Every original expires (ADR 018, docs/implementation-plan.md "Retention rules").

"Original" means the uploaded file (`fileKey`) AND the stored text (`rawInput`). Only the original is
deleted: extracted fields, status, checks and correction history stay.

  SUCCESS                         deleted 24 hours after reaching SUCCESS (approve / successful retry
                                  restarts a fresh 24-hour clock)
  NEEDS_REVIEW / FAILED / UNMATCHED  deleted 30 days after it first got there; a retry that ends
                                  flagged or failed again keeps the original deadline
  Discarded by the user           deleted immediately

`DocumentLog.originalExpiresAt` holds the deadline (set through `expiry_for` on every state change).
`run_forever()` is an hourly in-process loop started from `main.lifespan`: it purges expired originals
and once a day emails each workspace's owners a digest of flagged originals about to be deleted.
Accepted gap: the loop runs in every process, so run one instance (like the extraction queue); the
bucket lifecycle rule (31 days) is the safety net if the loop stops. All times are UTC.
"""

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import Any

from prisma.models import DocumentLog

from app.core.config import get_settings
from app.core.db import db
from app.core.email import send_email
from app.services import activity, storage

logger = logging.getLogger("app.services.retention")

SUCCESS_RETENTION = timedelta(hours=24)
FLAGGED_RETENTION = timedelta(days=30)
REMINDER_DAYS_BEFORE = 7

IN_FLIGHT = ("PENDING", "PROCESSING")
FLAGGED = ("NEEDS_REVIEW", "FAILED", "UNMATCHED")
# Statuses a user can still act on (review, retry, discard): the only ones worth a reminder.
ACTIONABLE = ("NEEDS_REVIEW", "FAILED")

PURGE_BATCH = 500
_MAX_BATCHES_PER_RUN = 40  # 20k rows per hour; the rest waits for the next tick
_REMINDER_HOUR_UTC = 9
_MAX_DOCS_PER_EMAIL = 50
REMINDER_ACTION = "document.expiry_reminder"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def expiry_for(status: str, current: datetime | None, now: datetime | None = None) -> datetime | None:
    """
    The `originalExpiresAt` a document should have after moving to `status`.

    SUCCESS                          -> now + 24 h (always a fresh clock: approve / successful retry)
    NEEDS_REVIEW / FAILED / UNMATCHED -> `current` if already set (retries keep the first deadline),
                                        else now + 30 days
    PENDING / PROCESSING (or unknown) -> `current` unchanged
    Returned values are timezone-aware UTC.
    """
    now = (now or _utcnow()).astimezone(timezone.utc)
    status = getattr(status, "value", status)  # accept the ExtractionStatus enum too
    if status == "SUCCESS":
        return now + SUCCESS_RETENTION
    if status in FLAGGED:
        return current if current is not None else now + FLAGGED_RETENTION
    return current


# ---------------------------------------------------------------------------
# Deleting originals
# ---------------------------------------------------------------------------

async def delete_original(doc: DocumentLog, now: datetime | None = None) -> bool:
    """
    Delete a document's original now: `rawInput` -> null, `originalDeletedAt` -> now, then the stored
    file and `fileKey` -> null. Extracted data, status and checks are untouched.

    The database is claimed first (only if not in flight and not already deleted), so a concurrent
    retry or a second purge cannot race it. If the file delete then fails, `fileKey` stays set with
    `originalDeletedAt` set; `purge_expired_originals` retries it. Returns False if nothing was claimed
    (in flight or already deleted). Raises only on database errors.
    """
    now = now or _utcnow()
    claimed = await db.documentlog.update_many(
        where={
            "id": doc.id,
            "originalDeletedAt": None,
            "status": {"not_in": list(IN_FLIGHT)},
        },  # type: ignore[arg-type]
        data={"rawInput": None, "originalDeletedAt": now},
    )
    if not claimed:
        return False
    if doc.fileKey:
        await _delete_file(doc.id, doc.fileKey)
    return True


async def _delete_file(document_id: str, key: str) -> bool:
    """Delete the stored file and clear `fileKey`. Never raises; False means try again later."""
    try:
        await storage.get_storage().delete(key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not delete the stored original of document %s (will retry): %s", document_id, exc)
        return False
    await db.documentlog.update_many(where={"id": document_id, "fileKey": key}, data={"fileKey": None})
    return True


async def purge_expired_originals(now: datetime | None = None) -> int:
    """
    Delete every original whose deadline has passed. Never raises. Returns how many were deleted.

    Also: retries file deletes that failed earlier, and gives a deadline to finished documents that
    somehow have none (e.g. crash-recovered INTERRUPTED rows), so no original can be kept forever.
    """
    now = now or _utcnow()
    deleted = 0
    try:
        await _backstop_missing_deadlines(now)

        for _ in range(_MAX_BATCHES_PER_RUN):
            batch = await db.documentlog.find_many(
                where={
                    "originalExpiresAt": {"lte": now},
                    "originalDeletedAt": None,
                    "status": {"not_in": list(IN_FLIGHT)},
                },  # type: ignore[arg-type]
                order={"originalExpiresAt": "asc"},
                take=PURGE_BATCH,
            )
            progress = 0
            for doc in batch:
                try:
                    if await delete_original(doc, now):
                        progress += 1
                except Exception as exc:  # noqa: BLE001 — one bad row must not stop the purge
                    logger.error("Could not delete the original of document %s: %s", doc.id, exc)
            deleted += progress
            if len(batch) < PURGE_BATCH or progress == 0:
                break

        # Files whose delete failed on an earlier run.
        leftovers = await db.documentlog.find_many(
            where={"originalDeletedAt": {"not": None}, "fileKey": {"not": None}},  # type: ignore[arg-type]
            take=PURGE_BATCH,
        )
        for doc in leftovers:
            await _delete_file(doc.id, doc.fileKey or "")
    except Exception as exc:  # noqa: BLE001 — a scheduled job must never crash the loop
        logger.error("Original-document purge failed: %s", exc)

    if deleted:
        logger.info("Deleted %d expired original(s)", deleted)
    return deleted


async def _backstop_missing_deadlines(now: datetime) -> None:
    """Finished documents that still hold an original but have no deadline get the normal one from now."""
    base: dict[str, Any] = {
        "originalExpiresAt": None,
        "originalDeletedAt": None,
        "OR": [{"rawInput": {"not": None}}, {"fileKey": {"not": None}}],
    }
    fixed = await db.documentlog.update_many(
        where={**base, "status": "SUCCESS"},  # type: ignore[arg-type]
        data={"originalExpiresAt": expiry_for("SUCCESS", None, now)},
    )
    fixed += await db.documentlog.update_many(
        where={**base, "status": {"in": list(FLAGGED)}},  # type: ignore[arg-type]
        data={"originalExpiresAt": expiry_for("FAILED", None, now)},
    )
    if fixed:
        logger.warning("Gave %d finished document(s) without a deletion deadline the default one", fixed)


# ---------------------------------------------------------------------------
# Reminders
# ---------------------------------------------------------------------------

async def expiring_documents(
    workspace_id: str | None, start: datetime, end: datetime, take: int | None = None
) -> list[DocumentLog]:
    """Actionable (NEEDS_REVIEW / FAILED) documents whose original is deleted in [start, end)."""
    where: dict[str, Any] = {
        "status": {"in": list(ACTIONABLE)},
        "originalDeletedAt": None,
        "originalExpiresAt": {"gte": start, "lt": end},
    }
    if workspace_id is not None:
        where["workspaceId"] = workspace_id
    return await db.documentlog.find_many(
        where=where,  # type: ignore[arg-type]
        order={"originalExpiresAt": "asc"},
        take=take,
    )


def _label(doc: DocumentLog) -> str:
    """File name, or a short id for pasted text. Never document contents."""
    return doc.fileName or f"Pasted text ({doc.id[:8]})"


def _digest_html(docs: list[DocumentLog], logs_url: str) -> str:
    items = "".join(
        f"<li>{escape(_label(d))}: {'needs review' if d.status == 'NEEDS_REVIEW' else 'failed'}, "
        f"original deleted on {d.originalExpiresAt:%d %b %Y %H:%M} UTC</li>"  # type: ignore[union-attr]
        for d in docs[:_MAX_DOCS_PER_EMAIL]
    )
    more = len(docs) - _MAX_DOCS_PER_EMAIL
    more_html = f"<p>…and {more} more.</p>" if more > 0 else ""
    return (
        "<p>Hi,</p>"
        f"<p>The originals of {len(docs)} document(s) waiting for your attention will be deleted in "
        f"{REMINDER_DAYS_BEFORE} days. Review, retry or discard them before then; the extracted data is kept.</p>"
        f"<ul>{items}</ul>{more_html}"
        f'<p><a href="{escape(logs_url)}">Open the Logs page</a></p>'
        "<p>We keep originals for 24 hours, or 30 days if they need your attention.</p>"
    )


async def send_expiry_reminders(now: datetime | None = None) -> int:
    """
    One email digest per workspace, to its active verified OWNERs, listing NEEDS_REVIEW / FAILED documents
    whose original will be deleted 6–7 days from now. Run once a day. Never raises; returns emails sent.

    A workspace that already got a digest in the last 20 hours is skipped (tracked in the activity log, so
    a restart does not send it twice).
    """
    now = now or _utcnow()
    sent = 0
    try:
        docs = await expiring_documents(
            None, now + timedelta(days=REMINDER_DAYS_BEFORE - 1), now + timedelta(days=REMINDER_DAYS_BEFORE)
        )
        by_workspace: dict[str, list[DocumentLog]] = {}
        for doc in docs:
            by_workspace.setdefault(doc.workspaceId, []).append(doc)

        logs_url = f"{get_settings().FRONTEND_URL.rstrip('/')}/logs"
        for workspace_id, ws_docs in by_workspace.items():
            try:
                already = await db.activitylog.count(
                    where={
                        "workspaceId": workspace_id,
                        "action": REMINDER_ACTION,
                        "createdAt": {"gte": now - timedelta(hours=20)},
                    }
                )
                if already:
                    continue
                owners = await db.user.find_many(
                    where={
                        "workspaceId": workspace_id,
                        "role": "OWNER",
                        "isActive": True,
                        "emailVerifiedAt": {"not": None},
                    }  # type: ignore[arg-type]
                )
                if not owners:
                    continue
                html = _digest_html(ws_docs, logs_url)
                subject = f"{len(ws_docs)} original document(s) will be deleted in {REMINDER_DAYS_BEFORE} days"
                for owner in owners:
                    if await send_email(owner.email, subject, html):
                        sent += 1
                await activity.record(
                    workspace_id, REMINDER_ACTION,
                    f"Reminder sent: the originals of {len(ws_docs)} document(s) will be deleted in {REMINDER_DAYS_BEFORE} days",
                    actor=activity.SYSTEM,
                )
            except Exception as exc:  # noqa: BLE001 — one workspace must not stop the others
                logger.error("Could not send the expiry reminder for workspace %s: %s", workspace_id, exc)
    except Exception as exc:  # noqa: BLE001
        logger.error("Expiry reminders failed: %s", exc)
    return sent


# ---------------------------------------------------------------------------
# Background loop
# ---------------------------------------------------------------------------

async def run_forever(interval_seconds: float = 3600) -> None:
    """
    Hourly: purge expired originals. Daily (first tick at or after 09:00 UTC): send reminders.
    Started by `main.lifespan` as a task and cancelled on shutdown.
    """
    last_reminder_day: date | None = None
    while True:
        await purge_expired_originals()
        now = _utcnow()
        if now.hour >= _REMINDER_HOUR_UTC and last_reminder_day != now.date():
            await send_expiry_reminders(now)
            last_reminder_day = now.date()
        await asyncio.sleep(interval_seconds)
