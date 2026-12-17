"""
test_originals.py — Original-document storage and expiry (ADR 018).

Storage is a LocalStorage in a pytest tmp dir (the factory is monkeypatched); Gemini is mocked.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from prisma.fields import Json

from app.core.db import db
from app.main import app
from app.services import extraction_queue, retention, storage
from tests.test_ingest import _signup_and_create_template

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture
def local_storage(tmp_path, monkeypatch) -> storage.LocalStorage:
    store = storage.LocalStorage(tmp_path / "originals")
    monkeypatch.setattr(storage, "get_storage", lambda: store)
    return store


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _workspace(client: AsyncClient) -> tuple[dict, str, str]:
    token, _, workspace_id, _, template_id = await _signup_and_create_template(client)
    return {"Authorization": f"Bearer {token}"}, workspace_id, template_id


async def _doc_with_file(store: storage.LocalStorage, workspace_id: str, **extra: object):
    data: dict = {
        "workspace": {"connect": {"id": workspace_id}},
        "source": "MANUAL",
        "status": "NEEDS_REVIEW",
        "fileName": "invoice.pdf",
        "mimeType": "application/pdf",
    }
    data.update(extra)
    doc = await db.documentlog.create(data=data)  # type: ignore[arg-type]
    key = storage.document_key(workspace_id, doc.id)
    await store.put(key, PDF, "application/pdf")
    return await db.documentlog.update(where={"id": doc.id}, data={"fileKey": key})


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_local_storage_put_get_delete(tmp_path):
    store = storage.LocalStorage(tmp_path)
    key = storage.document_key("ws-1", "doc-1")
    assert key == "ws/ws-1/doc-1"

    await store.put(key, b"hello", "application/pdf")
    assert await store.get(key) == b"hello"
    await store.delete(key)
    await store.delete(key)  # idempotent
    with pytest.raises(storage.FileMissing):
        await store.get(key)


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["../etc/passwd", "/etc/passwd", "ws/../../x", "ws/./x", "ws//x", "ws\\x", "", "ws/a b"])
async def test_local_storage_rejects_path_traversal(tmp_path, key):
    store = storage.LocalStorage(tmp_path / "root")
    with pytest.raises(ValueError):
        await store.put(key, b"x", "application/pdf")
    with pytest.raises(ValueError):
        await store.get(key)
    with pytest.raises(ValueError):
        await store.delete(key)
    assert not (tmp_path / "etc").exists()


@pytest.mark.asyncio
async def test_save_original_never_raises(monkeypatch):
    class Broken:
        async def put(self, key, data, content_type):
            raise storage.StorageError("bucket down")

    monkeypatch.setattr(storage, "get_storage", lambda: Broken())
    assert await storage.save_original("ws", "doc", b"x", "application/pdf") is None


# ---------------------------------------------------------------------------
# expiry_for
# ---------------------------------------------------------------------------

NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
EARLIER = datetime(2026, 10, 20, 8, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("status", "current", "expected"),
    [
        ("SUCCESS", None, NOW + timedelta(hours=24)),
        ("SUCCESS", EARLIER, NOW + timedelta(hours=24)),  # approve / retry-success: fresh clock
        ("NEEDS_REVIEW", None, NOW + timedelta(days=30)),
        ("NEEDS_REVIEW", EARLIER, EARLIER),  # a retry keeps the first deadline
        ("FAILED", None, NOW + timedelta(days=30)),
        ("FAILED", EARLIER, EARLIER),
        ("UNMATCHED", None, NOW + timedelta(days=30)),
        ("UNMATCHED", EARLIER, EARLIER),
        ("PENDING", None, None),
        ("PENDING", EARLIER, EARLIER),
        ("PROCESSING", EARLIER, EARLIER),
    ],
)
def test_expiry_for(status, current, expected):
    result = retention.expiry_for(status, current, NOW)
    assert result == expected
    if result is not None:
        assert result.tzinfo is not None


def test_expiry_for_defaults_to_now_in_utc():
    result = retention.expiry_for("SUCCESS", None)
    assert result is not None and result.utcoffset() == timedelta(0)
    assert abs(result - datetime.now(timezone.utc) - timedelta(hours=24)) < timedelta(seconds=5)


# ---------------------------------------------------------------------------
# Ingest + file endpoint
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_ingest_stores_the_file_and_serves_it_workspace_scoped(local_storage, client):
    headers, workspace_id, template_id = await _workspace(client)
    other_headers, *_ = await _workspace(client)
    payload = json.dumps({"vendor_name": "Acme", "invoice_number": "INV-1", "total_amount": 10})

    with patch("app.services.gemini_service.generate_with_file", new=AsyncMock(side_effect=[template_id, payload])):
        res = await client.post(
            "/api/v1/ingest/",
            files={"file": ('in;voice<1>.pdf', PDF, "application/pdf")},
            data={"source": "MANUAL"},
            headers=headers,
        )
        assert res.status_code == 202, res.text
        await extraction_queue.wait_idle()

    doc = await db.documentlog.find_unique(where={"id": res.json()["id"]})
    assert doc is not None and doc.fileKey == f"ws/{workspace_id}/{doc.id}"
    assert await local_storage.get(doc.fileKey) == PDF

    file_res = await client.get(f"/api/v1/logs/{doc.id}/file", headers=headers)
    assert file_res.status_code == 200
    assert file_res.content == PDF
    assert file_res.headers["content-type"] == "application/pdf"
    assert file_res.headers["x-content-type-options"] == "nosniff"
    assert file_res.headers["cache-control"] == "private, no-store"
    assert file_res.headers["content-disposition"] == 'inline; filename="in_voice_1_.pdf"'

    # Another workspace cannot tell it exists.
    assert (await client.get(f"/api/v1/logs/{doc.id}/file", headers=other_headers)).status_code == 404


@pytest.mark.asyncio
async def test_ingest_succeeds_when_storage_fails(monkeypatch, client):
    class Broken:
        async def put(self, key, data, content_type):
            raise storage.StorageError("bucket down")

    monkeypatch.setattr(storage, "get_storage", lambda: Broken())
    headers, _, template_id = await _workspace(client)
    payload = json.dumps({"vendor_name": "Acme", "invoice_number": "INV-1", "total_amount": 10})
    with patch("app.services.gemini_service.generate_with_file", new=AsyncMock(side_effect=[template_id, payload])):
        res = await client.post("/api/v1/ingest/", files={"file": ("a.pdf", PDF, "application/pdf")}, headers=headers)
        assert res.status_code == 202, res.text
        await extraction_queue.wait_idle()
    doc = await db.documentlog.find_unique(where={"id": res.json()["id"]})
    assert doc is not None and doc.fileKey is None


@pytest.mark.asyncio
async def test_file_endpoint_without_file_or_after_deletion(local_storage, client):
    headers, workspace_id, _ = await _workspace(client)
    text_doc = await db.documentlog.create(
        data={"workspace": {"connect": {"id": workspace_id}}, "source": "MANUAL", "status": "SUCCESS", "rawInput": "x"}
    )
    assert (await client.get(f"/api/v1/logs/{text_doc.id}/file", headers=headers)).status_code == 404

    doc = await _doc_with_file(local_storage, workspace_id)
    await retention.delete_original(doc)
    res = await client.get(f"/api/v1/logs/{doc.id}/file", headers=headers)
    assert res.status_code == 410 and "deleted on" in res.json()["detail"]


# ---------------------------------------------------------------------------
# Discard
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_discard_deletes_file_and_text_and_is_recorded(local_storage, client):
    headers, workspace_id, _ = await _workspace(client)
    doc = await _doc_with_file(
        local_storage, workspace_id, rawInput="bank details here",
        extractedJson=Json({"vendor_name": "Acme"}),
    )

    res = await client.delete(f"/api/v1/logs/{doc.id}/original", headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["rawInput"] is None
    assert res.json()["originalDeletedAt"] is not None

    stored = await db.documentlog.find_unique(where={"id": doc.id})
    assert stored is not None
    assert stored.rawInput is None and stored.fileKey is None and stored.originalDeletedAt is not None
    assert stored.extractedJson == {"vendor_name": "Acme"} and stored.status == "NEEDS_REVIEW"
    with pytest.raises(storage.FileMissing):
        await local_storage.get(doc.fileKey)  # type: ignore[arg-type]

    entries = await db.activitylog.find_many(where={"workspaceId": workspace_id, "action": "document.original_deleted"})
    assert len(entries) == 1 and entries[0].targetId == doc.id and "bank" not in entries[0].summary

    # Again: no-op, no second entry.
    assert (await client.delete(f"/api/v1/logs/{doc.id}/original", headers=headers)).status_code == 200
    assert await db.activitylog.count(where={"workspaceId": workspace_id, "action": "document.original_deleted"}) == 1


@pytest.mark.asyncio
async def test_discard_rejected_while_in_flight_and_for_other_workspaces(local_storage, client):
    headers, workspace_id, _ = await _workspace(client)
    other_headers, *_ = await _workspace(client)
    doc = await _doc_with_file(local_storage, workspace_id, status="PROCESSING")

    assert (await client.delete(f"/api/v1/logs/{doc.id}/original", headers=headers)).status_code == 409
    assert (await client.delete(f"/api/v1/logs/{doc.id}/original", headers=other_headers)).status_code == 404
    assert await local_storage.get(doc.fileKey) == PDF  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Purge + reminders
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_purge_deletes_only_expired_finished_originals(local_storage, client):
    _, workspace_id, _ = await _workspace(client)
    now = datetime.now(timezone.utc)
    expired = await _doc_with_file(local_storage, workspace_id, rawInput="t", originalExpiresAt=now - timedelta(minutes=1))
    future = await _doc_with_file(local_storage, workspace_id, rawInput="t", originalExpiresAt=now + timedelta(hours=1))
    in_flight = await _doc_with_file(
        local_storage, workspace_id, status="PROCESSING", rawInput="t", originalExpiresAt=now - timedelta(hours=1)
    )

    await retention.purge_expired_originals()

    gone = await db.documentlog.find_unique(where={"id": expired.id})
    assert gone is not None and gone.rawInput is None and gone.fileKey is None and gone.originalDeletedAt is not None
    with pytest.raises(storage.FileMissing):
        await local_storage.get(expired.fileKey)  # type: ignore[arg-type]
    for kept in (future, in_flight):
        row = await db.documentlog.find_unique(where={"id": kept.id})
        assert row is not None and row.rawInput == "t" and row.originalDeletedAt is None
        assert await local_storage.get(kept.fileKey) == PDF  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_purge_gives_finished_documents_without_a_deadline_one(local_storage, client):
    _, workspace_id, _ = await _workspace(client)
    doc = await db.documentlog.create(
        data={"workspace": {"connect": {"id": workspace_id}}, "source": "MANUAL", "status": "FAILED", "rawInput": "t"}
    )
    await retention.purge_expired_originals()
    row = await db.documentlog.find_unique(where={"id": doc.id})
    assert row is not None and row.originalExpiresAt is not None and row.rawInput == "t"


@pytest.mark.asyncio
async def test_expiring_endpoint_and_reminder_digest(local_storage, client):
    headers, workspace_id, _ = await _workspace(client)
    now = datetime.now(timezone.utc)
    soon = await _doc_with_file(local_storage, workspace_id, originalExpiresAt=now + timedelta(days=6, hours=12))
    await _doc_with_file(local_storage, workspace_id, originalExpiresAt=now + timedelta(days=20))
    await _doc_with_file(local_storage, workspace_id, status="SUCCESS", originalExpiresAt=now + timedelta(hours=3))

    res = await client.get("/api/v1/logs/expiring?withinDays=7", headers=headers)
    assert res.status_code == 200, res.text
    assert [d["id"] for d in res.json()] == [soon.id]
    assert res.json()[0]["fileName"] == "invoice.pdf"

    owner = await db.user.find_first(where={"workspaceId": workspace_id})
    assert owner is not None
    await db.user.update(where={"id": owner.id}, data={"role": "OWNER", "emailVerifiedAt": now})

    mock = AsyncMock(return_value=True)
    with patch("app.services.retention.send_email", new=mock):
        await retention.send_expiry_reminders(now)
        mine = [c for c in mock.await_args_list if c.args[0] == owner.email]
        assert len(mine) == 1
        html = mine[0].args[2]
        assert "invoice.pdf" in html and "/logs" in html

        # A second run the same day sends nothing new to this workspace.
        await retention.send_expiry_reminders(now)
        assert len([c for c in mock.await_args_list if c.args[0] == owner.email]) == 1


# ---------------------------------------------------------------------------
# Retry of file documents
# ---------------------------------------------------------------------------

async def _failed_file_doc(store, workspace_id: str, template_id: str, **extra: object):
    return await _doc_with_file(
        store, workspace_id, status="FAILED",
        validationErrors=Json({"error": "failed", "code": "AI_BUSY"}),
        template={"connect": {"id": template_id}}, **extra,
    )


@pytest.mark.asyncio
async def test_retry_of_a_file_document_reads_it_from_storage(local_storage, client):
    headers, workspace_id, template_id = await _workspace(client)
    deadline = datetime.now(timezone.utc) + timedelta(days=20)
    doc = await _failed_file_doc(local_storage, workspace_id, template_id, originalExpiresAt=deadline)

    payload = json.dumps({"vendor_name": "Acme", "invoice_number": "INV-7", "total_amount": 7})
    mock = AsyncMock(side_effect=[payload])
    with patch("app.services.gemini_service.generate_with_file", new=mock):
        res = await client.post(f"/api/v1/logs/{doc.id}/retry", headers=headers)
        assert res.status_code == 202, res.text
        await extraction_queue.wait_idle()

    assert mock.await_count == 1
    call = mock.await_args
    assert PDF in call.args or call.kwargs.get("file_bytes") == PDF
    final = await db.documentlog.find_unique(where={"id": doc.id})
    assert final is not None and final.status not in ("PENDING", "PROCESSING", "FAILED")


@pytest.mark.asyncio
async def test_retry_refused_once_the_original_is_deleted(local_storage, client):
    headers, workspace_id, template_id = await _workspace(client)
    doc = await _failed_file_doc(local_storage, workspace_id, template_id)
    await retention.delete_original(doc)

    res = await client.post(f"/api/v1/logs/{doc.id}/retry", headers=headers)
    assert res.status_code == 409 and "deleted" in res.json()["detail"]
    row = await db.documentlog.find_unique(where={"id": doc.id})
    assert row is not None and row.status == "FAILED"
