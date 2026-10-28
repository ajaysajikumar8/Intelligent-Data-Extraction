"""
logs.py — Document extraction audit log API.

Routes
------
  GET    /api/v1/logs/expiring?withinDays=7   flagged documents whose original is deleted soon (banner)
  GET    /api/v1/logs/review-stats?days=30    share of reviewed fields kept as extracted (Overview)
  GET    /api/v1/logs/{document_id}/file      the stored original file (ADR 018)
  DELETE /api/v1/logs/{document_id}/original  "Discard original": delete the file and text now
  GET /api/v1/logs/{document_id}
      Returns the full audit record for a single extraction:
        - raw input text / filename / MIME type
        - extracted JSON (or validation errors)
        - matched template name and version
        - processing duration
        - all outbound webhook delivery attempts (status codes, durations, errors)

Authentication: Bearer JWT or X-API-Key.
"""

import asyncio
import json as json_lib
import logging
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from prisma import Json
from prisma.models import User, Workspace

from typing import Any
from pydantic import BaseModel
from app.api.ingest import check_in_flight
from app.core.auth import get_current_workspace, get_optional_user
from app.core.db import db
from app.models.schemas import (
    DocumentLogDetailResponse,
    DocumentLogResponse,
    ReviewStatsResponse,
    TemplateReviewStats,
    WebhookDeliveryResponse,
)
from app.services import activity, business_checks, extraction_queue, failures, retention, review_stats, storage, webhook_dispatcher
from app.services.extraction_pipeline import validate_correction, workspace_formats

logger = logging.getLogger("app.api.logs")
router = APIRouter()

class CorrectionRequest(BaseModel):
    correctedJson: dict[str, Any]


class ExpiringOriginalResponse(BaseModel):
    """A flagged document whose original is about to be deleted (in-app reminder banner)."""

    id: str
    fileName: str | None
    status: str
    originalExpiresAt: datetime


# Only these are ever served back; anything else is sent as a download, never rendered.
_SERVABLE_MIME_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/webp"}
_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._ -]")


def _safe_filename(name: str | None) -> str:
    """ASCII-only, no quotes/slashes/control characters, so it cannot break out of the header."""
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", name or "").strip(" .")[:120]
    return cleaned or "document"


def _deleted_message(deleted_at: datetime | None) -> str:
    when = f" on {deleted_at:%d %b %Y}" if deleted_at else ""
    return f"The original of this document was deleted{when}. Extracted data is kept; originals are not."


async def _owned_document(document_id: str, workspace: Workspace):
    doc_log = await db.documentlog.find_unique(where={"id": document_id})
    if not doc_log or doc_log.workspaceId != workspace.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document log not found.")
    return doc_log


async def _detail_response(document_id: str) -> DocumentLogDetailResponse:
    doc_log = await db.documentlog.find_unique(where={"id": document_id}, include={"webhookDeliveries": True})
    if not doc_log:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document log not found.")
    return DocumentLogDetailResponse(
        **DocumentLogResponse.model_validate(doc_log).model_dump(),
        webhookDeliveries=[WebhookDeliveryResponse.model_validate(d) for d in (doc_log.webhookDeliveries or [])],
    )


# Declared before the /{document_id} routes so "expiring" is not taken for a document id.
@router.get("/expiring", response_model=list[ExpiringOriginalResponse])
async def list_expiring_originals(
    within_days: int = Query(retention.REMINDER_DAYS_BEFORE, ge=1, le=30, alias="withinDays"),
    workspace: Workspace = Depends(get_current_workspace),
) -> list[ExpiringOriginalResponse]:
    """NEEDS_REVIEW / FAILED documents whose original will be deleted within `withinDays` days, soonest first."""
    now = datetime.now(timezone.utc)
    docs = await retention.expiring_documents(workspace.id, now, now + timedelta(days=within_days), take=200)
    return [
        ExpiringOriginalResponse(
            id=d.id, fileName=d.fileName, status=d.status, originalExpiresAt=d.originalExpiresAt  # type: ignore[arg-type]
        )
        for d in docs
    ]


@router.get("/review-stats", response_model=ReviewStatsResponse)
async def get_review_stats(
    days: int = Query(30, ge=7, le=90),
    workspace: Workspace = Depends(get_current_workspace),
) -> ReviewStatsResponse:
    """How often reviewed values were right as extracted, overall and per template."""
    stats = await review_stats.review_stats(workspace.id, days)
    return ReviewStatsResponse(
        days=stats.days,
        reviewedDocuments=stats.reviewed_documents,
        correctedDocuments=stats.corrected_documents,
        noReviewDocuments=stats.no_review_documents,
        fieldsReviewed=stats.fields.reviewed,
        fieldsUnchanged=stats.fields.unchanged,
        templates=[
            TemplateReviewStats(
                templateId=t.template_id, name=t.name, documents=t.documents,
                fieldsReviewed=t.fields.reviewed, fieldsUnchanged=t.fields.unchanged,
            )
            for t in stats.templates
        ],
    )


@router.get("/{document_id}/file", response_class=Response)
async def get_original_file(
    document_id: str,
    workspace: Workspace = Depends(get_current_workspace),
) -> Response:
    """
    Stream the stored original. Workspace-scoped (404 for anyone else's document); 410 once the
    original was deleted. The frontend fetches it with the auth header and renders it itself.
    """
    doc_log = await _owned_document(document_id, workspace)
    if doc_log.originalDeletedAt:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=_deleted_message(doc_log.originalDeletedAt))
    if not doc_log.fileKey:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No file is stored for this document.")

    try:
        data = await storage.get_storage().get(doc_log.fileKey)
    except storage.FileMissing:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="The original of this document is no longer available.")
    except (storage.StorageError, ValueError) as exc:
        logger.error("Could not read the original of document %s: %s", doc_log.id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The original file could not be loaded right now. Please try again in a minute.",
        )

    servable = doc_log.mimeType in _SERVABLE_MIME_TYPES
    disposition = "inline" if servable else "attachment"
    return Response(
        content=data,
        media_type=doc_log.mimeType if servable else "application/octet-stream",
        headers={
            "Content-Disposition": f'{disposition}; filename="{_safe_filename(doc_log.fileName)}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            # Defence in depth if the response is ever opened directly: no scripts, no same-origin access.
            "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; sandbox",
        },
    )


@router.delete("/{document_id}/original", response_model=DocumentLogDetailResponse)
async def discard_original(
    document_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    current_user: User | None = Depends(get_optional_user),
) -> DocumentLogDetailResponse:
    """
    "Discard original": delete the stored file and text now. Extracted data, status and checks stay.
    Not allowed while the document is being processed (409). Calling it again is a no-op.
    """
    doc_log = await _owned_document(document_id, workspace)
    if doc_log.status in retention.IN_FLIGHT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This document is still being processed. Discard its original once it has finished.",
        )
    if doc_log.originalDeletedAt is None:
        if await retention.delete_original(doc_log):
            await activity.record(
                workspace.id, "document.original_deleted",
                f"Discarded the original of {doc_log.fileName or 'pasted text'}",
                actor=activity.actor_for(current_user), target_type="document", target_id=doc_log.id,
            )
        else:
            # Lost a race with a retry that just started.
            fresh = await _owned_document(document_id, workspace)
            if fresh.originalDeletedAt is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This document is being processed again. Discard its original once it has finished.",
                )
    return await _detail_response(doc_log.id)


@router.get("/{document_id}", response_model=DocumentLogDetailResponse)
async def get_document_audit_log(
    document_id: str,
    workspace: Workspace = Depends(get_current_workspace),
) -> DocumentLogDetailResponse:
    """
    Fetch the full audit trail for a single document extraction.

    Returns the DocumentLog record with:
      - All extraction fields (rawInput, fileName, extractedJson, validationErrors, etc.)
      - Associated webhook delivery attempts (outbound dispatches triggered by this extraction)

    Enforces workspace isolation — a workspace can only access its own document logs.
    """
    doc_log = await db.documentlog.find_unique(
        where={"id": document_id},
        include={"webhookDeliveries": True},
    )

    if not doc_log or doc_log.workspaceId != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document log not found.",
        )

    deliveries = [
        WebhookDeliveryResponse.model_validate(d)
        for d in (doc_log.webhookDeliveries or [])
    ]

    # Build from the model (not field by field) so new columns can never be silently dropped.
    return DocumentLogDetailResponse(
        **DocumentLogResponse.model_validate(doc_log).model_dump(),
        webhookDeliveries=deliveries,
    )

@router.post("/{document_id}/correct", response_model=DocumentLogDetailResponse)
async def correct_document_extraction(
    document_id: str,
    payload: CorrectionRequest,
    workspace: Workspace = Depends(get_current_workspace),
    current_user: User | None = Depends(get_optional_user),
) -> DocumentLogDetailResponse:
    """
    Accept human corrections for a document log (usually one in NEEDS_REVIEW).
    Validates the new JSON, saves an ExtractionCorrection for future AI learning,
    updates the log to SUCCESS, and dispatches the SUCCESS webhook.
    """
    doc_log = await db.documentlog.find_unique(
        where={"id": document_id},
        include={"template": True, "webhookDeliveries": True},
    )

    if not doc_log or doc_log.workspaceId != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document log not found.",
        )

    if not doc_log.template:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot correct a document that has no matched template.",
        )

    # 1. Read dates/amounts with the workspace's preferences, then validate against the schema.
    # A reviewer's choice is final: checks are recorded for the history, but the document is
    # approved even if one still warns (ADR 017).
    schema = doc_log.template.extractionSchema  # type: ignore[attr-defined]
    corrected, checks = business_checks.normalise(schema, payload.correctedJson, workspace_formats(workspace))
    validated_data, errors = validate_correction(doc_log.template, corrected)
    if errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"message": "Corrected JSON violates template schema", "errors": errors},
        )
    disabled = business_checks.disabled_checks(getattr(doc_log.template, "checkSettings", None))
    validated_data, rule_checks = business_checks.verify(schema, validated_data, disabled)  # type: ignore[arg-type]
    checks += rule_checks

    # 2. Only a document waiting for review can be approved or corrected, and only once: the
    # status flip is the claim, so a double-click or a second reviewer cannot dispatch the
    # SUCCESS webhook twice.
    claimed = await db.documentlog.update_many(
        where={"id": doc_log.id, "workspaceId": workspace.id, "status": "NEEDS_REVIEW"},
        data={
            "status": "SUCCESS",
            "extractedJson": Json(validated_data),  # type: ignore[arg-type]
            "validationErrors": Json(None),  # type: ignore[arg-type]
            "checks": Json([c.to_json() for c in checks]),  # type: ignore[arg-type]
            "fingerprint": business_checks.fingerprint(schema, validated_data),  # type: ignore[arg-type]
            # Approved: the original is kept 24 more hours to compare side by side (ADR 018).
            "originalExpiresAt": retention.expiry_for("SUCCESS", doc_log.originalExpiresAt),
        },
    )
    if not claimed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This document is no longer waiting for review.",
        )

    # 3. Record the correction so later extractions on this template can learn from it.
    # Skipped when the reviewer approved the values as they are: an "original == corrected"
    # example teaches nothing and would only use up one of the few prompt slots.
    changed = validated_data != doc_log.extractedJson
    if changed:
        await db.extractioncorrection.upsert(
            where={"documentLogId": doc_log.id},
            data={
                "create": {
                    "documentLogId": doc_log.id,
                    "templateId": doc_log.template.id,
                    "originalJson": json_lib.dumps(doc_log.extractedJson) if doc_log.extractedJson else "{}",
                    "correctedJson": json_lib.dumps(validated_data),
                    "templateVersion": doc_log.template.version,
                    "correctedByUserId": current_user.id if current_user else None,
                },
                "update": {
                    "correctedJson": json_lib.dumps(validated_data),
                    "templateVersion": doc_log.template.version,
                    "correctedByUserId": current_user.id if current_user else None,
                },
            },
        )

    updated_log = await db.documentlog.find_unique(
        where={"id": doc_log.id},
        include={"webhookDeliveries": True},
    )
    label = doc_log.fileName or "pasted text"
    await activity.record(
        workspace.id,
        "document.corrected" if changed else "document.approved",
        f"Reviewed {label} (template \"{doc_log.template.name}\"): "
        + ("values corrected" if changed else "approved as extracted"),
        actor=activity.actor_for(current_user), target_type="document", target_id=doc_log.id,
    )

    # 4. Dispatch the final SUCCESS webhook
    if updated_log:
        asyncio.create_task(webhook_dispatcher.dispatch(updated_log))

    deliveries = [
        WebhookDeliveryResponse.model_validate(d)
        for d in (updated_log.webhookDeliveries or []) # type: ignore[union-attr]
    ]

    return DocumentLogDetailResponse(
        **DocumentLogResponse.model_validate(updated_log).model_dump(),
        webhookDeliveries=deliveries,
    )


@router.post(
    "/{document_id}/retry",
    response_model=DocumentLogResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_failed_document(
    document_id: str,
    workspace: Workspace = Depends(get_current_workspace),
    current_user: User | None = Depends(get_optional_user),
) -> DocumentLogResponse:
    """
    Re-queue a FAILED document that failed for a retryable reason (AI busy, rate limited,
    timeout, restart, unreadable AI output, or a missing/invalid key that was since fixed).

    The same DocumentLog is reused (reset to PENDING) rather than copied: the monthly quota
    is not charged twice and Logs does not fill with duplicates. Uploaded files are read back
    from storage (ADR 018); once the original was deleted (expired or discarded), or for files
    uploaded before originals were stored, the document must be submitted again.
    If the document ran on a specific/matched template, that template is reused (skipping
    classification); otherwise the retry auto-detects again.
    """
    doc_log = await db.documentlog.find_unique(where={"id": document_id})
    if not doc_log or doc_log.workspaceId != workspace.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document log not found.")

    if doc_log.status != "FAILED" or failures.failure_code(doc_log.validationErrors) not in failures.RETRYABLE_CODES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only documents that failed for a temporary reason can be retried.",
        )
    if doc_log.originalDeletedAt:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_deleted_message(doc_log.originalDeletedAt) + " It can't be retried; please submit it again.",
        )
    raw_text = doc_log.rawInput.strip() if doc_log.rawInput and doc_log.rawInput.strip() else None
    if doc_log.fileName and not doc_log.fileKey:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This file was not stored, so the document can't be retried. Please upload it again.",
        )
    if not doc_log.fileName and not raw_text:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Nothing was stored for this document, so it can't be retried. Please submit it again.",
        )

    # Read the file before claiming, so a storage problem leaves the document FAILED and retryable.
    file_bytes: bytes | None = None
    if doc_log.fileKey:
        try:
            file_bytes = await storage.get_storage().get(doc_log.fileKey)
        except storage.FileMissing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The original file is no longer available, so this document can't be retried. Please upload it again.",
            )
        except (storage.StorageError, ValueError) as exc:
            logger.error("Could not read the original of document %s for a retry: %s", doc_log.id, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The original file could not be loaded right now. Please try again in a minute.",
                headers={"Retry-After": "30"},
            )

    await check_in_flight(workspace)
    try:
        extraction_queue.ensure_capacity()
    except extraction_queue.QueueFullError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The extraction service is busy right now. Please try again in a minute.",
            headers={"Retry-After": "30"},
        )

    # Claim the retry atomically so a double-click or two tabs cannot queue the job twice.
    # createdAt is reset: it is the "queued at" time that crash recovery and the in-flight cap use.
    claimed = await db.documentlog.update_many(
        # originalDeletedAt: a purge or discard that won the race makes the retry impossible.
        where={"id": doc_log.id, "workspaceId": workspace.id, "status": "FAILED", "originalDeletedAt": None},
        data={
            "status": "PENDING",
            "validationErrors": Json(None),  # type: ignore[arg-type]
            "progress": Json(None),  # type: ignore[arg-type]
            "processingMs": None,
            "apiKeySource": None,  # re-decided when the retry runs
            "modelUsed": None,
            "createdAt": datetime.now(timezone.utc),
        },
    )
    if not claimed:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This document is already being retried.")

    logger.info("Retrying document %s (workspace %s)", doc_log.id, workspace.id)
    await activity.record(
        workspace.id, "document.retried", f"Retried a failed extraction ({failures.failure_code(doc_log.validationErrors)})",
        actor=activity.actor_for(current_user), target_type="document", target_id=doc_log.id,
    )
    extraction_queue.enqueue(
        doc_log_id=doc_log.id,
        workspace=workspace,
        raw_text=raw_text,
        file_bytes=file_bytes,
        mime_type=doc_log.mimeType if file_bytes is not None else None,
        template_id=doc_log.templateId,
    )

    refreshed = await db.documentlog.find_unique(where={"id": doc_log.id})
    return DocumentLogResponse.model_validate(refreshed)
