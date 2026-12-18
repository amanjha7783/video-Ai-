# VideoMind AI · baseline audit

## Re-audit of the working tree, 18 Dec 2026

The earlier baseline below describes a different state at the same Git revision. At intake this checkout already included the schema ledger, import tool, private mirror, account portability, two worker queues, UI and CI changes. The tracked storage deletions were already present. No production database, credentials or classroom media were used for these checks.

| Priority | Verified state and risks before this pass |
| --- | --- |
| High P0 | The multipart parser runs before the route dependency checks the bearer token. Capped but anonymous requests can still consume upload spool space. PBKDF2 uses 310,000 iterations, legacy sessions have no revocation. Upload cleanup unlinks the only local copy on any commit exception, even if the server committed and the response was lost. |
| High P0 | Lecture deletion commits before local unlink and ignores gallery removal errors. An interrupted delete can strand private media indefinitely. Clearing a gallery can race a new extraction or study task. Stored playback and archive paths rely on database contents. |
| High P1 | Supabase is an optional private mirror. API and worker share local files. POST /api/uploads signs a reservation, POST /api/uploads/{upload_id}/complete streams it back and admits a video. POST V/media-link signs an available mirror. These routes have mock HTTP coverage only. Cloud upload signing currently holds the owner write lock across a network call. |
| High P2 | app.jobs now fences media work. app.learning queues edits, translation, summaries, chat, study, chapters, search, notes and Quick Notes. GET /api/tasks/{task_id} polls by owner. GET /api/ready checks one table, so a dead worker can leave accepted work pending while readiness stays green. Regular document and board exports still run in API threads. |
| Medium P3–4 | GET V/transcript/original exposes the initial text. Editing one line removes confidence and word timings from every line. Timestamps alone cannot detect a stale edit in a second tab. Citation ranking supports timestamps and “after chapter”, with no explicit in-chapter scope. |
| Medium P5 | Library displays usage from GET /api/account/usage. GET /api/account/export streams selected records. Saved notes can be regenerated but cannot be edited. Browser tests use routed API fixtures. |
| High P6 | README describes the pre-lease system. Architecture, cost, security and results links are unresolved. npm audit reported zero findings, Vite 6.4.6 and TypeScript built, pip check reported consistent requirements. 127 pytest checks passed in 20.33 s, two PostgreSQL tests skipped. Docker Linux engine absent, native PG 16.13 present without vector. |

The route map below plus these additional routes cover the current FastAPI surface. URL imports now fetch media in the worker. Authentication uses the same application identities. The current code still requires opt-in network isolation for platform extractors. See [implementation plan](implementation-plan.md) for sequencing.

Inspected the working tree at 6c6f7a6 on 17 Dec 2026 (India), **including** the pre-existing Quick Notes, board deduplication, notes, UI and ignore changes. No private lecture, production service or user database was needed to test. Results describe the baseline, not a list of outstanding defects after the upgrade.

## Evidence and priority

| Severity / priority | Finding | Consequence |
| --- | --- | --- |
| Critical P0 | npm audit reports GHSA-p4f5-76q4-ffq7 against locked Vite 6.4.5; dev and preview scripts bind all interfaces and frontend container runs dev server | Upgrade within supported line, serve built files and restrict dev binding. |
| High P0 | Git tracks 410 JPGs, two PDFs, two ZIPs under storage/slides, already deleted in the working tree. Ignore rules do not unpublish them. | Potential private classroom data in history. Preserve local copies; review before any coordinated purge. |
| High P0 | Upload extension and Content-Length checks leave multipart/chunked spooling unbounded before route; invalid media can be marked ready. Upload, Video and job commits are independent. | Disk exhaustion, orphan files or missing work. Validate, cap and couple admission. |
| High P0 | Scoped playback tickets exist but media helper accepts full access JWTs in URLs, access logging can capture query strings. Errors can include provider details; capabilities expose host paths. | Require expiring, video-specific tickets for URLs, retain bearer headers for authorized downloads, redact logs/errors. |
| High P0 | Direct file adapter validates DNS including redirects and pins TCP. yt-dlp handles secondary requests outside that policy. FFmpeg frame pipe may stall. | Enforce production egress/isolation; bound decoder lifetime and never assume provider hostname alone is sufficient. |
| High P1 | SQLAlchemy supports SQLite and psycopg + pgvector already. Additive schema inspection has no version ledger, verified cross-engine copy or asset parity check. All assets use local paths. | Keep SQLite and JWT identities; require tested, reversible migration and shared storage before scaling. |
| High P2 | API background tasks and startup daemon re-run processing rows with only an in-process semaphore. No fencing, lease, timed recovery, per-user capacity or content hash. | Two processes can publish duplicate output; jobs can stall. Use DB-backed leases rather than another server. |
| Medium P3–4 | Whole PCM WAV converted to a float array; synchronous embeddings run during edits, and retrieval loads every vector. Quick notes may re-decode lost frames. Generation holds requests open. | Bound memory and repeated work; separate media workers, optimize PG search and preserve fallback. |
| Medium P5 | Login errors and job status changes not reliably announced, toast errors expire, board modal loses focus, small typography and clipped mobile controls. | Review keyboard, responsive and live feedback paths. |
| High P6 | Development Compose defaults, no separate worker, root image, no CI workflow; dependency ranges are not a reproducible lock. | Harden builds, add test and scan gates, document secret and restore procedures. |

## Route and module trace

All paths below start with /api; V means /videos/{video_id}. Route functions are in [main.py](../backend/app/main.py). Authenticated video access uses owner-filtered queries or a user-bound slide lookup. Baseline tests establish behavior only for the paths they exercise.

| Method and path | Implementation and status at inspection |
| --- | --- |
| GET /health, /system/capabilities | Liveness and provider/host tools via llm and providers.registry. No database readiness check. |
| POST /auth/register, /auth/login; GET /auth/me | security: salted PBKDF2, HS256, DB user. Production secret guard, no refresh/revocation. |
| POST /videos/upload, /videos/process-url | Generated file name or selected provider; process_jobs → media/transcription or youtube captions → _save_segments → rag → slide_pipeline. Synthetic MP4 and stubbed direct download passed. |
| GET /videos, V, V/status; POST V/retry; DELETE V | Video rows, speech recovery, cascading delete and local file removal. No pagination or durable cleanup queue. |
| GET/PUT V/transcript; POST V/translate; GET V/translations and V/translations/{language}; GET V/subtitles/{language} | Timestamp check, replacement and re-index, stale flags, resumable generation drafts, SRT/VTT. No immutable original after edits. |
| POST V/search, V/chat, V/study; GET V/chat-history | rag: timestamp chunks, multilingual embedding, BM25 + reciprocal rank fusion, optional reranking, included OCR and contextual follow-ups. Chat saves per owner/video, validates citation numbers, not semantic entailment. |
| POST V/summarize; GET/POST V/chapters | Windowed model summaries, chapter JSON and sequence checks. Requires configured model. |
| GET/POST V/notes; GET V/notes/quick.pdf, V/export | notes, generation, slide_dedup, quick_notes, documents: evidence grouping, section refresh, local/hosted/excerpts, multilingual PDF/DOCX/text. Synthetic PDF tests passed. |
| POST V/media-ticket; GET V/media | JWT ticket and owner lookup, FileResponse byte ranges. |
| POST V/slides/extract, /videos/slides/extract-url, V/slides/cancel; GET V/slides/status | SlideExtractionJob, provider download, ffprobe, streamed frame sampling, staged run folder and atomic row swap. URL-only path requests metadata inline. |
| GET/DELETE V/slides; PATCH V/slides/{slide_id}; GET V/slides/{slide_id}/image and /thumbnail, V/slides/export.pdf and /export.zip | Original JPEG, thumbnail, inclusion and note invalidation, deduplicated PDF and full-gallery ZIP. OpenCV board transform is for comparison, not a replacement drawing. Tesseract/tesserocr are optional. |

[App.tsx](../frontend/src/App.tsx) handles auth, library, synchronized playback and ten workspace tabs; LectureNotes, QuickNotesButton and GenerationProgress separate the notes and incremental controls. The Axios client caches media tickets separately from login state. Dark/light and responsive CSS already exist. The original evaluation harness measures supplied speech, ranking, board and duplicate labels, not pretrained accuracy by itself.

## Baseline checks

- Python 3.13.1, isolated temporary SQLite, offline model settings: 63 passed in 14.21 s, pip check clean. This is compatibility, not a clean vulnerability scan. No paid endpoint, real GPU, external captions, optional diarization or handwriting quality verified.
- Node 25.0.0: TypeScript + Vite build passed, 287.73 kB JS (90.50 gzip) and 42.76 kB CSS (9.76 gzip). npm audit: one critical development dependency.
- Compose configuration parsed. Docker Desktop Linux engine pipe was absent. Local PostgreSQL 16 utilities are installed but vector extension files were not found. Neither fact proves a working production stack.
- Checked environment key names and templates without reading secret values into logs. No managed project/bucket or production cutover assumed.
