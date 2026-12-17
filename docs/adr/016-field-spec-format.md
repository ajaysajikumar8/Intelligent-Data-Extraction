# ADR 016 — Field-builder template format, roles and the results table

- **Status:** Accepted (2026-10-27): Phase 1 of `docs/implementation-plan.md`

## Context

Templates were authored as raw JSON (`{"total": "number"}`), and results were shown as raw JSON. Non-technical users (bookkeepers,
ops staff) cannot use either. Later features (business checks, duplicate detection, exports) also need to know what a field *means*
(the total, the document date) without guessing from its name. Existing templates, API clients and webhook payloads must keep working.

## Decision

1. **Same `Template.schema` column, richer values.** A field's value may be a legacy type string, as before, or a spec
   `{type, description?, required?, role?, items?}`.
   - `type` is one of `text | number | date | money | boolean | list`.
   - `items` holds the columns of a `list` field, one level deep.
   - `role` is optional and drawn from a fixed set: `vendor_name, document_number, document_date, subtotal, tax, total, currency,
     document_type, line_items`. Each role can be used by at most one field per template.
   - Both value forms can sit in one template. A dict counts as a spec only when its `type` is one of the spec types, so a legacy
     nested object such as `{"type": "string"}` keeps its old meaning.

   We rejected a separate metadata column because it would drift from what the JSON editor shows.
2. **Legacy behaviour is frozen.** The rules live in `core/field_spec.py`.
   - Legacy values pass through the prompt unchanged and validate exactly as before.
   - The API checks only spec values: name pattern, known settings, at most 60 fields and 30 list columns, hints of at most
     300 characters, no nested lists.
   - The dashboard's builder (`lib/fieldSpec.ts`) writes an untouched legacy field back verbatim. A value it cannot represent
     appears as a locked "custom" row.
   - Existing workspace templates are never migrated.
3. **Prompt and validation.**
   - Spec fields are described to the model as `type - hint (required)`, and dates are requested "exactly as printed".
     Converting dates to ISO is a Phase 2 check, which keeps the printed original.
   - Spec `number` and `money` values that the model returns as printed amounts (`₹1,23,456.00`, `$ 1,250.50`) are cleaned before
     validation. Ambiguous formats (`1.234,50`) are left to fail validation, never guessed.
4. **Required fields go to review.** If a field marked `required` comes back empty, its confidence is set to `Low`, which already
   routes the document to NEEDS_REVIEW (ADR 012). No new status, so webhook filters are unchanged.
5. **Results table.**
   - `GET /templates/{id}/rows` (paged by document) and `GET /templates/{id}/export.xlsx` (at most 5,000 documents) are both built
     by `services/tabular.py`, so the table and the file always agree.
   - Columns are the template's current fields, then any keys older documents still carry. `lineItems=expand` produces one row per
     line item: it expands the `line_items` role, or else the first list.
   - Only SUCCESS and NEEDS_REVIEW documents are included by default.
   - Excel cells use the same formula-injection guard as the CSV export.
6. **Field order.** PostgreSQL stores Json as `jsonb`, which does not keep key order, so templates were already coming back in
   key-length order.
   - On every write the API stamps each spec field and list column with `position`, in the order the client sent them.
   - Reads sort by position, and responses return the ordered schema with `position` stripped, so it is purely a storage detail.
   - Legacy string fields cannot carry a position. They keep the stored order and come after the positioned fields.
7. **Library templates** (`core/template_library.py`) use the new format with roles set. Copies already in workspaces are untouched.

## Consequences

- API clients reading `GET /templates` may now see object values, but only for templates created or edited in the builder.
- No migration in this phase. The existing `[workspaceId, templateId]` index serves the table. At large per-template volumes, add
  `[workspaceId, templateId, createdAt]`.
- The export is built in memory. Past the 5,000-document cap it needs streaming or a background job (#19).
- Roles now exist for Phase 2: totals, credit-note sign, duplicate fingerprint and ISO dates.
