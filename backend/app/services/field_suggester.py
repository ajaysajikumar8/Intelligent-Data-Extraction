"""
field_suggester.py — propose template fields from one sample document (ADR 019).

The AI sees the sample and answers with a list of fields. Its answer is never trusted: every
field is rebuilt from the allowed keys only, names are made safe, unknown types become text,
roles are kept only when valid and unused, and counts are capped. The result always passes
`field_spec.validate_schema`. Nothing is stored here: the user edits the proposal in the
field builder and saves it like any other template.
"""

import json
import re
from dataclasses import dataclass
from typing import Any

from app.core import field_spec

MAX_SUGGESTED_FIELDS = 30
MAX_SUGGESTED_COLUMNS = 15
MAX_SAMPLE_CHARS = 50_000
_MAX_NAME = 100
_MAX_TEMPLATE_DESCRIPTION = 500

PROMPT = f"""You design data-extraction templates for business documents.

Look at the sample document and list the fields a business would want to capture from every
document of this kind. Return ONLY a JSON object, no markdown, in exactly this shape:

{{
  "name": "a short title in plain words, e.g. Supplier invoice",
  "description": "one sentence describing the kind of document",
  "fields": [
    {{"name": "invoice_number", "type": "text", "description": "where or how it is printed",
      "required": true, "role": "document_number"}},
    {{"name": "line_items", "type": "list", "role": "line_items",
      "columns": [{{"name": "description", "type": "text"}}, {{"name": "amount", "type": "money"}}]}}
  ]
}}

Rules:
- "name": lowercase snake_case, in English, describing the field, never a value from the document.
- "type": one of text, number, date, money, boolean, list. Use money for amounts, date for dates,
  list for repeated rows such as line items (give its columns; a column cannot be a list).
- "required": true only for fields every document of this kind must have.
- "role", only where it fits, each at most once: {", ".join(field_spec.ROLES)}.
  vendor_name is the company that issued or sent the document (supplier, seller, sender).
- "description": short, says what the field is, never contains values from the document.
- At most {MAX_SUGGESTED_FIELDS} fields, in the order they appear on the document. Skip
  signatures, page numbers and boilerplate text.
"""


@dataclass
class Suggestion:
    name: str
    description: str | None
    schema: dict[str, Any]  # field-builder specs, in order


class UnusableSuggestion(ValueError):
    """The AI's answer could not be read or held no usable field."""


def parse(raw: str) -> Suggestion:
    """Turn the AI's raw answer into a valid suggestion, or raise UnusableSuggestion."""
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = "\n".join(line for line in cleaned.splitlines() if not line.startswith("```")).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise UnusableSuggestion("not JSON") from exc
    if not isinstance(data, dict):
        raise UnusableSuggestion("not an object")

    fields = data.get("fields")
    schema = _fields(fields if isinstance(fields, list) else [], MAX_SUGGESTED_FIELDS, nested=False)
    if not schema:
        raise UnusableSuggestion("no fields")
    errors = field_spec.validate_schema(schema)
    if errors:  # sanitising should make this impossible; never hand out an invalid schema
        raise UnusableSuggestion("; ".join(errors))
    return Suggestion(
        name=_title(data.get("name")) or "New template",
        description=_text(data.get("description"), _MAX_TEMPLATE_DESCRIPTION),
        schema=schema,
    )


def _fields(items: list[Any], cap: int, nested: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    roles_seen: set[str] = set()
    for item in items:
        if len(out) >= cap:
            break
        if not isinstance(item, dict):
            continue
        name = _unique(safe_name(item.get("name")), out)
        if name is None:
            continue
        ftype = item.get("type") if item.get("type") in field_spec.FIELD_TYPES else "text"
        spec: dict[str, Any] = {"type": ftype}
        if ftype == "list":
            columns = item.get("columns", item.get("items"))
            if nested or not isinstance(columns, list):
                continue  # a list column, or a list without columns: drop it
            spec["items"] = _fields(columns, MAX_SUGGESTED_COLUMNS, nested=True)
            if not spec["items"]:
                continue
        description = _text(item.get("description"), field_spec.MAX_DESCRIPTION)
        if description:
            spec["description"] = description
        if item.get("required") is True:
            spec["required"] = True
        role = item.get("role")
        if not nested and role in field_spec.ROLES and role not in roles_seen:
            spec["role"] = role
            roles_seen.add(role)
        out[name] = spec
    return out


def safe_name(value: Any) -> str | None:
    """`Invoice No.` → `invoice_no`; None when nothing usable is left."""
    if not isinstance(value, str):
        return None
    name = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")[:64].rstrip("_")
    if not name:
        return None
    if name[0].isdigit():
        name = f"field_{name}"[:64]
    return name


def _unique(name: str | None, taken: dict[str, Any]) -> str | None:
    if name is None or name not in taken:
        return name
    for n in range(2, 100):
        candidate = f"{name[:60]}_{n}"
        if candidate not in taken:
            return candidate
    return None


def _title(value: Any) -> str | None:
    """Template name for people: models sometimes answer `sales_invoice`; show `Sales invoice`."""
    text = _text(value, _MAX_NAME)
    if text and " " not in text and "_" in text:
        text = text.replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else None


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())[:limit]
    return text or None
