"""
review_stats.py — how often extracted values survive human review (Phase 2 "correction stats").

Users learn to stop double-checking when they can see that reviewed values are almost always
right. The numbers come from data that already exists, so no migration is needed:

  • every review writes an activity entry (`document.approved` = kept as extracted,
    `document.corrected` = at least one value changed), and
  • a corrected document also has an ExtractionCorrection with the original and corrected values.

A field counts when it had a value before or after review. Fields empty on both sides say
nothing about accuracy and are left out. A list (line items) counts as one field: any change
in any row means the field was corrected.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.db import db

REVIEW_ACTIONS = ["document.approved", "document.corrected"]
_MAX_REVIEWS = 5000  # newest first; far above what a 30-day window holds for one workspace


@dataclass
class FieldTally:
    reviewed: int = 0
    unchanged: int = 0

    def add(self, reviewed: int, unchanged: int) -> None:
        self.reviewed += reviewed
        self.unchanged += unchanged


@dataclass
class TemplateTally:
    template_id: str
    name: str
    documents: int = 0
    fields: FieldTally = field(default_factory=FieldTally)


@dataclass
class ReviewStats:
    days: int
    reviewed_documents: int
    corrected_documents: int
    no_review_documents: int  # SUCCESS without ever needing review
    fields: FieldTally
    templates: list[TemplateTally]


def _load(value: Any) -> Any:
    """Corrections store JSON text inside a Json column; documents store objects."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return value


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def compare(original: Any, corrected: Any) -> tuple[int, int]:
    """(fields with a value, fields kept as extracted) between two extractions."""
    before = original if isinstance(original, dict) else {}
    after = corrected if isinstance(corrected, dict) else {}
    reviewed = unchanged = 0
    for key in before.keys() | after.keys():
        a, b = before.get(key), after.get(key)
        if _empty(a) and _empty(b):
            continue
        reviewed += 1
        if a == b:
            unchanged += 1
    return reviewed, unchanged


async def review_stats(workspace_id: str, days: int = 30) -> ReviewStats:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    entries = await db.activitylog.find_many(
        where={"workspaceId": workspace_id, "action": {"in": REVIEW_ACTIONS}, "createdAt": {"gte": since},
               "targetType": "document"},
        order={"createdAt": "desc"},
        take=_MAX_REVIEWS,
    )
    corrected_ids = {e.targetId for e in entries if e.action == "document.corrected" and e.targetId}
    doc_ids = list({e.targetId for e in entries if e.targetId})

    docs = await db.documentlog.find_many(
        where={"id": {"in": doc_ids}, "workspaceId": workspace_id}, include={"template": True},
    ) if doc_ids else []
    corrections = {
        c.documentLogId: c
        for c in (await db.extractioncorrection.find_many(where={"documentLogId": {"in": list(corrected_ids)}})
                  if corrected_ids else [])
    }

    total = FieldTally()
    per_template: dict[str, TemplateTally] = {}
    for doc in docs:
        correction = corrections.get(doc.id)
        if correction is not None:
            reviewed, unchanged = compare(_load(correction.originalJson), _load(correction.correctedJson))
        else:  # approved as extracted: every field with a value was right
            reviewed, unchanged = compare(_load(doc.extractedJson), _load(doc.extractedJson))
        total.add(reviewed, unchanged)
        if doc.templateId:
            tally = per_template.setdefault(
                doc.templateId,
                TemplateTally(doc.templateId, doc.template.name if doc.template else "Deleted template"),
            )
            tally.documents += 1
            tally.fields.add(reviewed, unchanged)

    reviewed_in_window = sum(1 for d in docs if d.createdAt >= since)
    succeeded = await db.documentlog.count(
        where={"workspaceId": workspace_id, "status": "SUCCESS", "createdAt": {"gte": since}},
    )
    return ReviewStats(
        days=days,
        reviewed_documents=len(docs),
        corrected_documents=sum(1 for d in docs if d.id in corrected_ids),
        no_review_documents=max(0, succeeded - reviewed_in_window),
        fields=total,
        templates=sorted(per_template.values(), key=lambda t: (-t.documents, t.name)),
    )
