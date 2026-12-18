# Implementation plan

## Follow-up plan for the existing upgrade, 18 Dec 2026

1. Establish isolated baseline measurements and run the existing tests. Keep all current workspace changes and the developer database intact.
2. **P0** Authenticate before multipart parsing, upgrade passwords on successful login and fail safely on ambiguous upload commits. Serialize conflicting operations. Persist local cleanup intent with deletion and retry safely after restart.
3. **P1–2** Exercise migration and vector search against a disposable PostgreSQL server. Shorten storage transactions, validate ownership and expose worker liveness separately from database readiness.
4. **P3–5** Preserve evidence on edits, add conflict detection, improve scoped retrieval, and make saved notes editable and exportable. Exercise real cached CPU models on synthetic input, then check accessible browser flows.
5. **P6** Reconcile the deployment guide, README, security and cost assumptions, benchmark methodology, screenshots and release gates. Report externally untested integrations separately.

## Earlier plan

This is the pre-change plan. See [benchmarks](benchmark-results.md), [architecture](architecture.md) and [deployment](deployment.md) for the verified outcome and remaining gates. Each slice should retain the local SQLite path and existing /api contracts unless the old behavior is insecure.

1. **P0 — admission and integrity.** Patch Vite, isolate dev server; cap multipart parsing and validate file signatures, bound external tools, tighten URL policy, redact exceptions and scope tickets. Test wrong owner, media audience, malformed upload, corrupt source, cleanup and rollback. Leave pending user edits and history intact.
2. **P1 — persistence.** Add version tracking, indexes and bounded pooling. Rehearse read-only SQLite snapshot → empty target with counts, identifiers, JSON, vectors and sequence checks. Keep PBKDF2/JWT rather than assuming Supabase Auth can import these hashes. Add optional private object storage behind a typed boundary with owner paths and cleanup, plus quota accounting. Do not cut over live data.
3. **P2 — work execution.** Queue on the same DB transaction as admission. Use one renewable lease per video with fencing, retry/backoff, timeout, cancellation and separate worker command. Preserve local mode and old interrupted rows; test contention, restart, stale owner, and existing gallery integrity.
4. **P3–4 — inference and retrieval.** Keep original frames, cached models and timestamp contracts. Improve compute fallback, quality metadata, edit provenance and PG vector search; compare on identical fixtures. Only change heuristics with labels. Treat OCR/transcript as untrusted and cite only authorized evidence.
5. **P5 — learning UI.** Extend current responsive React screens. Prioritize measured upload progress, useful queue and quota states, legible themes, keyboard-safe board review and real empty/error states. Build, test and inspect rendered screens.
6. **P6 — release.** Add non-root production containers, separate worker, static frontend, automated checks, local performance measurements, recovery and cost guidance. No paid deployment, external data copies, pushes or history edits. Require verification on disposable PostgreSQL + private storage, representative lectures, target hardware and the configured model before advertising production readiness.
