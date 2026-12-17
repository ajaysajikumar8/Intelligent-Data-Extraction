"""
field_spec.py — the shape of a template's fields (see docs/adr/016-field-spec-format.md).

A template's `schema` maps field names to either:
  • a legacy type string — "string", "number", "array of objects with a, b", ... — kept
    valid forever and validated exactly as before, or
  • a field spec written by the field builder:
        {"type": "date", "description": "Date printed as Invoice Date",
         "required": true, "role": "document_date"}
    A "list" spec carries its columns: {"type": "list", "items": {"description": {"type": "text"}}}.

Both forms can sit in the same template, so nothing stored today changes meaning.
"""

import re
from dataclasses import dataclass, field
from typing import Any

FIELD_TYPES = ("text", "number", "date", "money", "boolean", "list")

# What a field *means*, independent of its name. Later features (checks, duplicate detection,
# exports) read roles instead of guessing from field names.
ROLES = (
    "vendor_name",
    "document_number",
    "document_date",
    "subtotal",
    "tax",
    "total",
    "currency",
    "document_type",
    "line_items",
)

MAX_FIELDS = 60
MAX_LIST_COLUMNS = 30
MAX_DESCRIPTION = 300
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

# How each spec type is described to the model.
_PROMPT_TYPES = {
    "text": "text",
    "number": "number",
    "date": "date, exactly as printed",
    "money": "number (amount only: no currency symbol, no thousands separators)",
    "boolean": "true or false",
}

_LEGACY_TYPES: dict[str, Any] = {
    "string": str,
    "number": float,
    "integer": int,
    "boolean": bool,
    "array": list,
    "object": dict,
}
_SPEC_TYPES: dict[str, Any] = {
    "text": str,
    "number": float,
    "date": str,
    "money": float,
    "boolean": bool,
    "list": list,
}


@dataclass
class FieldSpec:
    name: str
    type: str | None  # one of FIELD_TYPES, or None for a legacy value
    description: str | None = None
    required: bool = False
    role: str | None = None
    items: list["FieldSpec"] = field(default_factory=list)
    legacy: Any = None  # the original legacy value, untouched


def is_spec(value: Any) -> bool:
    """True for a field-builder spec, False for anything legacy (including nested legacy objects)."""
    return isinstance(value, dict) and value.get("type") in FIELD_TYPES


def parse(schema: Any) -> list[FieldSpec]:
    """All fields of a template schema, in order. Never raises: unknown shapes become legacy fields."""
    if not isinstance(schema, dict):
        return []
    return [_parse_one(name, value) for name, value in ordered(schema).items()]


# PostgreSQL stores Json as jsonb, which does not keep key order. Spec fields therefore carry a
# `position`, stamped from the order the client sent them in, and every read sorts by it. Legacy
# values cannot carry one: they keep the stored order, after the positioned fields.

def stamp_positions(schema: dict[str, Any]) -> dict[str, Any]:
    """Copy of `schema` with each spec field (and list column) numbered in its current order."""
    out: dict[str, Any] = {}
    for i, (name, value) in enumerate(schema.items()):
        if is_spec(value):
            value = {**value, "position": i}
            if isinstance(value.get("items"), dict):
                value["items"] = stamp_positions(value["items"])
        out[name] = value
    return out


def ordered(schema: Any) -> Any:
    """`schema` with spec fields (and list columns) sorted by `position`, legacy fields after."""
    if not isinstance(schema, dict):
        return schema
    def key(item: tuple[str, Any]) -> tuple[int, int]:
        value = item[1]
        pos = value.get("position") if is_spec(value) else None
        return (0, pos) if isinstance(pos, int) else (1, 0)
    out: dict[str, Any] = {}
    for name, value in sorted(schema.items(), key=key):  # stable: legacy fields keep stored order
        if is_spec(value) and isinstance(value.get("items"), dict):
            value = {**value, "items": ordered(value["items"])}
        out[name] = value
    return out


def for_client(schema: Any) -> Any:
    """`schema` in field order without the storage-only `position` keys (API responses)."""
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for name, value in ordered(schema).items():
        if is_spec(value):
            value = {k: v for k, v in value.items() if k != "position"}
            if isinstance(value.get("items"), dict):
                value["items"] = for_client(value["items"])
        out[name] = value
    return out


def _parse_one(name: str, value: Any) -> FieldSpec:
    if not is_spec(value):
        return FieldSpec(name=name, type=None, legacy=value)
    items = value.get("items") if value["type"] == "list" else None
    return FieldSpec(
        name=name,
        type=value["type"],
        description=value.get("description") or None,
        required=bool(value.get("required")),
        role=value.get("role") or None,
        items=[_parse_one(k, v) for k, v in ordered(items).items()] if isinstance(items, dict) else [],
    )


def validate_schema(schema: dict[str, Any]) -> list[str]:
    """
    Problems with the field-builder specs in `schema` (empty list = valid).
    Legacy values are not checked, so every schema accepted before stays accepted.
    """
    specs = [(name, value) for name, value in schema.items() if is_spec(value)]
    if not specs:
        return []
    errors: list[str] = []
    if len(schema) > MAX_FIELDS:
        errors.append(f"A template can have at most {MAX_FIELDS} fields.")
    roles_seen: set[str] = set()
    for name, value in specs:
        errors.extend(_check_spec(name, value, nested=False, roles_seen=roles_seen))
    return errors


def _check_spec(
    name: str, value: dict[str, Any], nested: bool, roles_seen: set[str], parent: str | None = None
) -> list[str]:
    errors: list[str] = []
    where = f"Column '{parent}.{name}'" if parent else f"Field '{name}'"
    if not _NAME_RE.match(name):
        errors.append(f"{where}: use letters, numbers and underscores only, starting with a letter.")
    unknown = set(value) - {"type", "description", "required", "role", "items", "position"}
    if unknown:
        errors.append(f"{where}: unknown setting(s) {', '.join(sorted(unknown))}.")
    ftype = value.get("type")
    if ftype not in FIELD_TYPES:
        errors.append(f"{where}: type must be one of {', '.join(FIELD_TYPES)}.")
    elif nested and ftype == "list":
        errors.append(f"{where}: a list column cannot be another list.")
    description = value.get("description")
    if description is not None and (not isinstance(description, str) or len(description) > MAX_DESCRIPTION):
        errors.append(f"{where}: description must be text of at most {MAX_DESCRIPTION} characters.")
    if "required" in value and not isinstance(value["required"], bool):
        errors.append(f"{where}: required must be true or false.")
    role = value.get("role")
    if role is not None:
        if role not in ROLES:
            errors.append(f"{where}: role must be one of {', '.join(ROLES)}.")
        elif not nested and role in roles_seen:
            errors.append(f"{where}: role '{role}' is already used by another field.")
        roles_seen.add(role)
    items = value.get("items")
    if ftype == "list":
        if not isinstance(items, dict) or not items:
            errors.append(f"{where}: a list needs at least one column.")
        elif len(items) > MAX_LIST_COLUMNS:
            errors.append(f"{where}: a list can have at most {MAX_LIST_COLUMNS} columns.")
        else:
            for col, col_value in items.items():
                if not isinstance(col_value, dict):
                    errors.append(f"Column '{name}.{col}': must be a field setting.")
                else:
                    errors.extend(_check_spec(col, col_value, nested=True, roles_seen=set(), parent=name))
    elif items is not None:
        errors.append(f"{where}: only a list can have columns.")
    return errors


def to_prompt(schema: Any) -> Any:
    """
    The target schema as shown to the model. Legacy values pass through unchanged, so prompts
    for existing templates are byte-for-byte what they were.
    """
    if not isinstance(schema, dict):
        return schema
    return {name: (_describe(value) if is_spec(value) else value) for name, value in ordered(schema).items()}


def _describe(value: dict[str, Any]) -> Any:
    if value["type"] == "list":
        items = ordered(value.get("items") or {})
        return [{col: (_describe(v) if is_spec(v) else v) for col, v in items.items()}]
    text = _PROMPT_TYPES[value["type"]]
    if value.get("description"):
        text += f" - {value['description']}"
    if value.get("required"):
        text += " (required)"
    return text


def python_type(value: Any) -> Any:
    """The Python type a field validates against (Any when the legacy value is not a known type)."""
    if is_spec(value):
        return _SPEC_TYPES[value["type"]]
    return _LEGACY_TYPES.get(str(value).lower(), Any)


def required_fields(schema: Any) -> list[str]:
    """Top-level fields marked required in the field builder."""
    return [f.name for f in parse(schema) if f.required]
