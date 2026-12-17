# Project Memory — Intelligent Data Extraction

> Working log: current state, decisions, to-do. Read first, update after every task. Detail lives in `docs/adr/` and `git log -p -- MEMORY.md`.
> Public repo: never put keys, passwords, usernames, IPs or internal URLs here.

## Done (one line each → where the detail is)
- Phases 0–6 (scaffold, schema, auth, 3-stage Gemini pipeline, React dashboard, webhooks, inbound adapters) → ADR 001–004.
- BYOAK + platform fallback → 005. Async queue + backup model → 006. SSRF protection → 007. Free-trial credits → 008. Email verification + signup limits → 009.
- Batch upload (2–20 files, one `/ingest` each, 3 in flight; server cap 25 per workspace; limited to trial credits; survives in-app navigation, "Leave site?" prompt while files are unsent) → 010.
- "Try again" for failed text extractions (retry in place) → 011. Review screen for NEEDS_REVIEW (`ReviewForm`, `/correct` atomic) → 012.
- `DocumentLog.apiKeySource` + `modelUsed` → 013. Prisma migrations (baseline `0_init`) → 014. Activity log, owner-only `GET /activity` + page → 015.
- Production startup checks: `APP_ENV=production` refuses unsafe settings; launch checklist, DB steps, egress, alerts in `docs/deployment.md`.
- Mobile nav drawer, app name via `lib/brand.ts` (placeholder, real brand name undecided), inactive templates stay listed.
- Fixed: API-key-only ingestion returned 401 (`get_optional_user`).
- Dropped on purpose: Logs "finished" badge (#18, not planned); #17 re-ask AI (rare). #23 closed 2026-12-17: xlsx shipped, Tally parked until a niche is chosen.
- CI (#25, 2026-12-17, branch `chore/ci-schema-check`, uncommitted until pushed): `.github/workflows/ci.yml` runs migrate deploy → schema diff → seed → `pytest tests` on Postgres 16, plus frontend `tsc --noEmit`. Verified locally on a clean copy (298 tests pass, unmigrated change gives exit 2); not yet run on GitHub. Close #25 once it is green there.

## Open issues
#13 upgrade flow (blocked on billing) · #17 re-ask AI · #19 durable worker · #20 egress rules (needs a host) · #25 CI schema check (see above).

## Extraction-quality test (2026-10-25, live Gemini, 14 synthetic docs)
14/14 correct, median 11 s/doc; findings fixed in Phases 0 and 2. Open: paid Gemini tier + `GEMINI_FALLBACK_MODEL`; confidence was always "High", so test messy documents (no eval set in repo yet).

## Before launch / known gaps
- Needs a host + accounts: Resend domain and keys, production variables incl. `APP_ENV=production` and `TRUSTED_PROXY_HOPS=1`, `prisma migrate deploy && python -m app.db.seed` (prod needs the ActivityLog and key-source migrations), egress rules (#20), alerts.
- Local only: `backend/.env` has relaxed signup limits (50/hour): remove before deploying. Dev DB holds many throwaway QA users and fake logs, plus a test workspace on the Pro plan (rollback: planId → free). Dev ports: backend 8005, frontend 5178.
- Accepted gaps: Gmail `+alias` trial farming; rate limits and queue are per process (run one instance); unsent batch files and file retries need persisted uploads (#19); extraction concurrency (4) is global, so one workspace's batch can delay others (#19); no member/plan endpoints (nothing to audit yet); activity purge runs only at startup.
- Not decided (not code): pricing/billing, target customer, 3–5 user interviews, product name (`lib/brand.ts` is a placeholder).
- Positioning review (2026-10-26): generic "document → JSON" is commoditised; paying customers buy "document → finished record in my system, checked". Templates are authored and results are shown as raw JSON, which only suits developers. Candidate niches (bookkeepers/CA firms, distributor order entry, freight) all have competitors; pick one by interview access, then validate before building.
- Usability plan (2026-10-27): `docs/implementation-plan.md` (phases 0–4, current JSON/API stays, retention rules decided there).
- Phases 1 + 2 + Phase 0 code done (built 2026-10-28, merged to main 2026-12-17 via PR #26) → ADR 016 (field spec/builder, results + xlsx), 017 (checks + format preferences), 018 (originals storage + expiry). Migration `20261027182446_phase2_checks_formats_originals` applied to the local DB only. 277 backend tests pass; UI checked in headless Chromium (desktop + 375px). `npm run lint` can't run (eslint missing). Still open: pdf.js for mobile PDFs, eval set.
- Phase 3 + correction stats done and e2e-tested (2026-10-28) → ADR 019. `POST /templates/suggest` (stores nothing, 1 trial credit refunded on failure, 10/h) + Templates "From a sample"; `GET /logs/review-stats` + Overview "How often is it right?" panel (reads review activity entries: keep the activity log ≥ 30 days).
- Configured `GEMINI_MODEL` hung on 2026-10-28 (`gemini-flash-latest` 503); tests used `gemini-flash-lite-latest` via a process-level override. Change the model or set `GEMINI_FALLBACK_MODEL` in backend/.env (user's call).
