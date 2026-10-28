"""
business_checks.py — deterministic checks on extracted data (ADR 017). Never the LLM.

Two passes around schema validation:
  1. normalise()  before validation: read printed dates and amounts in field-builder `date`,
                  `number` and `money` fields using the workspace's format preferences.
                  Anything with more than one reading is left for review, never guessed.
  2. verify()     after validation: totals add up, credit notes are negative, and the
                  fingerprint used for duplicate detection.

Each finding is a Check. Any `warning` sends the document to NEEDS_REVIEW; `info` is shown
but changes nothing. Checks only apply to field-builder specs: legacy templates (plain type
strings) are untouched, so they behave exactly as before.
"""

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from app.core import field_spec
from app.services import formats
from app.services.formats import Formats

WARNING = "warning"
INFO = "info"

# Checks a template may switch off in Template.checkSettings {"disabled": [...]}. Reading
# dates and amounts can't be switched off: a wrong date is worse than a review.
OPTIONAL_CHECKS = ("totals_mismatch", "credit_note_sign", "duplicate_document")

_DATE_MESSAGES = {
    "ambiguous": "This date could be read two ways. Pick the right one.",
    "order_mismatch": "This date doesn't match your workspace's date order. Check it.",
    "two_digit_year": "The year is printed with two digits. Check the full date.",
    "unreadable": "This doesn't look like a date. Check it.",
}
_AMOUNT_MESSAGES = {
    "ambiguous": "This amount could be read two ways. Pick the right one.",
    "unreadable": "This doesn't look like an amount. Check it.",
}
_LINE_AMOUNT_COLUMNS = ("amount", "line_total", "total", "net_amount", "line_amount")


@dataclass
class Check:
    code: str
    severity: str
    field: str | None
    message: str
    original: Any = None  # the printed value, when a value was converted or left for review
    options: list[Any] = field(default_factory=list)  # possible readings, for one-click review
    relatedDocumentId: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, [])}


def has_warnings(checks: list[Check]) -> bool:
    return any(c.severity == WARNING for c in checks)


def disabled_checks(check_settings: Any) -> set[str]:
    if isinstance(check_settings, dict) and isinstance(check_settings.get("disabled"), list):
        return {c for c in check_settings["disabled"] if c in OPTIONAL_CHECKS}
    return set()


# ── Pass 1: read dates and amounts ─────────────────────────────────────────

def normalise(schema: Any, data: dict[str, Any], prefs: Formats) -> tuple[dict[str, Any], list[Check]]:
    """Convert printed dates/amounts in spec fields; returns (new data, checks)."""
    checks: list[Check] = []
    out = dict(data)
    for spec in field_spec.parse(schema):
        if spec.name not in out:
            continue
        if spec.type == "list" and isinstance(out[spec.name], list):
            out[spec.name] = [
                _normalise_row(spec, i, row, prefs, checks) if isinstance(row, dict) else row
                for i, row in enumerate(out[spec.name])
            ]
        elif spec.type in ("date", "number", "money"):
            out[spec.name] = _normalise_value(spec.type, spec.name, out[spec.name], prefs, checks)
    return out, checks


def _normalise_row(spec: field_spec.FieldSpec, index: int, row: dict[str, Any], prefs: Formats,
                   checks: list[Check]) -> dict[str, Any]:
    row = dict(row)
    for col in spec.items:
        if col.name in row and col.type in ("date", "number", "money"):
            row[col.name] = _normalise_value(col.type, f"{spec.name}[{index}].{col.name}", row[col.name], prefs, checks)
    return row


def _normalise_value(ftype: str | None, path: str, value: Any, prefs: Formats, checks: list[Check]) -> Any:
    if value is None or value == "":
        return None
    if ftype == "date":
        if not isinstance(value, str):
            checks.append(Check("date_unreadable", WARNING, path, _DATE_MESSAGES["unreadable"], original=value))
            return None
        parsed = formats.parse_date(value, prefs.date_order)
        if parsed.value is not None:
            converted = formats.format_date(parsed.value, prefs.date_format)  # type: ignore[arg-type]
            if converted != value.strip():
                checks.append(Check("date_converted", INFO, path, f"Printed as {value.strip()}", original=value))
            return converted
        checks.append(Check(
            f"date_{parsed.problem}", WARNING, path, _DATE_MESSAGES[parsed.problem or "unreadable"],
            # Options are ISO whatever the saved format: unambiguous, and approval converts them.
            original=value, options=[d.isoformat() for d in parsed.options],
        ))
        return value  # keep the printed text; the reviewer picks the right reading
    parsed = formats.parse_amount(value, prefs.decimal_separator)
    if parsed.value is not None:
        return parsed.value
    checks.append(Check(
        f"amount_{parsed.problem}", WARNING, path, _AMOUNT_MESSAGES[parsed.problem or "unreadable"],
        original=value, options=list(parsed.options),
    ))
    return None  # a number field can't hold text; the original is in the check


# ── Pass 2: business rules ─────────────────────────────────────────────────

def _role_field(fields: list[field_spec.FieldSpec], role: str) -> field_spec.FieldSpec | None:
    return next((f for f in fields if f.role == role), None)


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def verify(schema: Any, data: dict[str, Any], disabled: set[str]) -> tuple[dict[str, Any], list[Check]]:
    """Totals and credit-note sign on validated data; returns (possibly adjusted data, checks)."""
    fields = field_spec.parse(schema)
    checks: list[Check] = []
    data = dict(data)

    if "credit_note_sign" not in disabled:
        data = _credit_note_sign(fields, data, checks)
    if "totals_mismatch" not in disabled:
        _totals(fields, data, checks)
    return data, checks


def _credit_note_sign(fields: list[field_spec.FieldSpec], data: dict[str, Any], checks: list[Check]) -> dict[str, Any]:
    doc_type = _role_field(fields, "document_type")
    if doc_type is None or not re.search(r"credit", str(data.get(doc_type.name) or ""), re.I):
        return data
    flipped = False
    for f in fields:
        if f.role in ("subtotal", "tax", "total"):
            n = _num(data.get(f.name))
            if n is not None and n > 0:
                data[f.name], flipped = -n, True
        if f.type == "list" and isinstance(data.get(f.name), list):
            money_cols = [c.name for c in f.items if c.type == "money"]
            rows = []
            for row in data[f.name]:
                if isinstance(row, dict):
                    row = dict(row)
                    for col in money_cols:
                        n = _num(row.get(col))
                        if n is not None and n > 0:
                            row[col], flipped = -n, True
                rows.append(row)
            data[f.name] = rows
    if flipped:
        checks.append(Check("credit_note_sign", INFO, doc_type.name, "Credit note: amounts stored as negative."))
    return data


def _totals(fields: list[field_spec.FieldSpec], data: dict[str, Any], checks: list[Check]) -> None:
    subtotal_f, tax_f, total_f = (_role_field(fields, r) for r in ("subtotal", "tax", "total"))
    subtotal = _num(data.get(subtotal_f.name)) if subtotal_f else None
    tax = _num(data.get(tax_f.name)) if tax_f else None
    total = _num(data.get(total_f.name)) if total_f else None

    lines_sum, line_count = _line_sum(fields, data)
    tolerance = 0.01 * (line_count + 2)

    if lines_sum is not None and subtotal is not None:
        if abs(lines_sum - subtotal) > tolerance:
            checks.append(Check("totals_mismatch", WARNING, subtotal_f.name,  # type: ignore[union-attr]
                                f"Line items add up to {lines_sum:,.2f}, but the subtotal is {subtotal:,.2f}."))
    elif lines_sum is not None and total is not None and tax is None:
        if abs(lines_sum - total) > tolerance:
            checks.append(Check("totals_mismatch", WARNING, total_f.name,  # type: ignore[union-attr]
                                f"Line items add up to {lines_sum:,.2f}, but the total is {total:,.2f}."))

    if subtotal is not None and tax is not None and total is not None:
        if abs(subtotal + tax - total) > 0.02:
            checks.append(Check("totals_mismatch", WARNING, total_f.name,  # type: ignore[union-attr]
                                f"Subtotal {subtotal:,.2f} + tax {tax:,.2f} = {subtotal + tax:,.2f}, "
                                f"but the total is {total:,.2f}."))


def _line_sum(fields: list[field_spec.FieldSpec], data: dict[str, Any]) -> tuple[float | None, int]:
    """Sum of the line-items amount column, or None when there is nothing to compare."""
    lines = _role_field(fields, "line_items")
    rows = data.get(lines.name) if lines else None
    if not lines or not isinstance(rows, list) or not rows:
        return None, 0
    cols = {c.name: c for c in lines.items}
    amount_col = next((n for n in _LINE_AMOUNT_COLUMNS if n in cols and cols[n].type in ("money", "number")), None)
    if amount_col is None:
        return None, 0
    values = [_num(r.get(amount_col)) for r in rows if isinstance(r, dict)]
    if not values or any(v is None for v in values):
        return None, 0  # a missing line amount makes the comparison meaningless
    return sum(v for v in values if v is not None), len(values)


# ── Duplicates ─────────────────────────────────────────────────────────────

def fingerprint(schema: Any, data: dict[str, Any]) -> str | None:
    """
    sha256 of the normalised vendor + document number + total. None unless both vendor and
    document number are known: without them, two documents can't be told apart reliably.
    """
    fields = field_spec.parse(schema)
    vendor_f, number_f, total_f = (_role_field(fields, r) for r in ("vendor_name", "document_number", "total"))
    vendor = _norm(data.get(vendor_f.name)) if vendor_f else ""
    number = _norm(data.get(number_f.name)) if number_f else ""
    if not vendor or not number:
        return None
    total = _num(data.get(total_f.name)) if total_f else None
    key = f"{vendor}|{number}|{'' if total is None else f'{abs(total):.2f}'}"
    return hashlib.sha256(key.encode()).hexdigest()


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def duplicate_check(field_name: str | None, earlier_id: str, earlier_date: date | None) -> Check:
    when = f" received {earlier_date.isoformat()}" if earlier_date else ""
    return Check("duplicate_document", WARNING, field_name,
                 f"Looks like a document you already sent{when}: same sender, number and total.",
                 relatedDocumentId=earlier_id)
