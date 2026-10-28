# Implementation Plan — Usable by Non-Technical Users

> Status: **Phase 1 built** (2026-10-27, ADR 016). **Phase 2 built** (2026-10-28, ADR 017, 018) and Phase 0's 429 retry; correction stats not done. Phase 0 account items, Phases 3–4 not started. Decisions 1–2 below: rich values in `schema`; warnings force NEEDS_REVIEW. Format preferences (date order, saved date format, decimal separator; ambiguous → review) and storage (R2/S3-compatible via config) decided.
> Inputs: a technical plan from reading the code, a product-manager review, and an end-user review (three personas: a small bookkeeping/CA practice, a distributor office manager, a freelance automation builder). The personas are role-play, not research: validate with real interviews.

## Ground rule: nothing that works today breaks

- The JSON schema editor stays, as an **Advanced (JSON)** tab next to the new field builder.
- Raw JSON output, `/ingest`, API keys, webhooks and the existing inbound secret URL keep their current shapes. New payload fields are **additive** only. One announced exception: `rawInput` becomes null once an original expires (Phase 2).
- Existing templates are never rewritten. They change only when a user saves one from the builder, which already bumps `version`.
- All database changes are additive, nullable Prisma migrations (ADR 014). The `Template.schema` column itself does not change.

## Review verdicts (what we keep, change or defer)

| Item | Verdict | Reason |
|---|---|---|
| Ready-made templates (gallery) | **Keep, first** | Cheapest, highest impact. Non-technical users can't start without it. Backend already exists (`core/template_library.py`, `GET /templates/library`). Make the set niche-specific once a niche is chosen. |
| Field builder | **Keep, minimal** | Name, type, hint, required, plus list columns. Writes the same `schema` column. No rules engine. |
| Side-by-side (original document + fields) | **Keep, high** | This is the trust feature. Highlight unsure or flagged fields per field, not with a single document score. Needs original **file storage** for PDFs and images, which we don't have today. |
| Results table per template | **Keep, high** | Documents as rows is how the target users think. Comes with Excel export. |
| Business checks | **Keep, core differentiator** | Hard-coded checks, no generic rules engine. They give a real review signal while model confidence is still unproven (finding #4). |
| Suggest fields from a sample | **Defer to after checks** | Impressive demo, but a good gallery covers most needs. Mainly helps technical users and odd documents. Costs Gemini calls on the free tier. |
| Excel (.xlsx) export | **Keep** | Small. Closes most of #23. |
| Forwarding email address | **Keep, Phase 4** | Today we only have a secret webhook URL for SendGrid/Mailgun, and only the first attachment is kept. A real address needs a domain, MX records and protection against abuse. |
| Tally export | **Only if the India bookkeeping niche is chosen** | High effort and needs ledger mapping. A deal-maker for that niche, irrelevant to the others. |
| Google Sheets sync | **Defer** | OAuth plus Google app review is slow. CSV/xlsx plus Zapier covers it for now. |
| JSON / API / webhooks | **Keep, no work** | Webhooks are already HMAC-signed. Present them in a "for developers" section, not as the main pitch. |

## Phases

### Phase 0: launch blockers (S, do first)
- Move the platform Gemini key to a **paid tier**. On the free tier Google may use the data for training, which is a deal-breaker for financial documents. Also add **retries on 429** that respect `retryDelay`, and set `GEMINI_FALLBACK_MODEL`.
- Start an **eval set** from real, messy documents (needs interview users) and keep it in the repo, with no personal data.

### Phase 1: niche-neutral usability (no new infrastructure)
**Field spec, the shared building block.** New `backend/app/core/field_spec.py` and a frontend mirror in `frontend/src/lib/fieldSpec.ts`.
- New templates may store rich values in the same `schema` column, for example:
  `{"invoice_date": {"type": "date", "description": "...", "required": true, "role": "document_date"}}`
- Types: `text | number | date | money | boolean | list` (a list has `items` columns, one level deep).
- `role` (optional): `vendor_name, document_number, document_date, subtotal, tax, total, currency, document_type, line_items`. Roles let the checks, duplicate detection, table columns and Tally work without guessing from field names.
- Legacy string values (`"number"`, `"array of objects with …"`) stay valid forever. The builder parses them on a best-effort basis, and anything it can't parse becomes a locked "custom" row that keeps its raw value.
- `extraction_pipeline.py` (`_validate`, `validate_correction`, the `_extract` prompt) reads specs through `field_spec`. Hints are included in the prompt. Limits: at most 60 fields, description at most 300 characters.

**Field builder and gallery.**
- New `components/FieldBuilder.tsx`. `Templates.tsx` gets **Fields | Advanced (JSON)** tabs and gallery cards with a "Use this" button.
- Add to `template_library.py`: invoice (with `document_type`), receipt, bank statement, purchase order, credit note, utility bill. Each has roles set.

**Results table and Excel.**
- `GET /templates/{id}/rows?skip&limit&status&from&to&lineItems=collapse|expand` returns `{columns, rows, total}`. Columns come from the current version plus keys seen in older rows. Logic lives in a new `services/tabular.py`, which every export reuses.
- New index `@@index([workspaceId, templateId, createdAt])`.
- New `pages/Results.tsx`: template picker, table, status chips, expandable line items, and export as one row per document or one row per line item.
- `GET /templates/{id}/export.xlsx` uses `openpyxl` write-only mode. **Force text cells**: openpyxl turns strings starting with `=` into formulas, so apply the same formula-injection guard as `lib/export.ts`.

**Side-by-side for text documents.**
- New `components/DocumentReview.tsx` builds on `ReviewForm`. This works today for pasted text, because `rawInput` is stored.

### Phase 2: trust (checks + original files)
**Business checks.**
- New `services/business_checks.py`. It runs in `run()` after validation and before the status decision, and again in `POST /logs/{id}/correct`. Plain deterministic code, never the LLM.
- New `DocumentLog.checks Json?` holding `[{code, severity, field, message, original?}]`.
- **Any warning sets NEEDS_REVIEW.** No new status or webhook event type, so existing filters keep working.
- Per-template opt-out via `Template.checkSettings Json?`.

The checks:
- **Dates:** fields with `type: date` become ISO, and the printed text is kept in `original`. A new `Workspace.dateOrder` (`DMY`/`MDY`) is asked during onboarding. If a date is ambiguous and no order is set, raise a warning. Legacy `string` fields are never rewritten.
- **Totals:** sum of line amounts vs subtotal, and subtotal + tax vs total, with a tolerance. Money is parsed in code (`1.234,50`, `1,234.50`).
- **Credit notes:** if `document_type = credit_note`, store money-role fields as negative (setting, on by default for new templates).
- **Duplicates:** `DocumentLog.fingerprint String?` = hash of the normalised vendor + document number + total, with index `@@index([workspaceId, fingerprint])`. A match raises a warning that links to the earlier document. Warning only, so a race between two simultaneous documents is acceptable.
- Add `checks` to the webhook payload and to `DocumentLogDetailResponse` (additive).
- These checks are also our main defence against **prompt injection** inside documents, because injected numbers won't add up.

**Original documents: storage and expiry.** Files are required for side-by-side on PDFs and images, which is most real use. We are **not an archive**: every original expires, whatever its format, and there is no "keep forever" setting.
- "Original" means the uploaded **file** and the stored **text** (`rawInput`: pasted text, email bodies without an attachment, text sent to `/ingest`). Text is tiny, but it holds the same bank details, addresses and amounts as a PDF, so it follows the same rules. One promise for customers: "We keep your originals for 24 hours, or 30 days if they need your attention."
- A storage interface with local disk in dev and an S3-compatible bucket in production. Keys follow `ws/{workspaceId}/{docId}`, private, encrypted at rest. A new `DocumentLog.fileKey String?` holds the key, never a public URL. `rawInputUrl` keeps its current meaning (the URL a caller asked us to fetch, ADR 007) and is not reused.
- `GET /logs/{id}/file` streams the file only after a workspace check, with an allowlist (PDF/PNG/JPEG), `nosniff`. The frontend fetches it with the normal auth header and renders it (pdf.js for PDFs, `<img>` for images), because an iframe can't send the `Authorization` header and Chrome won't show PDFs in a sandboxed iframe.

**Retention rules (fixed, the same for every workspace, files and text alike):**

| Document state | Original is deleted |
|---|---|
| `SUCCESS` | **24 hours** after it reaches SUCCESS (time to check it side by side) |
| `NEEDS_REVIEW` | **30 days** after it was flagged, unless the user acts first |
| `FAILED` | **30 days** after it failed, unless the user acts first |
| Deleted by the user | Immediately |

- **Acting on a flagged document:** *Approve* (review) or a successful *Retry* moves it to SUCCESS, which starts a new **24-hour** clock from that moment. *Discard* deletes the original now. A retry that ends flagged or failed again **keeps the original 30-day deadline**, so retrying can't keep an original forever.
- **Only the original expires.** Expiry deletes the file and sets `rawInput` to null. Extracted fields, status, checks and correction history stay. Afterwards the viewer shows "Original deleted on <date>" instead of a broken preview, and retry is no longer possible.
- **The rules are explicit to the user:**
  - shown at upload and on the paste box ("Originals are kept for 24 hours, or 30 days if they need your attention"),
  - on every flagged document as a countdown ("Original deleted in 5 days. Review, retry or discard"),
  - a **reminder** 7 days before deletion: an in-app banner listing the affected documents, plus one email digest per workspace (not one email per document),
  - in the privacy statement and docs.
- **Enforcement:** `DocumentLog.originalExpiresAt DateTime?` (set on every state change above) with an index, and an **hourly** scheduled purge job (hourly because of the 24-hour rule; not startup-only like the activity purge). A bucket lifecycle rule deleting anything older than 31 days is the safety net if the job stops. All times UTC.
- **API change (announce in docs and changelog):** `rawInput` in `GET /logs` responses becomes null once the original expires. The field and its type stay; only the value disappears. This is the one deliberate exception to the ground rule above.
- **Existing documents:** text stored before this release gets a single deadline, **30 days after release**, announced in-app and by email beforehand. After that the privacy statement is true for all data, not just new data.
- **Cost:** at roughly 1 MB per file, storage is about 30 days of flagged files plus one day of successful ones per workspace: negligible next to Gemini, and no effect on pricing.
- Unblocks part of #19: retrying file extractions (within the 30 days) and persisting unsent batch files.

**Correction stats** (built 2026-10-28). Report "X% of fields accepted unchanged in the last 30 days" from `/correct` data: `GET /logs/review-stats` (from review activity entries + `ExtractionCorrection` diffs, no migration) and an Overview panel with a per-template breakdown. This is how users learn to stop double-checking. Small.

### Phase 3: faster setup (built 2026-10-28 → ADR 019)
- **Suggest fields from a sample:** `POST /templates/suggest` takes a file or text and returns a field-spec proposal. It stores nothing and never auto-saves. The output is strictly validated, unknown keys are dropped and field counts capped. It costs one trial credit and is rate-limited per workspace. In the UI, "Start from a sample document" opens a pre-filled builder.

### Phase 4: destinations (order set by the chosen niche)
- **Forwarding email:** `Workspace.inboundEmailToken` gives an address like `ws-<token>@in.<domain>`. New `POST /api/v1/inbound/email` verifies the provider's signature and routes by recipient, with one document per attachment. Rotatable address, optional sender allowlist, SPF/DKIM result, per-workspace limits. The existing secret URL keeps working.
- **Tally XML** (India niche): `Workspace.tallySettings Json?` (company, ledgers, voucher types). Built with ElementTree (no string concatenation), dates as `YYYYMMDD`. Add GSTIN format/checksum validation and a CGST/SGST/IGST arithmetic check.
- **Google Sheets:** new `Integration` and `IntegrationEvent` models. `drive.file` scope only (avoids Google's heavier app verification), refresh token encrypted with Fernet. Writes use `valueInputOption=RAW` and are idempotent per document. Watch the quota of about 60 writes/min, and batch them.

## Heard from reviewers, not in this plan (decide after interviews)
- **India:** WhatsApp / mobile-photo intake, Hindi and regional languages, supplier-to-ledger mapping.
- **Distributors:** catalogue and customer matching (SKU list upload), a QuickBooks-compatible import.
- **Agencies / multi-client:** many client workspaces under one login, cloning templates between workspaces, an OpenAPI document, a Zapier/Make app.
- **Business:**
  - Price **per page**, not per document, since a 40-page bank statement costs far more in Gemini than a 1-page receipt. Check the $49 / 5,000-document unit economics.
  - Billing (#13) blocks the first paying customer.
  - A privacy and data-location statement.
  - Hide Enterprise $199 until someone asks for it.

## Migrations (one per phase, additive)
- **Phase 1:** `DocumentLog` index `[workspaceId, templateId, createdAt]`.
- **Phase 2:**
  - `Workspace.dateOrder`
  - `Template.checkSettings`
  - `DocumentLog.checks`, `DocumentLog.fingerprint` + index
  - `DocumentLog.fileKey`, `DocumentLog.originalExpiresAt` + index (for the purge job), plus a one-time backfill setting `originalExpiresAt` = release + 30 days on existing rows with `rawInput`
- **Phase 4:** `Workspace.inboundEmailToken`, `Workspace.tallySettings`, `Integration`, `IntegrationEvent`.
- Do #25 (CI check that the schema matches the migrations) before Phase 2.

## ADRs to write
016 field-spec format and roles · 017 business checks and status policy · 018 original file storage, privacy, retention · 019 suggest fields from a sample · 020 outbound destinations · 021 inbound email addresses.

## Open decisions
1. Rich object values inside `schema` (recommended: no column drift with the JSON editor) or a separate metadata column?
2. Should check warnings always force NEEDS_REVIEW (recommended), or only per template?
3. Storage provider (S3-compatible: R2, S3, B2…). Retention is decided: originals (files and text) are kept 24 hours for SUCCESS and 30 days for NEEDS_REVIEW/FAILED, with no "keep forever".
4. Default date order (ask during onboarding?).
5. Target niche: decides the Phase 4 order and the gallery contents.
6. Inbound email provider and domain. Google Cloud project owner for Sheets.
7. Should suggest-fields cost a credit? Built as: one trial credit (refunded on failure); no cost with an own key or platform fallback. Revisit with pricing.
