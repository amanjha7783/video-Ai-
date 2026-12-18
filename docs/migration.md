# SQLite to private PostgreSQL

This is an **offline, one-way copy**. The [importer](../backend/app/copy_database.py) reads a trusted SQLite snapshot and, only with `--apply`, writes an empty destination in a transaction. It does not switch traffic, upload files, merge databases or synchronize later changes. SQLite remains supported. Rehearse with synthetic data in a disposable project before moving private lectures.

## 1. Decide what moves

- Keep the existing FastAPI login, user IDs, salted PBKDF2 hashes and ownership checks. [Supabase Auth stores bcrypt hashes](https://supabase.com/docs/guides/auth/password-security); copying these rows into `auth.users` would not preserve this login flow. A future Auth migration needs a verified identity mapping, password reset or re-enrollment, token transition and separate rollback. Preserve a strong existing `SECRET_KEY` for session continuity. Rotate weak or compromised keys and require sign-in again.
- The database holds metadata, transcripts, notes, chat, vectors, task state and object references. **The API and worker still need the same persistent files** under `uploads/` and `slides/`. Make separate encrypted backups of the database, volume and any cloud objects. [Supabase database backups do not restore Storage objects](https://supabase.com/docs/guides/platform/backups).
- Keep the original `EMBEDDING_MODEL` and `EMBEDDING_DIMENSIONS` (default 384). Do not change models during the copy, even to another of the same width. Budget space for table data, indexes and transaction overhead; check the [project limits](https://supabase.com/pricing).

## 2. Prepare a clean destination

Use an approved PostgreSQL deployment with [pgvector](https://supabase.com/docs/guides/database/extensions/pgvector) and HNSW support. For Supabase, use the dashboard's **Connect** details, a [direct connection for migration](https://supabase.com/docs/guides/database/connecting-to-postgres), and [TLS with certificate and hostname verification](https://supabase.com/docs/guides/platform/ssl-enforcement). A persistent IPv4-only runtime can use the session pooler; verify the actual role and search path there as well. Do not put connection strings in the browser, command history or repository.

Example **new** Supabase schema, as a database administrator. The example assumes the database is `postgres` and the extension schema is `extensions`. If `vector` is already installed elsewhere, use its actual trusted schema in the grant and search path; do not move an existing extension. Use a distinct role and schema for each rehearsal and cutover.

```sql
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;
SELECT extversion, extnamespace::regnamespace FROM pg_extension WHERE extname = 'vector';
CREATE ROLE videomind_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE SCHEMA videomind;
REVOKE ALL ON SCHEMA videomind FROM PUBLIC, anon, authenticated;
GRANT USAGE, CREATE ON SCHEMA videomind TO videomind_app;
GRANT USAGE ON SCHEMA extensions TO videomind_app;
ALTER ROLE videomind_app IN DATABASE postgres SET search_path = videomind, extensions;
```

Set the login password privately (for example, in an interactive admin `psql` session use `\password videomind_app`). Keep this schema **out of the exposed schemas**. Disable the [Data API](https://supabase.com/docs/guides/database/secure-data) if the project does not otherwise use it. The app uses a server-only role, not end-user database identities. It needs schema creation rights for startup migrations and must own its tables. Do not grant access to browser roles or rely on the JWT as a PostgreSQL policy.

Reconnect as the app role. Verify `SELECT current_user, current_schema(), to_regtype('vector');` returns the intended role, `videomind` and a non-null vector type. Verify `SELECT count(*) FROM pg_tables WHERE schemaname = current_schema();` returns zero. **Do not boot the API, worker or schema initializer on this target before the copy.** They create tables. The [database bootstrap](../backend/app/database.py) refuses visible VideoMind tables in another schema and detected Data API client grants.

## 3. Freeze and verify the files

1. Suspend imports and edits. Drain workers, check active media and study jobs and outstanding storage uploads/deletions, then stop all writers. Do not let two worker fleets process copies of the same queue. Keep a private backup of the exact previous code, settings and storage. Do not run a rehearsal worker against real provider keys or production storage.
2. From [backend](../backend/), with the project Python environment active, create a consistent snapshot using SQLite's backup API. The example uses the default paths. Change them to the actual deployment paths. Choose an access-restricted, encrypted backup location **outside Git** and a new directory for every run.

```powershell
$ErrorActionPreference = 'Stop'
$backup = 'D:\private-backups\videomind-cutover-01'
New-Item -ItemType Directory -Path $backup | Out-Null
$snapshot = Join-Path $backup 'snapshot.db'
$assets = (Resolve-Path '..\storage').Path
$replica = Join-Path $backup 'replica'
python -c "import pathlib,sqlite3,sys; src=sqlite3.connect(pathlib.Path(sys.argv[1]).resolve(strict=True).as_uri()+'?mode=ro',uri=True); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()" '.\videomind.db' $snapshot
if ($LASTEXITCODE -ne 0) { throw 'Snapshot failed' }
New-Item -ItemType Directory -Path $replica | Out-Null
foreach ($folder in 'uploads','slides') {
    Copy-Item -LiteralPath (Join-Path $assets $folder) -Destination $replica -Recurse
}
$copyArgs = @('--source', $snapshot, '--assets-root', $assets, '--replica-root', $replica)
python -m app.copy_database @copyArgs
if ($LASTEXITCODE -ne 0) { throw 'Source or replica failed validation' }
```

3. Compare the reported counts to the frozen source. With both roots supplied the importer compares sizes and SHA-256 for referenced source media, board images and thumbnails, rejects missing or linked files and checks known source digests. It does **not** compare every old archive, generated PDF, temporary file or remote object. Check required exports and cloud objects separately. If deploying to a third location, verify again against that mounted replica. A database-only rehearsal without the root flags is not file verification.

## 4. Copy, verify and switch

Inject `MIGRATION_TARGET_URL` into the process from your secret manager, not the backend settings file. Format: `postgresql+psycopg://videomind_app:<encoded-password>@<db-host>:5432/postgres?sslmode=verify-full&sslrootcert=<encoded-ca-path>`. Confirm the destination project, role and schema before applying. Leave `DATABASE_URL` unchanged on the old fleet.

```powershell
if (-not $env:MIGRATION_TARGET_URL) { throw 'Missing private target URL' }
python -m app.copy_database @copyArgs --apply
if ($LASTEXITCODE -ne 0) { throw 'Stop: inspect the target before retrying' }
```

The importer checks schema compatibility, SQLite integrity, foreign keys, ownership and vectors. It copies in dependency order, compares rows by primary key and counts, normalizes naive timestamps as UTC and compares vectors at float32 precision. It resets PostgreSQL sequences and backfills missing media sizes on the destination when files were measured. The [version ledger](../backend/app/migrations.py) is created for the target, not copied from SQLite. A failed check rolls back the import. If the connection drops around commit, inspect the target before doing anything else. Never truncate a populated destination to retry.

1. Require the verified commit message and matching counts. Check `SELECT version FROM videomind_schema_versions ORDER BY version;` against the deployed steps. Compare source and destination counts per user and verify representative timestamps, original frames, translations and citations. Keep IDs and lecture text out of shared logs.
2. Point the new API and worker at this database via `DATABASE_URL`, configure the verified volume paths and keep traffic restricted. Follow the [deployment guide](deployment.md). Confirm readiness, sign-in, playback, search, exports, denial from another account and completion of a synthetic job. A ready API alone does not prove worker or storage health.
3. Open traffic only to the new fleet. Monitor errors, queue ages, storage backlog, database connections and volume space. Keep the old database and volume frozen through the rollback window.

### Optional private Storage mirror

The [storage adapter](../backend/app/storage.py) is not a bulk transfer utility. For new writes, configure a [private bucket](https://supabase.com/docs/guides/storage/buckets/fundamentals), no public listing or client grants, `STORAGE_BACKEND=supabase`, `SUPABASE_URL`, `SUPABASE_BUCKET`, `SUPABASE_SERVICE_ROLE_KEY` and `SUPABASE_MAX_OBJECT_MB` on the servers only. Keep the cap within both bucket and [global limits](https://supabase.com/docs/guides/storage/uploads/file-limits); Free projects have a 50 MB global ceiling. Larger local objects may be marked `local_only`. Enabling mirroring does not retroactively copy old assets. Existing `stored_objects` rows refer to the old bucket: verify object parity and queued operations before switching buckets. Test signing, retrieval and deletion with disposable data first.

## Rollback

Before accepting new writes, stop the new fleet and restore **both** the old connection and matching old volume with the previous release. Recheck sign-in and playback before reopening. After new writes, freeze both sides and take fresh snapshots; reconcile new or deleted accounts, lectures, jobs and objects before restoring traffic. There is no reverse-sync command. Do not blindly roll back the database, run both queues, edit the ledger, replay paid calls or remove backups to resolve a mismatch.
