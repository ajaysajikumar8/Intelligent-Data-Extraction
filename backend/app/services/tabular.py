"""
tabular.py — a template's extractions as a table: one row per document (or per line item).

Shared by the results table (`GET /templates/{id}/rows`) and the spreadsheet export so both
always show the same columns and values. Pure functions: callers fetch the rows.
"""

import json
from dataclasses import asdict, dataclass
from typing import Any, Literal

from app.core import field_spec

LineItems = Literal["collapse", "expand"]

_LEGACY_KINDS = {"string": "text", "number": "number", "integer": "number", "boolean": "boolean",
                 "array": "list", "object": "list"}


@dataclass
class Column:
    key: str  # value key in each row; "line_items.amount" for an expanded list column
    label: str
    type: str  # text | number | date | money | boolean | list


def _label(name: str) -> str:
    return name.replace("_", " ").replace(".", " · ").strip().capitalize() or name


def _kind(spec: field_spec.FieldSpec) -> str:
    if spec.type:
        return spec.type
    # Legacy values: first word decides ("array of objects with ..." → list)
    first = str(spec.legacy).lower().split(maxsplit=1)
    return _LEGACY_KINDS.get(first[0], "text") if first else "text"


def _as_dict(value: Any) -> dict[str, Any]:
    """Prisma Json may arrive as a dict, a JSON string, or a wrapper with `.data`."""
    if hasattr(value, "data"):
        value = value.data
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _expand_field(fields: list[field_spec.FieldSpec]) -> field_spec.FieldSpec | None:
    """The list that "one row per line item" expands: the line_items role, else the first list."""
    lists = [f for f in fields if _kind(f) == "list"]
    return next((f for f in lists if f.role == "line_items"), lists[0] if lists else None)


def build(
    schema: Any, documents: list[Any], line_items: LineItems = "collapse"
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    (columns, rows) for `documents` (DocumentLog-like objects) of one template.

    Columns follow the template's current fields, then any extra keys older documents have
    (from earlier template versions), so nothing extracted is hidden. Each row carries the
    document's id, file name, status and date next to its values.
    """
    fields = field_spec.parse(schema)
    data = [_as_dict(d.extractedJson) for d in documents]
    known = {f.name for f in fields}
    extras = [k for row in data for k in row if k not in known]
    for key in dict.fromkeys(extras):  # ordered, de-duplicated
        fields.append(field_spec.FieldSpec(name=key, type=None, legacy=_guess_legacy(data, key)))

    expand = _expand_field(fields) if line_items == "expand" else None
    columns: list[Column] = []
    for f in fields:
        if expand is not None and f.name == expand.name:
            item_keys = [i.name for i in f.items] or _item_keys(data, f.name)
            item_types = {i.name: _kind(i) for i in f.items}
            columns += [Column(f"{f.name}.{k}", _label(f"{f.name}.{k}"), item_types.get(k, "text")) for k in item_keys]
        else:
            columns.append(Column(f.name, _label(f.name), _kind(f)))

    rows: list[dict[str, Any]] = []
    for doc, values in zip(documents, data):
        base = {
            "documentId": doc.id,
            "fileName": doc.fileName,
            "status": str(getattr(doc.status, "value", doc.status)),
            "createdAt": doc.createdAt.isoformat(),
        }
        top = {f.name: values.get(f.name) for f in fields if expand is None or f.name != expand.name}
        items = values.get(expand.name) if expand is not None else None
        if expand is None or not isinstance(items, list) or not items:
            rows.append({**base, "values": top})
            continue
        for item in items:
            item = item if isinstance(item, dict) else {"value": item}
            rows.append({**base, "values": {**top, **{f"{expand.name}.{k}": v for k, v in item.items()}}})
    return [asdict(c) for c in columns], rows


def _guess_legacy(data: list[dict[str, Any]], key: str) -> str:
    sample = next((row[key] for row in data if row.get(key) is not None), None)
    if isinstance(sample, bool):
        return "boolean"
    if isinstance(sample, (int, float)):
        return "number"
    if isinstance(sample, (list, dict)):
        return "array"
    return "string"


def _item_keys(data: list[dict[str, Any]], name: str) -> list[str]:
    keys = [k for row in data for item in (row.get(name) or []) if isinstance(item, dict) for k in item]
    return list(dict.fromkeys(keys)) or ["value"]


def cell_text(value: Any) -> Any:
    """A value as it should appear in one spreadsheet cell (lists summarised, objects as JSON)."""
    if isinstance(value, list):
        return f"{len(value)} item{'s' if len(value) != 1 else ''}"
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return value
