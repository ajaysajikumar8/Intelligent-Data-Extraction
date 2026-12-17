# Deployment Guide

## Launch checklist

Do these before the first real user. Items marked *(you)* happen in your own accounts; the app enforces the rest at
startup when `APP_ENV=production`.

- [ ] Set `APP_ENV=production`. The app then **refuses to start** on placeholder secrets, no `ENCRYPTION_KEY`, no Resend setup,
      localhost URLs or `WEBHOOK_ALLOW_PRIVATE_HOSTS=true` ([startup checks](#production-startup-checks)).
- [ ] Set every [required production variable](#production-environment-variables) in the platform dashboard *(you)*.
- [ ] Verify a sending domain in Resend (SPF/DKIM), then set `RESEND_API_KEY` and `EMAIL_FROM` *(you)*. Without them nobody can
      verify an email, so nobody gets trial credits.
- [ ] Set `TRUSTED_PROXY_HOPS=1` on Render/Railway (the number of reverse proxies in front of the app).
- [ ] Create a private R2/S3 bucket with a 31-day lifecycle rule and set the `S3_*` variables ([file storage](#file-storage-r2s3)) *(you)*.
- [ ] Run `prisma migrate deploy && python -m app.db.seed` against the production database, with a snapshot taken first ([database migrations](#database-migrations)) *(you)*.
- [ ] Restrict outbound traffic from the API service ([egress restrictions](#egress-restrictions-ssrf-defence-in-depth), issue #20) *(you)*.
- [ ] Set up [monitoring and alerts](#monitoring-and-alerts) *(you)*.
- [ ] Remove any QA overrides from the environment (`SIGNUP_LIMIT_PER_*` above their defaults, `TRIAL_EXTRACTIONS` raised for testing).
- [ ] Run one real end-to-end pass on the deployed app: sign up, receive and click the verification email, run a sample extraction,
      add a webhook and send a ping.

Known limits you are accepting at launch: signup rate limits and the extraction queue are **per process**, so run a single backend
instance (see [ADR-006](adr/006-async-extraction-queue.md), [ADR-009](adr/009-email-verification-and-signup-limits.md));
Gmail `+alias` addresses can farm free trials; a hard crash or deploy loses unsent batch files and in-flight jobs
(in-flight ones are marked `INTERRUPTED` on restart).

## Platform Options

| Platform | Frontend | Backend | Notes |
|---|---|---|---|
| Vercel | ✅ | ❌ | Pair with Render or Railway for backend |
| Render | ✅ | ✅ | Static site + Python web service |
| Railway | ✅ | ✅ | Single project, separate services |
| PythonAnywhere | ❌ | ✅ | Backend only |

## Environment Variables

Set environment variables in your platform's web dashboard (Render, Railway, Vercel, PythonAnywhere):
- For Backend: Use variables defined in `backend/.env.example` (`DATABASE_URL`, `GEMINI_API_KEY`, `SECRET_KEY`, etc.).
- For Frontend: Use variables defined in `frontend/.env.example` (`VITE_API_BASE_URL`).

Optional backend settings worth knowing about (see `backend/app/core/config.py`):
- `GEMINI_FALLBACK_MODEL` — a backup Gemini model used when the primary is overloaded (e.g. one version behind `GEMINI_MODEL`). Unset = disabled. See [ADR-006](adr/006-async-extraction-queue.md).
- `TRIAL_EXTRACTIONS` — free extractions each *new* workspace gets on the platform Gemini key (default `5`; `0` turns the trial off). Costs real money, so keep it small. See [ADR-008](adr/008-free-trial-credits.md).
- `RESEND_API_KEY` / `EMAIL_FROM` — outbound email for verification links ([Resend](https://resend.com)). `EMAIL_FROM` must be on a domain you verified in Resend (SPF/DKIM). With no key set, links are only logged — **set both before launch**, or nobody can verify and nobody gets trial credits. See [ADR-009](adr/009-email-verification-and-signup-limits.md).
- `TRIAL_DAILY_GRANT_CAP`, `SIGNUP_LIMIT_PER_IP_PER_HOUR`, `SIGNUP_LIMIT_PER_DOMAIN_PER_HOUR`, `VERIFICATION_RESEND_LIMIT_PER_HOUR` — signup abuse limits (ADR-009). `TRUSTED_PROXY_HOPS` must equal the number of reverse proxies in front of the app (`1` on Render/Railway); at `0` every user shares the proxy's IP and the per-IP limit would throttle everyone.
- `WEBHOOK_ALLOW_PRIVATE_HOSTS` — defaults to `false`; webhook URLs must be public. Set `true` **only** in local development. See [ADR-007](adr/007-ssrf-protection-for-webhooks.md). In production also restrict outbound network access at the platform level.

The `VITE_` prefix is enforced by Vite at build time — only variables prefixed `VITE_` are inlined into the browser bundle. No `.env` files are required on production servers.

## Production environment variables

Names only: never put values in this repo. Set them in the platform dashboard.

| Variable | Required | Notes |
|---|---|---|
| `APP_ENV` | yes | `production`. Turns on the startup checks below. |
| `DATABASE_URL` | yes | Use the platform's *private/internal* database URL if it offers one. |
| `SECRET_KEY` | yes | 32+ random characters (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). Changing it logs everyone out. |
| `ENCRYPTION_KEY` | yes | Fernet key that encrypts customers' own Gemini keys. **Back it up**: losing it makes every stored key unreadable; changing it has the same effect. |
| `GEMINI_API_KEY` | yes | The platform key used for trials and the paid fallback. This is your cost. |
| `RESEND_API_KEY`, `EMAIL_FROM` | yes | `EMAIL_FROM` must be on a domain verified in Resend. |
| `FRONTEND_URL`, `API_BASE_URL` | yes | Public `https://` URLs. `FRONTEND_URL` is also the only allowed CORS origin. |
| `TRUSTED_PROXY_HOPS` | yes behind a proxy | `1` on Render/Railway. Never higher than the real number of proxies. |
| `WEBHOOK_ALLOW_PRIVATE_HOSTS` | no | Leave unset (`false`). |
| `TRIAL_EXTRACTIONS`, `TRIAL_DAILY_GRANT_CAP` | no | Your free-trial spend: at most `TRIAL_DAILY_GRANT_CAP` workspaces per day get `TRIAL_EXTRACTIONS` credits each; one credit is one document (about two Gemini calls). |
| `GEMINI_FALLBACK_MODEL` | no | See above. |
| `ACTIVITY_RETENTION_DAYS` | no | Days to keep [activity log](adr/015-activity-log.md) entries (default `365`, `0` = forever). Deleted at startup. |
| `STORAGE_BACKEND` | yes | `s3`. `local` is refused in production (ephemeral disks). See [file storage](#file-storage-r2s3). |
| `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | yes | A private bucket and a key scoped to that bucket only. |
| `S3_ENDPOINT_URL`, `S3_REGION` | R2/B2/MinIO | R2: `https://<account-id>.r2.cloudflarestorage.com` and region `auto`. Unset endpoint = AWS S3. |
| `S3_SERVER_SIDE_ENCRYPTION` | no | AWS S3 only, e.g. `AES256`. R2 and B2 always encrypt at rest. |
| `VITE_API_BASE_URL` | frontend | Set at build time on the frontend service. |

### Production startup checks

With `APP_ENV=production`, `Settings` (`backend/app/core/config.py`, `production_problems`) refuses to start and lists **every** problem when:
`ENCRYPTION_KEY` is missing or not a valid Fernet key; `SECRET_KEY` is a placeholder or under 32 characters; `GEMINI_API_KEY` is the example
placeholder; `WEBHOOK_ALLOW_PRIVATE_HOSTS` is true; `FRONTEND_URL`/`API_BASE_URL` point at localhost or are not `https`; `RESEND_API_KEY`
is unset or `EMAIL_FROM` uses Resend's shared test sender; `STORAGE_BACKEND` is `local`, or `s3` without bucket/keys
(or with a non-https `S3_ENDPOINT_URL`). It only **warns** (in the log) when `TRUSTED_PROXY_HOPS` is `0` or the signup
limits are above their defaults. Messages never contain the values.

If `APP_ENV` is *not* `production` but a hosted-platform variable (`RENDER`, `RAILWAY_ENVIRONMENT`, `FLY_APP_NAME`, `VERCEL`) is present,
the app logs a warning that the checks were skipped. `GET /health` reports the active `environment`.

## File storage (R2/S3)

Uploaded originals (PDFs, images) are stored privately under `ws/{workspaceId}/{documentId}` and streamed only through
`GET /api/v1/logs/{id}/file` after a workspace check; the bucket is never public and no URL is ever handed out
(`backend/app/services/storage.py`, ADR 018). Any S3-compatible service works; **Cloudflare R2 is recommended** because it has
no egress fees (every side-by-side view downloads the file) and encrypts at rest.

1. Create a **private** bucket (no public access, no custom domain) *(you)*.
2. Create an API token/key limited to *Object Read & Write* on that bucket only *(you)*.
3. Set `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, and for R2 `S3_ENDPOINT_URL` +
   `S3_REGION=auto`.
4. **Add a lifecycle rule deleting objects older than 31 days** *(you)*. The app deletes every original itself (24 hours after
   SUCCESS, 30 days for NEEDS_REVIEW/FAILED, hourly purge job), so this rule should never fire: it is the safety net if the purge
   job stops or a delete fails.

The purge job and the daily reminder email (7 days before a flagged document's original is deleted) run inside the API process,
hourly. Like the extraction queue that means **one instance**; a second instance would only duplicate work, not lose data.
If storing a file fails, the upload still succeeds (extraction runs from memory); only the side-by-side view and retry are lost
for that document, and a warning is logged.

## Database: migrations

The schema lives in `backend/prisma/schema.prisma`. Every change to it is recorded as a **migration**: a numbered SQL file in
`backend/prisma/migrations/` that is committed to git (see [ADR-014](adr/014-prisma-migrations.md)). `0_init` is the baseline of the
whole schema at the time migrations were introduced. Prisma records which migrations a database has applied in its `_prisma_migrations` table.

**Changing the schema (development):**

1. Edit `schema.prisma`.
2. From `backend/`: `prisma migrate dev --name short_description`. This writes the SQL file, applies it to your dev database and regenerates
   the client. (It needs a *shadow database*, so the local Postgres user needs permission to create databases.)
3. **Read the generated SQL** before committing. A column rename shows up as drop + add, which loses data; edit the SQL by hand if so.
4. Commit the schema change and the new migration folder together.

**Applying to a deployed database:** `prisma migrate deploy`. It applies only the pending migrations, never prompts, never resets and never
drops anything that is not in a migration. Run it as the platform's pre-deploy / release command, **before** the new code starts
(Render: *Pre-Deploy Command*), together with the idempotent seed:

```
prisma migrate deploy && python -m app.db.seed
```

On a brand-new database that creates everything from `0_init` onward; the app refuses to boot until the seed has inserted the `free` plan.
The build must also generate the Python client: `pip install -r requirements.txt && prisma generate`.

**Rules:**

- Never run `prisma db push` or `prisma migrate reset` against production (no history, can drop data).
- Take a database snapshot/backup before every deploy that contains a migration.
- Prisma has no "down" migrations. To undo a change, write a new forward migration. For risky changes use *expand, then contract*: deploy
  the additive change and code that works with both shapes first, and remove the old column in a later migration.
- If `prisma migrate deploy` fails halfway, do not edit the database by hand to "fix" it: read `prisma migrate status`, then either
  `prisma migrate resolve --rolled-back <name>` after repairing, or restore the snapshot.
- Adopting migrations on an existing database that was created with `db push` is done once with `prisma migrate resolve --applied 0_init`
  (already done on the dev database), after confirming `prisma migrate diff --from-schema-datasource prisma/schema.prisma
  --to-schema-datamodel prisma/schema.prisma --exit-code` reports no difference.

## Egress restrictions: SSRF defence in depth

(Issue #20.) The app already refuses webhook URLs that resolve to private/internal addresses ([ADR-007](adr/007-ssrf-protection-for-webhooks.md)):
public addresses only, the validated IP is pinned, redirects are never followed. That is one layer, in code. The second layer is the
network: the API service should be **unable** to reach internal ranges even if a future bug skips the check.

Block outbound connections from the API service to:

| Range | What it is |
|---|---|
| `169.254.0.0/16` (esp. `169.254.169.254`) | Cloud metadata service (instance credentials) |
| `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` | Private networks (databases, admin tools, other services) |
| `100.64.0.0/10` | Carrier-grade NAT / some platforms' internal networks |
| `127.0.0.0/8`, `::1` | The host itself |
| `fc00::/7`, `fe80::/10` | IPv6 private and link-local |

The service must still reach the database, Gemini (`generativelanguage.googleapis.com`), Resend (`api.resend.com`) and customers'
public webhook URLs. Choose by hosting model:

- **VM/VPC hosting (AWS, GCP, Azure, Fly private networking):** add egress deny rules for the ranges above (security group + NACL on AWS,
  egress firewall rules on GCP). Allow the database by its specific address, *before* the deny rules.
- **PaaS (Render, Railway):** as far as we know these offer no per-service outbound firewall: check their current docs. Options: route the
  service's outbound HTTP through an egress proxy that denies the ranges above (set `HTTPS_PROXY`; Stripe's open-source
  [Smokescreen](https://github.com/stripe/smokescreen) is built for exactly this), or move the API to a platform with egress control. Until
  then, rely on the application layer, and keep the database reachable only with its own credentials (never trust "private network = safe").
- Whichever you choose, give the database its own strong credentials and, where possible, an IP allow-list.

Verify (on staging, not production): deploy with the network rule in place, temporarily set `WEBHOOK_ALLOW_PRIVATE_HOSTS=true`, create a
webhook to an internal address (e.g. the metadata IP or the private database host) and press **Ping**. The app layer is bypassed, so a
*connection failure* proves the network layer works. Then set the variable back to `false`.

## Monitoring and alerts

Point the platform's log drain at any log service (Better Stack, Papertrail, Grafana Loki, Datadog) and create these alerts. They match
the exact log text the backend writes (`backend/app/...`):

| Log text | Meaning | Alert when |
|---|---|---|
| `TRIAL_CAP_REACHED` | The daily free-trial grant cap was hit; new verified users get no credits | any occurrence (your growth or abuse signal) |
| `RATE_LIMITED scope=` | A signup/resend limit blocked someone | spike (e.g. >20 in 10 min) → likely abuse |
| `Unhandled extraction error`, `Extraction exceeded` | Extraction crashed / timed out | >5 in 10 min |
| `Resend rejected email`, `Resend request failed` | Verification emails are failing | any occurrence: signups are broken |
| `Could not refund trial credit` | A failed job kept a user's credit | any occurrence |
| `Invalid ENCRYPTION_KEY` | Customer keys cannot be read or written | any occurrence (page immediately) |
| `Recovered N interrupted extraction(s)` | The process restarted with jobs in flight | any occurrence (a deploy or a crash) |
| `CRITICAL: Database has not been seeded` | Plans missing: the app will not boot | any occurrence |

Also monitor uptime on `GET /health`. It returns HTTP 200 even when the database is disconnected, so match the body: alert unless it
contains `"status":"ok"`.

Useful queries (run on a schedule or by hand against the production database):

```sql
-- Why are extractions failing? (last hour)
SELECT "validationErrors"->>'code' AS code, count(*)
FROM "DocumentLog"
WHERE status = 'FAILED' AND "createdAt" > now() - interval '1 hour'
GROUP BY 1 ORDER BY 2 DESC;

-- Who is paying for extractions? (platform spend = TRIAL_CREDIT + PLATFORM + the platform part of WORKSPACE_THEN_PLATFORM)
SELECT "apiKeySource", count(*)
FROM "DocumentLog"
WHERE "createdAt" > now() - interval '24 hours'
GROUP BY 1 ORDER BY 2 DESC;
```

## Render

1. Create a **Web Service** (Python) → connect repo → set root to `backend/`
2. Build command: `pip install -r requirements.txt && prisma generate`
3. Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT` (a single instance: see the known limits above)
4. Pre-Deploy Command: `prisma migrate deploy && python -m app.db.seed` ([database migrations](#database-migrations))
5. Set the [production variables](#production-environment-variables)
6. Create a **Static Site** → connect repo → set root to `frontend/`
7. Build command: `npm install && npm run build`
8. Publish directory: `dist`

## Railway

1. Create a new project → add two services from the same repo
2. Service 1: Backend — set root to `backend/`, start command as above
3. Service 2: Frontend — set root to `frontend/`, build + start via `npm`

## Vercel / Netlify (frontend static site)

1. Import repo → point root to `frontend/`
2. Build command: `npm run build` → publish dir: `dist`
3. Set all `VITE_*` vars in the platform dashboard
4. Backend must be deployed separately (Render / Railway)

## Future: Public Website

When a public landing page / blog is needed, it will live in a separate `website/` package (Next.js or Astro) and be deployed independently. This does not affect the `frontend/` dashboard deployment.
