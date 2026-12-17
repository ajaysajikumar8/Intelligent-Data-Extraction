# ADR 017 — Business checks and document format preferences

- **Status:** Accepted (2026-10-28): Phase 2 of `docs/implementation-plan.md`

## Context

Model confidence turned out to be unreliable: every field came back "High" in testing, so NEEDS_REVIEW never triggered. Printed
values are also ambiguous. `05/04/2026` is 5 April in India and May 4 in the US, and `1.234` is one thousand or one point two. A
wrong date or amount that looks right is worse than a document waiting for review.

## Decision

1. **Deterministic checks, never the LLM** (`services/business_checks.py`). They run in two passes around schema validation.
   - **`normalise`** runs before validation. It reads printed dates and amounts in field-builder `date`, `number` and `money` fields,
     including list columns, using the workspace's preferences (`services/formats.py`).
   - **`verify`** runs after validation:
     - Totals: line amounts vs subtotal, then subtotal + tax vs total.
     - Credit notes: when `document_type` mentions "credit", money-role fields and line amounts become negative (an info check).
     - Duplicates: a fingerprint of the normalised vendor + document number + total.
   - Both passes run again when a reviewer approves (`/correct`). The reviewer's decision is final: remaining warnings are recorded
     but do not block approval.
2. **Never guess.** A value converts only when it has exactly one reading under the workspace's preferences. Otherwise it gets a
   warning with the printed `original` and the possible readings in `options`, so the review screen can offer one-click choices.
   - Dates keep the printed text.
   - Amounts become null, because a number field cannot hold text.
   - The cases that are flagged: an ambiguous date with no preference set, a date that contradicts the preference
     (`25/04/2026` under month-first), a two-digit year, an impossible or unreadable date, and `1,234` / `1.234` with no decimal
     preference set.
   - Unambiguous values always convert: `25/04/2026`, `5 Apr 2026`, `2026-04-05`, `1,234.56`, `₹1,23,456.00`.
3. **Workspace preferences** are new Workspace columns, set with `PUT /workspaces/current/preferences`. Only the owner can change
   them, and every change is recorded in the activity log. They apply to new documents only.
   - `dateOrder` is `DMY`, `MDY` or null. Null means "ask me when unsure" and is the default.
   - `dateFormat` is the saved format: `ISO` (the default), `DMY` or `MDY`.
   - `decimalSeparator` is `DOT`, `COMMA` or null ("ask me when unsure").

   The UI asks in context: the first ambiguous value on the review screen offers to remember the answer. Per-template and
   per-supplier formats are out of scope for now.
4. **Status.** Any `warning` check sets NEEDS_REVIEW, alongside low confidence and empty required fields. There is no new status
   or webhook event type.
5. **Storage and API.** `DocumentLog.checks` holds a list of `{code, severity, field, message, original?, options?,
   relatedDocumentId?}`, and `DocumentLog.fingerprint` is indexed with `workspaceId`.
   - The SUCCESS webhook payload gains `checks`. The NEEDS_REVIEW payload gains `reviewReasons`: warning codes only, because values
     are not final until approved.
   - A template can switch off `totals_mismatch`, `credit_note_sign` and `duplicate_document` through `Template.checkSettings`
     `{"disabled": [...]}`. Reading dates and amounts cannot be switched off.
6. **Legacy templates are untouched.** Checks read field-builder specs and roles only. Plain type strings get no normalisation and
   no rules, exactly as before.

## Consequences

- Phase 1's `field_spec.coerce_number` is replaced by `formats.parse_amount`, which respects preferences. On spec fields an
  unreadable amount now sends the document to review instead of failing it.
- Each finished document costs two extra indexed queries: one for the duplicate lookup and one for the original's expiry.
- Duplicate detection is a warning only. Two identical documents processed at the same moment may both pass.
- Checks are also a defence against prompt injection: numbers changed by text injected into a document will not add up.
