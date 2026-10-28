"""
test_checks.py — format preferences and business checks (ADR 017).

Pure tests for reading dates/amounts and the rules first, then the pipeline (ambiguous values
go to review, preferences convert), approval, and the preferences endpoint.
"""

import json
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.db import db
from app.main import app
from app.services import business_checks, formats
from app.services.formats import Formats
from tests.test_ingest import _ingest_and_wait, _signup_and_create_template

INVOICE = {
    "document_type": {"type": "text", "role": "document_type"},
    "vendor_name": {"type": "text", "role": "vendor_name"},
    "invoice_number": {"type": "text", "role": "document_number"},
    "invoice_date": {"type": "date", "role": "document_date"},
    "subtotal": {"type": "money", "role": "subtotal"},
    "tax": {"type": "money", "role": "tax"},
    "total": {"type": "money", "role": "total"},
    "line_items": {"type": "list", "role": "line_items", "items": {
        "description": {"type": "text"},
        "amount": {"type": "money"},
        "delivered_on": {"type": "date"},
    }},
}


# ── Reading dates ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, order, value, problem", [
    ("2026-04-05", None, date(2026, 4, 5), None),
    ("2026-04-05T10:30:00Z", None, date(2026, 4, 5), None),
    ("2026/04/05", "MDY", date(2026, 4, 5), None),
    ("25/04/2026", None, date(2026, 4, 25), None),  # only one valid reading
    ("04/25/2026", None, date(2026, 4, 25), None),
    ("12/12/2026", None, date(2026, 12, 12), None),  # same date both ways
    ("05/04/2026", None, None, "ambiguous"),
    ("05/04/2026", "DMY", date(2026, 4, 5), None),
    ("05/04/2026", "MDY", date(2026, 5, 4), None),
    ("05.04.2026", "DMY", date(2026, 4, 5), None),
    ("25/04/2026", "MDY", None, "order_mismatch"),  # contradicts the stated order
    ("05/04/26", "DMY", None, "two_digit_year"),
    ("5 Apr 2026", None, date(2026, 4, 5), None),
    ("5th April, 2026", None, date(2026, 4, 5), None),
    ("April 5, 2026", None, date(2026, 4, 5), None),
    ("05-Apr-26", None, None, "two_digit_year"),
    ("31/02/2026", None, None, "unreadable"),
    ("next Tuesday", None, None, "unreadable"),
])
def test_parse_date(text, order, value, problem):
    parsed = formats.parse_date(text, order)
    assert (parsed.value, parsed.problem) == (value, problem)


def test_ambiguous_date_offers_both_readings():
    parsed = formats.parse_date("05/04/2026", None)
    assert set(parsed.options) == {date(2026, 4, 5), date(2026, 5, 4)}


def test_format_date():
    d = date(2026, 4, 5)
    assert [formats.format_date(d, f) for f in ("ISO", "DMY", "MDY")] == ["2026-04-05", "05/04/2026", "04/05/2026"]


# ── Reading amounts ────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, sep, value, problem", [
    (1250.5, None, 1250.5, None),
    ("₹1,23,456.00", None, 123456.0, None),
    ("$ 1,250.50", None, 1250.5, None),
    ("1.234,50 €", None, 1234.5, None),
    ("1.234.567", None, 1234567.0, None),
    ("12,5", None, 12.5, None),
    ("(1,250.00)", None, -1250.0, None),
    ("1,250.00-", None, -1250.0, None),
    ("1,234", None, None, "ambiguous"),
    ("1.234", None, None, "ambiguous"),
    ("1,234", "DOT", 1234.0, None),
    ("1,234", "COMMA", 1.234, None),
    ("1.234", "COMMA", 1234.0, None),
    ("n/a", None, None, "unreadable"),
    (True, None, None, "unreadable"),
])
def test_parse_amount(text, sep, value, problem):
    parsed = formats.parse_amount(text, sep)
    assert (parsed.value, parsed.problem) == (value, problem)


# ── normalise ──────────────────────────────────────────────────────────────

def test_normalise_converts_with_preferences_and_flags_the_rest():
    data = {"invoice_date": "05/04/2026", "total": "1,234",
            "line_items": [{"amount": "100.00", "delivered_on": "06/04/2026"}]}
    out, checks = business_checks.normalise(INVOICE, data, Formats())
    codes = {(c.code, c.field) for c in checks}
    assert ("date_ambiguous", "invoice_date") in codes
    assert ("amount_ambiguous", "total") in codes
    assert ("date_ambiguous", "line_items[0].delivered_on") in codes
    assert out["invoice_date"] == "05/04/2026"  # printed text kept for the reviewer
    assert out["total"] is None  # a number field can't hold text; original is in the check
    assert out["line_items"][0]["amount"] == 100.0
    date_check = next(c for c in checks if c.field == "invoice_date")
    assert date_check.severity == "warning" and set(date_check.options) == {"2026-04-05", "2026-05-04"}

    prefs = Formats(date_order="DMY", date_format="DMY", decimal_separator="DOT")
    out, checks = business_checks.normalise(INVOICE, data, prefs)
    assert not business_checks.has_warnings(checks)
    assert out["invoice_date"] == "05/04/2026" and out["total"] == 1234.0
    assert out["line_items"][0]["delivered_on"] == "06/04/2026"

    out, checks = business_checks.normalise(INVOICE, data, Formats(date_order="DMY", decimal_separator="DOT"))
    assert out["invoice_date"] == "2026-04-05"
    assert any(c.code == "date_converted" and c.severity == "info" and c.original == "05/04/2026" for c in checks)


def test_normalise_ignores_legacy_fields():
    out, checks = business_checks.normalise({"date": "string", "total": "number"},
                                            {"date": "05/04/2026", "total": "1,234"}, Formats())
    assert out == {"date": "05/04/2026", "total": "1,234"} and checks == []


# ── verify ─────────────────────────────────────────────────────────────────

def test_totals_add_up_or_warn():
    ok = {"subtotal": 300.0, "tax": 54.0, "total": 354.0, "line_items": [{"amount": 100.0}, {"amount": 200.0}]}
    _, checks = business_checks.verify(INVOICE, ok, set())
    assert checks == []

    bad = {**ok, "total": 999.0, "line_items": [{"amount": 100.0}, {"amount": 150.0}]}
    _, checks = business_checks.verify(INVOICE, bad, set())
    messages = [c.message for c in checks if c.code == "totals_mismatch"]
    assert len(messages) == 2 and "add up to 250.00" in messages[0]

    _, checks = business_checks.verify(INVOICE, bad, {"totals_mismatch"})
    assert checks == []


def test_totals_skip_when_a_line_amount_is_missing():
    data = {"subtotal": 300.0, "line_items": [{"amount": 100.0}, {"amount": None}]}
    assert business_checks.verify(INVOICE, data, set())[1] == []


def test_credit_note_amounts_become_negative():
    data = {"document_type": "Credit Note", "subtotal": 100.0, "tax": 18.0, "total": 118.0,
            "line_items": [{"amount": 100.0}]}
    out, checks = business_checks.verify(INVOICE, data, set())
    assert (out["subtotal"], out["tax"], out["total"], out["line_items"][0]["amount"]) == (-100.0, -18.0, -118.0, -100.0)
    assert [c.code for c in checks] == ["credit_note_sign"]
    assert not business_checks.has_warnings(checks)
    out, _ = business_checks.verify(INVOICE, data, {"credit_note_sign"})
    assert out["total"] == 118.0


def test_fingerprint_needs_vendor_and_number_and_ignores_formatting():
    a = business_checks.fingerprint(INVOICE, {"vendor_name": "Acme Pvt. Ltd", "invoice_number": "INV-001", "total": 10.0})
    b = business_checks.fingerprint(INVOICE, {"vendor_name": "ACME PVT LTD", "invoice_number": "inv 001", "total": -10.0})
    assert a == b and a is not None
    assert business_checks.fingerprint(INVOICE, {"vendor_name": "Acme", "total": 10.0}) is None


# ── Pipeline, approval, preferences ────────────────────────────────────────

async def _rich_workspace(client: AsyncClient) -> tuple[dict, str, str]:
    token, _, workspace_id, _, legacy_id = await _signup_and_create_template(client)
    headers = {"Authorization": f"Bearer {token}"}
    await client.put(f"/api/v1/templates/{legacy_id}", json={"isActive": False}, headers=headers)
    tmpl = (await client.post("/api/v1/templates", json={"name": "Invoice", "schema": INVOICE}, headers=headers)).json()
    return headers, workspace_id, tmpl["id"]


def _ai_reply(values: dict) -> str:
    return json.dumps({"extracted_data": values, "confidence_scores": {k: "High" for k in values}})


INVOICE_VALUES = {"document_type": "invoice", "vendor_name": "Acme", "invoice_number": "INV-9",
                  "invoice_date": "05/04/2026", "subtotal": 100.0, "tax": 18.0, "total": 118.0,
                  "line_items": [{"description": "Paper", "amount": 100.0}]}


@pytest.mark.asyncio
async def test_ambiguous_date_goes_to_review_then_preferences_convert_it():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers, workspace_id, tmpl_id = await _rich_workspace(client)

        with patch("app.services.gemini_service.generate_text",
                   new=AsyncMock(side_effect=[tmpl_id, _ai_reply(INVOICE_VALUES)])):
            data = await _ingest_and_wait(client, headers, {"rawInput": "Invoice INV-9 from Acme"})
        assert data["status"] == "NEEDS_REVIEW"
        assert [c["code"] for c in data["checks"] if c["severity"] == "warning"] == ["date_ambiguous"]
        assert data["originalExpiresAt"] is not None

        res = await client.put("/api/v1/workspaces/current/preferences", json={"dateOrder": "DMY"}, headers=headers)
        assert res.status_code == 200, res.text
        assert res.json()["dateOrder"] == "DMY" and res.json()["dateFormat"] == "ISO"
        entry = await db.activitylog.find_first(where={"workspaceId": workspace_id, "action": "workspace.preferences_changed"})
        assert entry and "day first" in entry.summary

        with patch("app.services.gemini_service.generate_text",
                   new=AsyncMock(side_effect=[tmpl_id, _ai_reply({**INVOICE_VALUES, "invoice_number": "INV-10"})])):
            data = await _ingest_and_wait(client, headers, {"rawInput": "Invoice INV-10 from Acme"})
        assert data["status"] == "SUCCESS", data["checks"]
        assert data["extractedJson"]["invoice_date"] == "2026-04-05"


@pytest.mark.asyncio
async def test_duplicate_document_is_flagged_and_linked():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers, _, tmpl_id = await _rich_workspace(client)
        await client.put("/api/v1/workspaces/current/preferences", json={"dateOrder": "DMY"}, headers=headers)
        reply = _ai_reply(INVOICE_VALUES)
        with patch("app.services.gemini_service.generate_text",
                   new=AsyncMock(side_effect=[tmpl_id, reply, tmpl_id, reply])):
            first = await _ingest_and_wait(client, headers, {"rawInput": "Invoice INV-9"})
            second = await _ingest_and_wait(client, headers, {"rawInput": "Invoice INV-9 again"})
        assert first["status"] == "SUCCESS"
        assert second["status"] == "NEEDS_REVIEW"
        dup = next(c for c in second["checks"] if c["code"] == "duplicate_document")
        assert dup["relatedDocumentId"] == first["id"] and dup["field"] == "invoice_number"


@pytest.mark.asyncio
async def test_approval_reads_reviewer_values_and_restarts_the_24h_clock():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers, _, tmpl_id = await _rich_workspace(client)
        with patch("app.services.gemini_service.generate_text",
                   new=AsyncMock(side_effect=[tmpl_id, _ai_reply(INVOICE_VALUES)])):
            doc = await _ingest_and_wait(client, headers, {"rawInput": "Invoice INV-9 from Acme"})
        assert doc["status"] == "NEEDS_REVIEW"

        # The reviewer picks the ISO option; amounts typed as text are read too.
        corrected = {**doc["extractedJson"], "invoice_date": "2026-04-05", "total": "118.00"}
        res = await client.post(f"/api/v1/logs/{doc['id']}/correct", json={"correctedJson": corrected}, headers=headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "SUCCESS"
        assert body["extractedJson"]["invoice_date"] == "2026-04-05" and body["extractedJson"]["total"] == 118.0
        assert not any(c["severity"] == "warning" for c in body["checks"])
        assert body["originalExpiresAt"] < doc["originalExpiresAt"]  # 24 h from now, not 30 days


@pytest.mark.asyncio
async def test_preferences_are_owner_only_and_validated():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers, workspace_id, _ = await _rich_workspace(client)
        res = await client.put("/api/v1/workspaces/current/preferences", json={"dateFormat": "YMD"}, headers=headers)
        assert res.status_code == 422
        res = await client.put("/api/v1/workspaces/current/preferences", json={"colour": "red"}, headers=headers)
        assert res.status_code == 422

        await client.put("/api/v1/workspaces/current/preferences",
                         json={"dateOrder": "MDY", "decimalSeparator": "COMMA"}, headers=headers)
        res = await client.put("/api/v1/workspaces/current/preferences", json={"dateOrder": None}, headers=headers)
        assert res.json()["dateOrder"] is None and res.json()["decimalSeparator"] == "COMMA"

        member = await db.user.find_first(where={"workspaceId": workspace_id})
        await db.user.update(where={"id": member.id}, data={"role": "MEMBER"})  # type: ignore[union-attr]
        res = await client.put("/api/v1/workspaces/current/preferences", json={"dateOrder": "DMY"}, headers=headers)
        assert res.status_code == 403
