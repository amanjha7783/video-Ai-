# Deploy VideoMind

Start with the local Compose stack. For a small public installation, use a static frontend, a persistent Linux host for **two processes** (FastAPI and a worker), and PostgreSQL with pgvector. The API and worker need the **same writable filesystem**. A private Supabase bucket is an optional mirror, not a replacement for that filesystem. Do not split the processes between hosts with independent disks or put the worker in a serverless request handler.

These are deployment instructions, not a record of a cloud deployment. Review [costs](cost-estimate.md), [security](security.md) and the [migration procedure](migration.md) before enabling paid services or moving user data.

## 1. Rehearse locally with a fresh database

Use Docker Desktop in Linux-container mode, Docker Compose v2, PowerShell and Python 3.13. Run from the repository root. The root [.env.example](../.env.example) configures Compose; [backend/.env.example](../backend/.env.example) is for native development. Shell variables override Compose's file, so use a clean terminal without an inherited database URL or provider keys.

For a **new** root `.env`, generate three independent secrets without printing them. Exclusive creation refuses to overwrite an existing file. If one already exists, preserve it and reconcile missing settings privately instead.

```powershell
@'
from pathlib import Path
from secrets import token_hex

template = Path(".env.example").read_text(encoding="utf-8")
for name in ("SECRET_KEY", "POSTGRES_PASSWORD", "APP_DB_PASSWORD"):
    marker = name + "=\n"
    if template.count(marker) != 1:
        raise SystemExit("Check the environment template: " + name)
    template = template.replace(marker, name + "=" + token_hex(32) + "\n")
with Path(".env").open("x", encoding="utf-8") as env:
    env.write(template)
'@ | py -3.13 -
if ($LASTEXITCODE -ne 0) { throw 'No environment created. Check the existing configuration.' }
```

Keep `DATABASE_URL` empty for the local PostgreSQL service. Check that the project name and loopback ports are unused on first launch. Keep the **same project name** on subsequent launches to reattach its volumes.

```powershell
docker compose -p videomind-v2 config --quiet
docker compose -p videomind-v2 build backend frontend
docker compose -p videomind-v2 up -d --no-build --wait
docker compose -p videomind-v2 ps
Invoke-RestMethod http://localhost:8000/api/health
Invoke-RestMethod http://localhost:8000/api/ready
Invoke-RestMethod http://localhost:8000/api/system/capabilities
docker compose -p videomind-v2 logs --tail 50 worker
```

Open [the library](http://localhost:5173) and [API documentation](http://localhost:8000/docs). The frontend is an nginx-served production build. The backend image also runs the worker, so build it before starting either. First inference may download model weights. Use `docker compose -p videomind-v2 stop` to pause without discarding data. Avoid unredacted `docker compose config` output: it includes secrets.

If ports are occupied, set `WEB_PORT` and `API_PORT`, then match `CORS_ORIGINS` to the browser origin and `VITE_API_URL` to the API origin. Rebuild the frontend: both its API address and nginx content security policy are set at build time.

**Existing installations:** [init-postgres.sql](../deploy/init-postgres.sql) runs only on an empty PostgreSQL volume. Changing password variables does not rotate passwords, create the new non-superuser role or move existing public tables. Earlier Compose versions also used a host `./storage` bind mount and a root-owned cache. A new project starts empty; it does not migrate either. Quiesce writes, back up the old DB and files together, and rehearse on copies. For existing PostgreSQL, restore the dump to an isolated instance, move the application tables and associated sequences into a private schema owned by the app role, and make pgvector visible on its search path. Verify row counts, sequence ownership and file hashes before cutover. Restore uploads and slides into the new media volume with access for UID/GID 10001; use a fresh model cache. Never reset an old volume to force initialization.

## 2. Prepare the production backend

1. In a staging database, enable the `vector` extension with an administrator. Give the app role a private schema it owns, first in its search path, followed by the extension schema. No client grants to `anon` or `authenticated`. Use a [direct connection or session pooler](https://supabase.com/docs/guides/database/connecting-to-postgres) with TLS server verification. Test the actual runtime role; do not give the containers the database administrator password.
2. For existing SQLite data, complete [the snapshot import](migration.md) **before** starting the application or running schema initialization. Both create tables; the importer requires an empty target.
3. Provision durable, encrypted storage for `/app/storage` and a reusable cache at `/home/videomind/.cache`. Allow UID 10001 to write both. Budget for simultaneous upload spools, decoded PCM, original media, old and new galleries, PDFs and ZIPs. The source-file quota does not bound all of these. Set disk and provider budget alerts.
4. Inject runtime secrets from the host's secret store. The Bash example below uses an operator-only `/etc/videomind/runtime.env` outside the repository (mode 0600, one literal `NAME=value` per line, no shell quotes) and a readable CA certificate. Replace example domains and placeholders, URL-encode credentials, and use the username and host from the provider's connection panel.

```dotenv
ENVIRONMENT=production
WORKER_MODE=external
SECRET_KEY=<unique-32-random-bytes-as-hex>
DATABASE_URL=postgresql+psycopg://<role>:<encoded-password>@<host>:5432/<database>?sslmode=verify-full&sslrootcert=/run/db-ca.crt
CORS_ORIGINS=https://learn.example.org
DB_POOL_SIZE=3
DB_MAX_OVERFLOW=2
DB_POOL_TIMEOUT_SECONDS=10
SLIDE_MAX_CONCURRENT_JOBS=1
JOB_LEASE_SECONDS=120
JOB_TIMEOUT_SECONDS=21600
JOB_MAX_ATTEMPTS=3
MAX_ACTIVE_JOBS_PER_USER=4
MAX_STORAGE_MB_PER_USER=2048
MAX_UPLOAD_MB=500
SLIDE_MAX_VIDEO_SIZE_MB=500
SLIDE_MAX_DURATION_MINUTES=240
RATE_LIMIT_PER_MINUTE=90
RETENTION_DAYS=0
ISOLATED_EXTRACTOR_EGRESS=false
STORAGE_BACKEND=local
WHISPER_MODEL=base
WHISPER_DEVICE=cpu
WHISPER_COMPUTE_TYPE=int8
WHISPER_THREADS=4
WHISPER_CHUNK_SECONDS=300
EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
EMBEDDING_DIMENSIONS=384
OCR_BACKEND=tesseract
OCR_LANGUAGES=eng
LLM_LOCAL_MODEL=
LLM_BASE_URL=
LLM_API_KEY=
```

The Docker image sets `UPLOADS_DIR=/app/storage/uploads`, `SLIDES_DIR=/app/storage/slides` and `TEMP_DIR=/app/storage/temp`. Two processes with these pool limits can open ten database connections; reserve headroom for maintenance. Start with one worker slot. Increase only after measuring CPU, RAM, pool usage and disk peaks. Set `LLM_BASE_URL`, `LLM_MODEL` and, if needed, `LLM_API_KEY` only for an approved endpoint; it receives lecture text. The included CPU image does not bundle a GPU runtime or optional GGUF model.

**Optional cloud mirror:** create a private bucket without public read or write policies. Set `STORAGE_BACKEND=supabase`, `SUPABASE_URL=https://<project-ref>.supabase.co`, `SUPABASE_BUCKET=videomind-private`, `SUPABASE_SERVICE_ROLE_KEY` and `SUPABASE_MAX_OBJECT_MB` on the server only. Keep the configured cap at or below both bucket and [project limits](https://supabase.com/docs/guides/storage/uploads/file-limits). Oversized local uploads can remain local-only; signed reservations above the cap are rejected. If every source must fit, lower both media limits too. Test a signed upload, owner-only download and deletion with a disposable bucket. Do not assume that enabling the mirror backfills previous files.

## 3. Start the containers and frontend

Example for first installation on **one Linux Docker host**, in Bash from the repository root. Use a clean, reviewed checkout or replace the build with a pull of the approved immutable image digest. Verify the database, storage mounts and secrets before running migrations.

```bash
set -euo pipefail
image="videomind-api:$(git rev-parse --short=12 HEAD)"
docker build --pull -t "$image" ./backend
common=(--env-file /etc/videomind/runtime.env --init --read-only
  --tmpfs /tmp:rw,size=128m,mode=1777,nosuid,nodev
  --cap-drop ALL --security-opt no-new-privileges:true --pids-limit 256
  --mount type=bind,src=/etc/videomind/db-ca.crt,dst=/run/db-ca.crt,readonly
  --mount type=volume,src=vm-media,dst=/app/storage
  --mount type=volume,src=vm-cache,dst=/home/videomind/.cache)
docker run --rm "${common[@]}" "$image" python -m app.migrations
docker run -d --name vm-worker --restart unless-stopped "${common[@]}" "$image" python -m app.worker
docker run -d --name vm-api --restart unless-stopped "${common[@]}" -p 127.0.0.1:8000:8000 "$image"
curl --retry 12 --retry-delay 3 --retry-connrefused -fsS http://127.0.0.1:8000/api/ready
docker logs --tail 30 vm-worker
```

- Terminate TLS on a trusted reverse proxy at `https://api.example.org` forwarding to loopback port 8000. Redirect HTTP, preserve Range and CORS preflight requests, cap multipart requests at the upload limit plus 1 MiB, and apply timeouts and shared rate limits. Do not log query strings, bodies or authorization headers. Restrict worker egress to required destinations and block private/metadata networks except explicit backend dependencies. Do not enable platform extractors without isolation.
- On Vercel, set the [project root](https://vercel.com/docs/monorepos) to `frontend`. Set **only** `VITE_API_URL=https://api.example.org` for the relevant environment, without `/api` or a trailing slash. [vercel.json](../frontend/vercel.json) runs `npm ci` and the Vite build, and serves `dist`. [Redeploy after changing build variables](https://vercel.com/docs/environment-variables). List every allowed frontend HTTPS origin explicitly in the backend's comma-separated `CORS_ORIGINS`; use separate staging data and secrets for previews.
- [CI](../.github/workflows/ci.yml) checks backend tests including PostgreSQL, dependencies, frontend tests/build, Compose and Git history. The optional manual default-branch `publish_backend` dispatch pushes a commit-tagged image to GHCR after checks. It does not migrate a live database, deploy to a host or configure Vercel.

## 4. Verify, monitor and roll back

- **Smoke test:** register a staging user, upload a short permitted lecture and check that speech and board jobs progress. Play a byte range, run search, download Quick Notes and verify a second user cannot retrieve that video or task. Repeat the upload to check owner-scoped deduplication. Confirm deletion and mirror cleanup in staging.
- **Readiness:** `/api/health` reports process and model configuration; `/api/ready` queries the job table. Neither proves a live worker, loaded models or successful inference. Check `worker_ready`, completed jobs and `/api/system/capabilities`. Match `X-Request-ID` to API logs. Alert on 5xx, repeated retries, expired leases, stuck pending jobs, storage retries, disk pressure and provider spend. Inspect counts without printing lecture data:

  ```sql
  SELECT status, count(*), min(available_at) FROM processing_jobs GROUP BY status;
  SELECT status, count(*), min(created) FROM learning_tasks GROUP BY status;
  SELECT state, count(*), max(attempts) FROM stored_objects GROUP BY state;
  ```

- **Recovery:** if the API is healthy but jobs stall, check the worker's database, mounts, cache permissions and outbound access. Media claims expire and retry within the attempt budget; interrupted study requests can require explicit resubmission to avoid duplicate provider charges.
- **Retention:** disabled by default. With a positive `RETENTION_DAYS`, preview counts via `docker exec vm-worker python -m app.account`. Eligibility is based on creation date, not last access. Only after operator approval and an appropriate backup, append `--apply` to delete up to 100 eligible lectures. This is not a deployment step.
- **Rollback:** before upgrading, drain writes and take a consistent DB backup, media snapshot and private-object inventory. Record the previous API/worker digest, configuration and frontend deployment. Test restore on isolated infrastructure. If a rollout fails, stop admission, drain or stop both processes, and switch **both** back to the previous image only if its schema ledger is compatible. Otherwise restore the matched database and files into a separate target, reconcile any newer writes, verify ownership and smoke-test before routing traffic. Restore the matching frontend release. Keep the failed volumes intact; never use `down -v` as a rollback.
