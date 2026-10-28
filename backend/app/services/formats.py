"""
formats.py — read printed dates and amounts using the workspace's format preferences (ADR 017).

The same text can mean different things: "05/04/2026" is 5 April or May 4, "1.234" is one
thousand or one point two. We never guess. A value converts only when it has one possible
reading under the workspace's preferences; anything else is returned with a reason so the
document goes to review, keeping the printed original for the reviewer.

Pure functions, no I/O.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

DateOrder = Literal["DMY", "MDY"]
DateFormat = Literal["ISO", "DMY", "MDY"]
DecimalSeparator = Literal["DOT", "COMMA"]


@dataclass(frozen=True)
class Formats:
    """A workspace's preferences. None = "ask me when unsure"."""
    date_order: DateOrder | None = None
    date_format: DateFormat = "ISO"
    decimal_separator: DecimalSeparator | None = None


@dataclass(frozen=True)
class Parsed:
    """
    Result of reading one printed value.
    `value` is set only when exactly one reading exists. Otherwise `problem` says why and
    `options` holds the possible readings (ISO dates / numbers) for a one-click choice.
    """
    value: object | None = None
    problem: str | None = None  # ambiguous | order_mismatch | two_digit_year | unreadable
    options: tuple = ()


# ── Dates ──────────────────────────────────────────────────────────────────

_MONTHS = {
    name: i
    for i, names in enumerate(
        [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
         ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
         ("oct", "october"), ("nov", "november"), ("dec", "december")],
        start=1,
    )
    for name in names
}
_NUMERIC = re.compile(r"^(\d{1,4})[./\-\s](\d{1,2})[./\-\s](\d{1,4})$")
_DAY_MONTH_NAME_YEAR = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?[\s.\-/]*([a-z]+)\.?[\s.,\-/]*(\d{2,4})$")
_MONTH_NAME_DAY_YEAR = re.compile(r"^([a-z]+)\.?[\s.\-/]*(\d{1,2})(?:st|nd|rd|th)?[\s.,\-/]*(\d{2,4})$")


def _make(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _year(text: str) -> tuple[int, bool]:
    """(four-digit year, was it printed with two digits?)."""
    y = int(text)
    return (2000 + y, True) if len(text) <= 2 else (y, False)


def parse_date(text: str, order: DateOrder | None) -> Parsed:
    """Read a printed date. Returns an ISO `date` in `value`, or a problem with options."""
    iso_datetime = re.match(r"^(\d{4}-\d{2}-\d{2})[t ]\d", text.strip().lower())
    raw = iso_datetime.group(1) if iso_datetime else text.strip().lower().replace(",", " ").strip()
    raw = re.sub(r"\s+", " ", raw)
    if not raw:
        return Parsed(problem="unreadable")

    # Month written as a word: never ambiguous about day vs month.
    for pattern, day_first in ((_DAY_MONTH_NAME_YEAR, True), (_MONTH_NAME_DAY_YEAR, False)):
        m = pattern.match(raw)
        if m:
            day_s, month_s, year_s = (m.group(1), m.group(2), m.group(3)) if day_first else (m.group(2), m.group(1), m.group(3))
            month = _MONTHS.get(month_s)
            if month is None:
                break
            year, short = _year(year_s)
            value = _make(year, month, int(day_s))
            if value is None:
                return Parsed(problem="unreadable")
            return Parsed(problem="two_digit_year", options=(value,)) if short else Parsed(value=value)

    m = _NUMERIC.match(raw)
    if not m:
        return Parsed(problem="unreadable")
    a, b, c = m.groups()

    if len(a) == 4:  # Year first: 2026-04-05. Year-day-month does not occur in practice.
        value = _make(int(a), int(b), int(c))
        return Parsed(value=value) if value else Parsed(problem="unreadable")

    year, short = _year(c)
    as_dmy = _make(year, int(b), int(a))
    as_mdy = _make(year, int(a), int(b))
    readings = tuple(dict.fromkeys(v for v in (as_dmy, as_mdy) if v))  # same date both ways → one
    if not readings:
        return Parsed(problem="unreadable")
    if short:
        return Parsed(problem="two_digit_year", options=readings)
    if len(readings) == 1:
        only = readings[0]
        # One valid reading, but it contradicts the workspace's stated order.
        if order == "DMY" and only != as_dmy or order == "MDY" and only != as_mdy:
            return Parsed(problem="order_mismatch", options=readings)
        return Parsed(value=only)
    if order is None:
        return Parsed(problem="ambiguous", options=readings)
    return Parsed(value=as_dmy if order == "DMY" else as_mdy)


def format_date(value: date, fmt: DateFormat) -> str:
    if fmt == "DMY":
        return value.strftime("%d/%m/%Y")
    if fmt == "MDY":
        return value.strftime("%m/%d/%Y")
    return value.isoformat()


def date_label(value: date) -> str:
    """Unambiguous human form for review choices: "5 Apr 2026"."""
    return f"{value.day} {value.strftime('%b %Y')}"


# ── Amounts ────────────────────────────────────────────────────────────────

_AMOUNT_NOISE = re.compile(r"[^\d.,\-()]")


def parse_amount(value: object, separator: DecimalSeparator | None) -> Parsed:
    """
    Read a printed amount: "₹1,23,456.00", "$ 1,250.50", "1.234,50 €", "(1,250.00)".
    Numbers pass through. "1,234" / "1.234" (one separator, three digits after) is ambiguous
    unless the workspace says which separator marks decimals.
    """
    if isinstance(value, bool):
        return Parsed(problem="unreadable")
    if isinstance(value, (int, float)):
        return Parsed(value=float(value))
    if not isinstance(value, str):
        return Parsed(problem="unreadable")

    text = value.strip()
    negative = text.startswith("(") and text.endswith(")") or text.endswith("-") or text.startswith("-")
    cleaned = _AMOUNT_NOISE.sub("", text).strip("()-")
    if not cleaned or not re.search(r"\d", cleaned):
        return Parsed(problem="unreadable")

    commas, dots = cleaned.count(","), cleaned.count(".")
    if commas and dots:
        # Both present: whichever comes last is the decimal mark.
        decimal = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        number = _join(cleaned, decimal)
    elif commas or dots:
        mark = "," if commas else "."
        parts = cleaned.split(mark)
        if len(parts) > 2:  # 1,23,456 or 1.234.567: grouping only
            number = cleaned.replace(mark, "")
        elif len(parts[1]) != 3:  # 12,5 or 1.50: only a decimal reading makes sense
            number = _join(cleaned, mark)
        else:  # 1,234 or 1.234: thousands or decimals?
            if separator is None:
                as_thousands = float(cleaned.replace(mark, ""))
                as_decimal = float(_join(cleaned, mark))
                sign = -1 if negative else 1
                return Parsed(problem="ambiguous", options=(sign * as_thousands, sign * as_decimal))
            decimal_mark = "." if separator == "DOT" else ","
            number = _join(cleaned, mark) if mark == decimal_mark else cleaned.replace(mark, "")
    else:
        number = cleaned

    try:
        amount = float(number)
    except ValueError:
        return Parsed(problem="unreadable")
    return Parsed(value=-amount if negative else amount)


def _join(text: str, decimal: str) -> str:
    """Drop grouping marks and turn the decimal mark into '.'."""
    group = "." if decimal == "," else ","
    return text.replace(group, "").replace(decimal, ".")
