"""
test_field_spec.py — field-builder template format (ADR 016), results table and Excel export.

Pure-function tests first (no DB), then the API: validation on create, legacy templates still
accepted, `/templates/{id}/rows` and `/templates/{id}/export.xlsx`.
"""

import io
import json
from types import SimpleNamespace
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook
from prisma.fields import Json

from app.core import field_spec
from app.core.db import db
from app.core.template_library import LIBRARY_TEMPLATES
from app.main import app
from app.services import extraction_pipeline, spreadsheet, tabular
from tests.test_ingest import _signup_and_create_template

LEGACY = {"vendor_name": "string", "total_amount": "number", "line_items": "array of objects with description, price"}
RICH = {
    "vendor_name": {"type": "text", "required": True, "role": "vendor_name"},
    "invoice_date": {"type": "date", "description": "Date printed as Invoice Date", "role": "document_date"},
    "total": {"type": "money", "required": True, "role": "total"},
    "line_items": {"type": "list", "role": "line_items", "items": {
        "description": {"type": "text"},
        "amount": {"type": "money"},
    }},
}


# ── Format ─────────────────────────────────────────────────────────────────

def test_legacy_schema_prompt_is_unchanged():
    assert field_spec.to_prompt(LEGACY) == LEGACY


def test_rich_schema_prompt_describes_types_hints_and_required():
    prompt = field_spec.to_prompt(RICH)
    assert prompt["vendor_name"] == "text (required)"
    assert prompt["invoice_date"] == "date, exactly as printed - Date printed as Invoice Date"
    assert prompt["line_items"] == [{"description": "text", "amount": field_spec.to_prompt({"a": {"type": "money"}})["a"]}]


def test_legacy_nested_object_is_not_mistaken_for_a_spec():
    assert field_spec.validate_schema({"address": {"type": "string", "street": "string"}}) == []
    assert field_spec.parse({"address": {"type": "string"}})[0].type is None


@pytest.mark.parametrize("schema, fragment", [
    ({"bad name": {"type": "text"}}, "letters, numbers and underscores"),
    ({"a": {"type": "text", "colour": "red"}}, "unknown setting"),
    ({"a": {"type": "text", "role": "nonsense"}}, "role must be one of"),
    ({"a": {"type": "total", "role": "total"}, "b": {"type": "money", "role": "total"}, "c": {"type": "money", "role": "total"}}, "already used"),
    ({"a": {"type": "list"}}, "at least one column"),
    ({"a": {"type": "list", "items": {"b": {"type": "list", "items": {"c": {"type": "text"}}}}}}, "cannot be another list"),
    ({"a": {"type": "text", "items": {"b": {"type": "text"}}}}, "only a list"),
    ({"a": {"type": "text", "description": "x" * 301}}, "at most 300"),
])
def test_invalid_specs_are_reported(schema, fragment):
    assert any(fragment in e for e in field_spec.validate_schema(schema)), field_spec.validate_schema(schema)


def test_every_library_template_is_a_valid_spec():
    for t in LIBRARY_TEMPLATES:
        assert field_spec.validate_schema(t["schema"]) == [], t["slug"]


def test_validation_leaves_legacy_number_fields_alone():
    # Printed amounts are read by business_checks.normalise (spec fields only, test_checks.py);
    # a legacy "number" field keeps today's behaviour: a formatted string is a validation error.
    _, errors = extraction_pipeline._validate_against_schema(LEGACY, {"total_amount": "₹1,250.00"})
    assert errors and errors[0]["field"] == "total_amount"


# ── Table ──────────────────────────────────────────────────────────────────

def _doc(values, doc_id="d1", status="SUCCESS"):
    return SimpleNamespace(id=doc_id, fileName=f"{doc_id}.pdf", status=status,
                           createdAt=datetime(2026, 10, 27, tzinfo=timezone.utc), extractedJson=values)


def test_table_collapsed_has_one_row_per_document_and_keeps_extra_keys():
    docs = [_doc({"vendor_name": "Acme", "total": 10, "line_items": [{"description": "x", "amount": 10}],
                  "old_field": "from v1"})]
    columns, rows = tabular.build(RICH, docs)
    assert [c["key"] for c in columns] == ["vendor_name", "invoice_date", "total", "line_items", "old_field"]
    assert columns[3]["type"] == "list"
    assert len(rows) == 1 and rows[0]["values"]["old_field"] == "from v1"


def test_table_expanded_has_one_row_per_line_item():
    docs = [_doc({"vendor_name": "Acme", "line_items": [{"description": "a", "amount": 1}, {"description": "b", "amount": 2}]}),
            _doc({"vendor_name": "NoItems", "line_items": []}, doc_id="d2")]
    columns, rows = tabular.build(RICH, docs, "expand")
    assert "line_items.amount" in [c["key"] for c in columns]
    assert [r["values"].get("line_items.description") for r in rows] == ["a", "b", None]
    assert rows[0]["values"]["vendor_name"] == rows[1]["values"]["vendor_name"] == "Acme"


def test_table_handles_legacy_schema_and_json_strings():
    columns, rows = tabular.build(LEGACY, [_doc(json.dumps({"vendor_name": "Acme", "total_amount": 5}))])
    assert [c["type"] for c in columns] == ["text", "number", "list"]
    assert rows[0]["values"]["total_amount"] == 5


def test_xlsx_neutralises_formulas_and_summarises_lists():
    columns, rows = tabular.build(RICH, [_doc({"vendor_name": "=HYPERLINK(\"x\")", "total": -12.5,
                                               "line_items": [{"description": "a"}]})])
    wb = load_workbook(io.BytesIO(spreadsheet.to_xlsx("Inv/oice: [x]", columns, rows)))
    ws = wb.active
    assert ws.title == "Inv oice   x "
    header = [c.value for c in ws[1]]
    values = dict(zip(header, [c.value for c in ws[2]]))
    assert values["Vendor name"] == "'=HYPERLINK(\"x\")"
    assert values["Total"] == -12.5
    assert values["Line items"] == "1 item"


# ── API ────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_api_accepts_rich_and_legacy_schemas_and_rejects_bad_specs():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        token, *_ = await _signup_and_create_template(client)
        headers = {"Authorization": f"Bearer {token}"}

        res = await client.post("/api/v1/templates", json={"name": "Rich", "schema": RICH}, headers=headers)
        assert res.status_code == 201, res.text
        assert res.json()["schema"] == RICH and list(res.json()["schema"]) == list(RICH)
        assert res.json()["fieldCount"] == 4

        res = await client.post("/api/v1/templates", json={"name": "Legacy", "schema": LEGACY}, headers=headers)
        assert res.status_code == 201, res.text

        res = await client.post("/api/v1/templates", json={"name": "Bad", "schema": {"a": {"type": "list"}}}, headers=headers)
        assert res.status_code == 422
        assert "at least one column" in res.text


@pytest.mark.asyncio
async def test_rows_and_xlsx_endpoints_are_workspace_scoped():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        token, _, workspace_id, _, _ = await _signup_and_create_template(client)
        headers = {"Authorization": f"Bearer {token}"}
        tmpl = (await client.post("/api/v1/templates", json={"name": "Rich", "schema": RICH}, headers=headers)).json()
        for i, status in enumerate(["SUCCESS", "NEEDS_REVIEW", "FAILED"]):
            await db.documentlog.create(data={
                "workspace": {"connect": {"id": workspace_id}},
                "template": {"connect": {"id": tmpl["id"]}},
                "source": "MANUAL",
                "status": status,  # type: ignore[typeddict-item]
                "fileName": f"doc{i}.pdf",
                "extractedJson": Json({"vendor_name": f"V{i}", "total": 10.0 * i,
                                       "line_items": [{"description": "a", "amount": 1}, {"description": "b", "amount": 2}]}),
            })

        res = await client.get(f"/api/v1/templates/{tmpl['id']}/rows", headers=headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 2  # FAILED documents have nothing to tabulate
        assert {r["status"] for r in body["rows"]} == {"SUCCESS", "NEEDS_REVIEW"}

        res = await client.get(f"/api/v1/templates/{tmpl['id']}/rows?lineItems=expand&status=SUCCESS", headers=headers)
        assert res.json()["total"] == 1 and len(res.json()["rows"]) == 2

        res = await client.get(f"/api/v1/templates/{tmpl['id']}/export.xlsx?lineItems=expand", headers=headers)
        assert res.status_code == 200
        assert res.headers["content-disposition"] == 'attachment; filename="Rich.xlsx"'
        assert load_workbook(io.BytesIO(res.content)).active.max_row == 5  # header + 2 docs × 2 items

        # Another workspace cannot read this template's results.
        other_token, *_ = await _signup_and_create_template(client)
        res = await client.get(f"/api/v1/templates/{tmpl['id']}/rows", headers={"Authorization": f"Bearer {other_token}"})
        assert res.status_code == 404


@pytest.mark.asyncio
async def test_pipeline_flags_empty_required_field_for_review():
    """All-High confidence, but a field the template marks required came back empty → NEEDS_REVIEW."""
    from unittest.mock import AsyncMock, patch
    from tests.test_ingest import _ingest_and_wait

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        token, _, _, _, legacy_id = await _signup_and_create_template(client)
        headers = {"Authorization": f"Bearer {token}"}
        await client.put(f"/api/v1/templates/{legacy_id}", json={"isActive": False}, headers=headers)
        tmpl = (await client.post("/api/v1/templates", json={"name": "Rich", "schema": RICH}, headers=headers)).json()

        payload = json.dumps({
            "extracted_data": {"vendor_name": "Acme", "invoice_date": "05/04/2026", "total": None,
                               "line_items": [{"description": "a", "amount": 1}]},
            "confidence_scores": {"vendor_name": "High", "invoice_date": "High", "total": "High", "line_items": "High"},
        })
        with patch("app.services.gemini_service.generate_text", new=AsyncMock(side_effect=[tmpl["id"], payload])):
            data = await _ingest_and_wait(client, headers, {"rawInput": "Invoice from Acme"})

        assert data["status"] == "NEEDS_REVIEW", data
        assert data["confidenceScores"]["total"] == "Low"
        assert data["confidenceScores"]["vendor_name"] == "High"


def test_positions_restore_field_order_lost_by_jsonb():
    stamped = field_spec.stamp_positions(RICH)
    # jsonb returns keys sorted by length then bytes: simulate that.
    shuffled = dict(sorted(stamped.items(), key=lambda kv: (len(kv[0]), kv[0])))
    shuffled["line_items"]["items"] = dict(reversed(list(shuffled["line_items"]["items"].items())))
    shuffled["legacy_note"] = "string"
    client = field_spec.for_client(shuffled)
    assert list(client) == [*RICH, "legacy_note"]
    assert list(client["line_items"]["items"]) == ["description", "amount"]
    assert "position" not in client["total"]
    assert [f.name for f in field_spec.parse(shuffled)] == [*RICH, "legacy_note"]


def test_xlsx_guards_file_names():
    columns, rows = tabular.build(RICH, [_doc({"vendor_name": "Acme"}, doc_id="=evil")])
    ws = load_workbook(io.BytesIO(spreadsheet.to_xlsx("T", columns, rows))).active
    assert ws.cell(row=2, column=1).value == "'=evil.pdf"
