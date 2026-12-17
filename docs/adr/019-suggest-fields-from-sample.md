# ADR 019 — Suggest template fields from a sample document

- **Status:** Accepted (2026-10-28): Phase 3 of `docs/implementation-plan.md`

## Context

Building a template is the first thing a new user does and the hardest. The field builder (ADR 016) removed the JSON, but users
still have to know which fields to add, their types and roles. Most users already have a typical document of the kind they want
to process.

## Decision

1. **`POST /templates/suggest`** takes a file, pasted text or both (same types and 20 MB limit as `/ingest`, text at most 50,000
   characters). It returns `{name, description, schema, trialCreditUsed}`. The `schema` is in field-builder format.
2. **Nothing is stored.** No document log, no template, no copy of the sample. The dashboard opens the proposal in the field
   builder with a "Suggested from your sample… Nothing is saved yet" note. The user saves it with the normal `POST /templates`,
   so all existing validation applies.
3. **The AI's answer is never trusted** (`services/field_suggester.py`). Each field is rebuilt from the allowed keys only:
   - names become safe snake_case (`Invoice No.` → `invoice_no`), with duplicates suffixed;
   - unknown types become `text`, lists without columns and nested lists are dropped;
   - roles are kept only when valid, unused, and on top-level fields;
   - descriptions are trimmed to the spec limit;
   - at most 30 fields and 15 columns per list.
   The result must pass `field_spec.validate_schema` or the request fails. The model is asked for a *list* of fields, because JSON
   object order is not reliable and field order matters in the builder and exports.
4. **Cost and abuse.** Same key policy as extraction (`ai_access.acquire`):
   - a workspace key is used first, falling back to the platform key on quota if the workspace allows it;
   - otherwise one free-trial credit is spent, and refunded when no usable suggestion comes back (provider error, timeout,
     unreadable answer);
   - no key and no credit returns 402 before any AI call;
   - `TEMPLATE_SUGGEST_LIMIT_PER_HOUR` per workspace (default 10, in-process, like the signup limits).
5. **One call, 60 s timeout**, no retries: the user is waiting on a modal and can simply try again. Errors map to user-safe
   messages from `failures.classify`: 429 when rate limited, 503 when busy, 504 on timeout, and 502 otherwise.

## Consequences

- Setup goes from "design a schema" to "check a list". A proposal still needs a human look: the model can choose a wrong type or
  role. The builder shows everything editable, and checks (ADR 017) catch wrong amounts later.
- Spending a trial credit on a suggestion means a trial user has one extraction fewer. This was chosen over free suggestions
  because each one is a real Gemini call on the platform key. Revisit together with pricing (open decision 7 in the plan).
- The per-hour limit is per process, the same accepted gap as the other limits until #19.
- Tested on 2026-10-28 with live Gemini on an invoice PDF, a receipt image and an order email: 5–9 sensible fields with correct
  roles and list columns in about 3 s. The configured primary model was hanging and another was returning 503 at the time; the
  test used `gemini-flash-lite-latest` through a process-level override. This again shows why `GEMINI_FALLBACK_MODEL` should
  be set.
