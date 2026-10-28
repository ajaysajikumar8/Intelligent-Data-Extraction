"""
spreadsheet.py — write a results table (services/tabular.py) as an .xlsx workbook.
"""

import io
import re
from datetime import datetime
from typing import Any

from app.services.tabular import cell_text

_META_HEADERS = ["Document", "Status", "Received"]
# Excel's sheet-name limits: 31 characters, none of []:*?/\
_SHEET_NAME_FORBIDDEN = re.compile(r"[\[\]:*?/\\]")
_FORMULA_START = re.compile(r"^[=+\-@\t\r]")
_PLAIN_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def safe_cell(value: Any) -> Any:
    """
    Extracted values come from untrusted documents. Text starting with = + - @ would be stored
    as a formula, so prefix it with a quote (same rule as the dashboard's CSV export).
    Plain numbers written as text ("-12.50") are left alone.
    """
    value = cell_text(value)
    if isinstance(value, str) and _FORMULA_START.match(value) and not _PLAIN_NUMBER.match(value):
        return f"'{value}"
    return value


def safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "export"


def to_xlsx(sheet_name: str, columns: list[dict[str, Any]], rows: list[dict[str, Any]]) -> bytes:
    from openpyxl import Workbook  # imported here: only exports need it

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title=_SHEET_NAME_FORBIDDEN.sub(" ", sheet_name)[:31] or "Results")
    ws.append(_META_HEADERS + [c["label"] for c in columns])
    for row in rows:
        received = datetime.fromisoformat(row["createdAt"]).replace(tzinfo=None)
        ws.append(
            # File names come from uploaders: guard them like any extracted value.
            [safe_cell(row.get("fileName") or f"Pasted text ({row['documentId'][:8]})"), row["status"], received]
            + [safe_cell(row["values"].get(c["key"])) for c in columns]
        )
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
