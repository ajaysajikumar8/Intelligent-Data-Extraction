"""
test_template_suggest.py — "Start from a sample document" (ADR 019).

Gemini is mocked. Covers sanitising the AI's answer, trial-credit spend and refund,
the per-workspace limit, and that nothing is stored.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core import field_spec
from app.core.config import get_settings
from app.core.db import db
from app.main import app
from app.services import field_suggester
from tests.test_ingest import _signup_and_create_template

GOOD_ANSWER = json.dumps({
    "name": "Supplier invoice",
    "description": "An invoice from a supplier.",
    "fields": [
        {"name": "Vendor Name", "type": "text", "role": "vendor_name", "required": True},
        {"name": "invoice_date", "type": "date", "role": "document_date"},
        {"name": "total", "type": "money", "role": "total", "required": True},
        {"name": "line_items", "type": "list", "role": "line_items",
         "columns": [{"name": "description", "type": "text"}, {"name": "amount", "type": "money"}]},
    ],
})


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _workspace(client: AsyncClient, **data: object) -> tuple[dict, str]:
    token, _, workspace_id, _, _ = await _signup_and_create_template(client)
    if data:
        await db.workspace.update(where={"id": workspace_id}, data=data)  # type: ignore[arg-type]
    return {"Authorization": f"Bearer {token}"}, workspace_id


async def _credits(workspace_id: str) -> int:
    ws = await db.workspace.find_unique(where={"id": workspace_id})
    assert ws is not None
    return ws.trialExtractionsRemaining


# ---------------------------------------------------------------------------
# Sanitising the AI's answer
# ---------------------------------------------------------------------------

def test_parse_keeps_order_and_produces_a_valid_schema():
    s = field_suggester.parse(GOOD_ANSWER)
    assert s.name == "Supplier invoice"
    assert list(s.schema) == ["vendor_name", "invoice_date", "total", "line_items"]
    assert s.schema["vendor_name"] == {"type": "text", "required": True, "role": "vendor_name"}
    assert list(s.schema["line_items"]["items"]) == ["description", "amount"]
    assert field_spec.validate_schema(s.schema) == []


def test_parse_turns_a_snake_case_name_into_a_title():
    answer = json.dumps({"name": "sales_invoice", "fields": [{"name": "x", "type": "text"}]})
    assert field_suggester.parse(answer).name == "Sales invoice"


def test_parse_strips_code_fences():
    assert field_suggester.parse(f"```json\n{GOOD_ANSWER}\n```").name == "Supplier invoice"


def test_parse_drops_everything_unsafe():
    answer = json.dumps({"fields": [
        {"name": "Invoice No.", "type": "string", "extra": "x", "position": 9, "required": "yes"},
        {"name": "invoice_no", "type": "text"},                       # duplicate name → suffixed
        {"name": "2nd total", "type": "money", "role": "total"},
        {"name": "grand_total", "type": "money", "role": "total"},    # role already used → dropped
        {"name": "who", "type": "text", "role": "admin"},             # unknown role → dropped
        {"name": "rows", "type": "list"},                             # list without columns → dropped
        {"name": "lines", "type": "list", "columns": [
            {"name": "sub", "type": "list", "columns": [{"name": "x"}]},   # nested list → dropped
            {"name": "qty", "type": "number", "role": "total"},           # roles only at top level
        ]},
        {"name": "!!!"}, "not an object",
        {"name": "notes", "description": "a " * 400},
    ]})
    s = field_suggester.parse(answer)
    assert list(s.schema) == ["invoice_no", "invoice_no_2", "field_2nd_total", "grand_total", "who", "lines", "notes"]
    assert s.schema["invoice_no"] == {"type": "text"}  # bad type → text; unknown keys and non-bool required gone
    assert s.schema["field_2nd_total"]["role"] == "total"
    assert "role" not in s.schema["grand_total"] and "role" not in s.schema["who"]
    assert s.schema["lines"]["items"] == {"qty": {"type": "number"}}
    assert len(s.schema["notes"]["description"]) <= field_spec.MAX_DESCRIPTION
    assert s.name == "New template"
    assert field_spec.validate_schema(s.schema) == []


def test_parse_caps_field_count():
    answer = json.dumps({"fields": [{"name": f"f{i}", "type": "text"} for i in range(100)]})
    assert len(field_suggester.parse(answer).schema) == field_suggester.MAX_SUGGESTED_FIELDS


@pytest.mark.parametrize("raw", ["not json", "[]", json.dumps({"fields": []}), json.dumps({"fields": [{"name": "!"}]})])
def test_parse_rejects_unusable_answers(raw: str):
    with pytest.raises(field_suggester.UnusableSuggestion):
        field_suggester.parse(raw)


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_suggest_from_text_spends_a_trial_credit_and_stores_nothing(client: AsyncClient):
    headers, ws_id = await _workspace(client, allowPlatformFallback=False, trialExtractionsRemaining=3)
    templates_before = await db.template.count(where={"workspaceId": ws_id})
    with patch("app.services.gemini_service.generate_text", new=AsyncMock(return_value=GOOD_ANSWER)) as gen:
        res = await client.post("/api/v1/templates/suggest", data={"rawInput": "INVOICE ST/88 ..."}, headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["name"] == "Supplier invoice"
    assert list(body["schema"]) == ["vendor_name", "invoice_date", "total", "line_items"]
    assert body["trialCreditUsed"] is True
    assert "INVOICE ST/88" in gen.call_args.args[0]
    assert await _credits(ws_id) == 2
    assert await db.template.count(where={"workspaceId": ws_id}) == templates_before
    assert await db.documentlog.count(where={"workspaceId": ws_id}) == 0

    # The proposal saves as-is through the normal create endpoint.
    saved = await client.post("/api/v1/templates", json={"name": body["name"], "schema": body["schema"]}, headers=headers)
    assert saved.status_code == 201, saved.text


@pytest.mark.asyncio
async def test_suggest_from_file_uses_the_multimodal_call(client: AsyncClient):
    headers, _ = await _workspace(client)  # platform fallback on: no credit involved
    pdf = b"%PDF-1.4\n%%EOF\n"
    with patch("app.services.gemini_service.generate_with_file", new=AsyncMock(return_value=GOOD_ANSWER)) as gen:
        res = await client.post(
            "/api/v1/templates/suggest", files={"file": ("invoice.pdf", pdf, "application/pdf")}, headers=headers,
        )
    assert res.status_code == 200, res.text
    assert res.json()["trialCreditUsed"] is False
    assert gen.call_args.args[1] == pdf


@pytest.mark.asyncio
async def test_unusable_answer_refunds_the_credit(client: AsyncClient):
    headers, ws_id = await _workspace(client, allowPlatformFallback=False, trialExtractionsRemaining=1)
    with patch("app.services.gemini_service.generate_text", new=AsyncMock(return_value="sorry, no")):
        res = await client.post("/api/v1/templates/suggest", data={"rawInput": "hello"}, headers=headers)
    assert res.status_code == 502
    assert await _credits(ws_id) == 1


@pytest.mark.asyncio
async def test_provider_error_refunds_the_credit_without_leaking_details(client: AsyncClient):
    headers, ws_id = await _workspace(client, allowPlatformFallback=False, trialExtractionsRemaining=1)
    with patch("app.services.gemini_service.generate_text", new=AsyncMock(side_effect=RuntimeError("secret internals"))):
        res = await client.post("/api/v1/templates/suggest", data={"rawInput": "hello"}, headers=headers)
    assert res.status_code == 502
    assert "secret internals" not in res.text
    assert await _credits(ws_id) == 1


@pytest.mark.asyncio
async def test_timeout_is_504_and_refunds(client: AsyncClient):
    headers, ws_id = await _workspace(client, allowPlatformFallback=False, trialExtractionsRemaining=1)
    with patch("app.services.gemini_service.generate_text", new=AsyncMock(side_effect=TimeoutError())):
        res = await client.post("/api/v1/templates/suggest", data={"rawInput": "hello"}, headers=headers)
    assert res.status_code == 504
    assert await _credits(ws_id) == 1


@pytest.mark.asyncio
async def test_no_ai_key_is_402_and_never_calls_gemini(client: AsyncClient):
    headers, _ = await _workspace(client, allowPlatformFallback=False, trialExtractionsRemaining=0)
    with patch("app.services.gemini_service.generate_text", new=AsyncMock(return_value=GOOD_ANSWER)) as gen:
        res = await client.post("/api/v1/templates/suggest", data={"rawInput": "hello"}, headers=headers)
    assert res.status_code == 402
    gen.assert_not_called()


@pytest.mark.asyncio
async def test_empty_or_oversized_input_is_rejected_before_spending(client: AsyncClient):
    headers, ws_id = await _workspace(client, allowPlatformFallback=False, trialExtractionsRemaining=1)
    assert (await client.post("/api/v1/templates/suggest", data={"rawInput": "  "}, headers=headers)).status_code == 422
    big = "x" * (field_suggester.MAX_SAMPLE_CHARS + 1)
    assert (await client.post("/api/v1/templates/suggest", data={"rawInput": big}, headers=headers)).status_code == 413
    assert await _credits(ws_id) == 1


@pytest.mark.asyncio
async def test_suggestions_are_limited_per_workspace(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(get_settings(), "TEMPLATE_SUGGEST_LIMIT_PER_HOUR", 2)
    headers, _ = await _workspace(client)
    with patch("app.services.gemini_service.generate_text", new=AsyncMock(return_value=GOOD_ANSWER)):
        codes = [
            (await client.post("/api/v1/templates/suggest", data={"rawInput": "hi"}, headers=headers)).status_code
            for _ in range(3)
        ]
    assert codes == [200, 200, 429]
