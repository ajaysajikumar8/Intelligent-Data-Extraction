# ADR 018 — Original documents: storage and expiry

- **Status:** Accepted (2026-10-28): Phase 2 of `docs/implementation-plan.md` (the full product rules are there)

## Context

Reviewers need the original next to the extracted values, and most originals are PDFs and images we never stored. Originals
also hold bank details, addresses and amounts. We are not an archive, so keeping them must be short, predictable and explained
to users.

## Decision

1. **One storage interface, chosen by configuration** (`services/storage.py`).
   - `STORAGE_BACKEND=local` writes to a gitignored folder. It is for development only: production refuses it, because hosted
     disks are ephemeral.
   - `STORAGE_BACKEND=s3` works with any S3-compatible service through `S3_ENDPOINT_URL`: Cloudflare R2 (the default choice:
     free tier and no egress fees), Backblaze B2, MinIO or AWS S3. It uses `boto3`, with blocking calls run in a thread.
   - Keys follow `ws/{workspaceId}/{documentId}` and are validated against path traversal. `DocumentLog.fileKey` stores the key,
     never a URL.
   - A storage failure never fails an ingest. The document is processed, but without a stored original.
2. **Serving.** `GET /logs/{id}/file` is workspace-scoped (404 for anyone else) and returns 410 once the original is deleted.
   - Only an allowlist of types is served inline. Everything else is sent as an attachment.
   - Every response carries `nosniff`, `Cache-Control: private, no-store` and a `sandbox` CSP.
   - The dashboard fetches the file with its auth header and renders the bytes itself.
3. **Expiry: the same fixed rules for files and text** (`services/retention.py`). `expiry_for` is applied at every terminal
   state and on approval.
   - SUCCESS: 24 hours, a fresh clock each time. This includes approval and a successful retry.
   - NEEDS_REVIEW, FAILED and UNMATCHED: 30 days. A retry keeps the original deadline.
   - Discard (`DELETE /logs/{id}/original`) deletes it immediately.
   - Expiry deletes the file and sets `rawInput` to null. Extracted data, status, checks and corrections stay.
     `originalDeletedAt` lets the UI say when the original was deleted.
4. **Enforcement.** An in-process loop started in the app lifespan runs every hour. It purges expired originals and gives any
   finished document without a deadline the default one.
   - Once a day, from 09:00 UTC, it emails each workspace's owners a single digest of flagged documents whose originals expire
     in 6–7 days. The activity log de-duplicates digests across restarts.
   - `GET /logs/expiring` feeds the in-app banner.
   - A 31-day bucket lifecycle rule is the safety net if the loop stops (see `docs/deployment.md`).
5. **Existing data.** The Phase 2 migration gives stored text one deadline: 30 days after release.
6. **Retry of file documents.** A retry reads the stored file, which removes part of #19. Once the original is deleted, retry is
   refused with a clear message.

## Consequences

- `rawInput` in API responses becomes null once a document's original expires. This is the one announced exception to the
  "nothing changes" rule.
- The loop is per process. With more than one instance, purges are harmless repeats, but digests could be sent twice within the
  20-hour de-duplication window. Move the loop to a single scheduled worker together with #19.
- Encryption at rest comes from the provider (R2 and S3 encrypt by default). `S3_SERVER_SIDE_ENCRYPTION` can request it explicitly.
