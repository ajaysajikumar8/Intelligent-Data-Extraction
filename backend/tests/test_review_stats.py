"""
test_review_stats.py — GET /logs/review-stats: how often reviewed values were kept as extracted.
"""

import pytest
from httpx import ASGITransport, AsyncClient
from prisma.fields import Json

from app.core.db import db
from app.main import app
from app.services.review_stats import compare
from tests.test_ingest import _signup_and_create_template
from tests.test_review import EXTRACTED, _seed_needs_review


def test_compare_skips_fields_empty_on_both_sides_and_counts_a_list_once():
    original = {"a": "x", "b": None, "c": [], "lines": [{"q": 1}, {"q": 2}], "d": None}
    corrected = {"a": "x", "b": None, "c": [], "lines": [{"q": 1}, {"q": 3}], "d": "filled"}
    assert compare(original, corrected) == (3, 1)  # a kept; lines and d changed; b, c say nothing


def test_compare_tolerates_non_objects():
    assert compare(None, {"a": 1}) == (1, 0)
    assert compare("junk", None) == (0, 0)


@pytest.mark.asyncio
async def test_review_stats_count_approvals_corrections_and_documents_without_review():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        token, _, workspace_id, _, template_id = await _signup_and_create_template(client)
        headers = {"Authorization": f"Bearer {token}"}

        empty = (await client.get("/api/v1/logs/review-stats", headers=headers)).json()
        assert empty["reviewedDocuments"] == 0 and empty["fieldsReviewed"] == 0 and empty["templates"] == []

        approved = await _seed_needs_review(workspace_id, template_id)
        corrected = await _seed_needs_review(workspace_id, template_id)
        await _seed_needs_review(workspace_id, template_id, status="SUCCESS")  # never needed review

        res = await client.post(f"/api/v1/logs/{approved.id}/correct", json={"correctedJson": EXTRACTED}, headers=headers)
        assert res.status_code == 200, res.text
        res = await client.post(
            f"/api/v1/logs/{corrected.id}/correct",
            json={"correctedJson": {**EXTRACTED, "invoice_number": "INV-9", "total_amount": 120.5}},
            headers=headers,
        )
        assert res.status_code == 200, res.text

        # Another workspace's reviews never leak in.
        other_token, _, other_ws, _, other_tmpl = await _signup_and_create_template(client)
        other = await _seed_needs_review(other_ws, other_tmpl)
        await client.post(f"/api/v1/logs/{other.id}/correct", json={"correctedJson": EXTRACTED},
                          headers={"Authorization": f"Bearer {other_token}"})

        stats = (await client.get("/api/v1/logs/review-stats", headers=headers)).json()
        assert stats["days"] == 30
        assert stats["reviewedDocuments"] == 2
        assert stats["correctedDocuments"] == 1
        assert stats["noReviewDocuments"] == 1
        assert (stats["fieldsReviewed"], stats["fieldsUnchanged"]) == (6, 4)
        assert stats["templates"] == [{
            "templateId": template_id, "name": "Invoice Template", "documents": 2,
            "fieldsReviewed": 6, "fieldsUnchanged": 4,
        }]


@pytest.mark.asyncio
async def test_review_stats_validates_the_window():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        token, *_ = await _signup_and_create_template(client)
        headers = {"Authorization": f"Bearer {token}"}
        assert (await client.get("/api/v1/logs/review-stats?days=3", headers=headers)).status_code == 422
        assert (await client.get("/api/v1/logs/review-stats?days=90", headers=headers)).status_code == 200
        assert (await client.get("/api/v1/logs/review-stats")).status_code == 401
