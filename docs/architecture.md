# VideoMind architecture

The [React library](../frontend/src/Library.tsx) and [workspace](../frontend/src/App.tsx) use one FastAPI application and a persistent worker. SQLite with embedded processing supports a local installation. Production requires an external worker. Both processes must see the same database and media directories.

```mermaid
flowchart LR
    Browser[React on static hosting] -->|HTTPS + JWT| API[FastAPI]
    API -->|admission and reads| DB[(SQLite or private PostgreSQL)]
    API -->|stream and serve| Disk[(Shared media volume)]
    Worker[Worker process] <-->|lease, heartbeat, results| DB
    Worker <-->|sources, JPEGs and exports| Disk
    Worker --> ASR[FFmpeg and Faster-Whisper]
    Worker --> CV[OpenCV and OCR]
    Worker --> RAG[MiniLM, BM25, fusion]
    Worker --> LLM[Excerpts, local GGUF or remote model]
    Worker <-->|optional sync and cleanup| Bucket[(Private Supabase bucket)]
    Browser -. signed staging upload .-> Bucket
    API -. bounded staging download .-> Bucket
```

## Request and job lifecycle

1. The browser authenticates with JSON email and password. [FastAPI](../backend/app/main.py) mounts one router at `/api/v1` and keeps the `/api` aliases. Only the versioned paths appear in `/openapi.json`. Use **Authorize** in `/docs` with the returned access token. API requests use an independent SQLAlchemy session. Sync DB and provider handlers run in the thread pool. The async compatibility wait releases the connection between polls.
2. Uploads are authenticated before multipart parsing. The service spools, validates and hashes bytes, serializes admission per owner and commits a video and job together. An owner-specific digest prevents duplicate processing of uploads. Streaming signed completions enter the same admission path. Duplicate detection for arbitrary remote links is limited.
3. [jobs.py](../backend/app/jobs.py) keeps a single media job per video. PostgreSQL can coordinate workers without a new broker. Conditional claims, a unique lease token, periodic renewal and publication checks reject late results. The states are pending, running, retrying, completed, failed and canceled. Expired work can retry with backoff within the attempt budget. Cancellation applies to extraction. Timeouts fence writes but cannot forcibly interrupt every native library call.
4. [learning.py](../backend/app/learning.py) records an allow-listed action, user, lecture, typed arguments and active request hash. It serializes study tasks on a lecture, clears arguments on completion, and commits changes with the result. Lost leases fail interrupted work to avoid replaying a potentially paid call. Identical active requests share a task. Completed results are available for 15 minutes. PDFs, note files, DOCX and slide ZIPs are produced in the worker. ZIP tickets reference gallery archives. Other documents expire with their tasks. Simple text and subtitle responses can return directly.
5. [The client](../frontend/src/lib/api.ts) sends `Prefer: respond-async` for queued calls. On HTTP 202, poll the relative `Location` with the same login and respect `Retry-After`. HTTP 200 contains the final JSON or file. Other final statuses reflect the operation. Old clients can await a response subject to proxy timeouts. The media API separately exposes video and slide status. A worker can be online and still have a backlog.
6. Each worker slot alternates cleanup, study, media and mirror work. SIGTERM stops new claims and gives the pool up to ten seconds to join. Monitor job age and disk space alongside `/api/ready/worker`. The media and learning limits are each applied per owner. The slot count is per process.

## Data and consistency

- [SQLAlchemy models](../backend/app/models.py) cover identities, video metadata, speech, chunks, translations, chapters, boards and vectors, chat, study material, summaries, notes, edits, draft checkpoints, job leases and private file references. Usage is computed from records and reservations. A marker in the schema ledger protects older applications from incompatible upgrades. PostgreSQL checks the role search path, exposed grants and vector dimensions. See [migration](migration.md).
- [storage.py](../backend/app/storage.py) enforces generated paths. Local originals and the database are authoritative. A transaction records pending mirror or delete operations. The worker retries those operations after restart. A separate cleanup record survives deletion of a lecture. Worker heartbeats are ephemeral. Source quota omits derived files and scratch space. Audio PCM is transient. Historical assets require a separate inventory. The ObjectStore interface is the extension point for R2 or S3.
- [Transcription](../backend/app/services/transcription.py) reads 16 kHz mono PCM in bounded windows, prefers quiet split points, offsets timestamps and combines detected languages by speech duration. VAD filters silence. Optional word timing, confidence estimates and speaker labels can be absent. The first saved transcript is retained. Clients should send the current revision on edits. Changed lines lose obsolete timing metadata, unchanged lines retain it. Editing refreshes search, invalidates notes and marks translations stale. Review older chat, study material and summaries against current evidence.
- [Board selection](../backend/app/services/boards.py) uses rectification and comparison images to score sampled states. The stored full JPEG remains unchanged. A native OCR reader is scoped to one extraction with a bounded digest cache. The gallery retains provider order and inclusion flags. Export deduplication has separate tests.
- [Retrieval](../backend/app/services/rag.py) combines timestamped multilingual vectors with BM25, reciprocal rank fusion and optional reranking. PostgreSQL computes distances and can retry an underfilled filtered ANN search exactly. SQLite scores in process. Lexical retrieval still loads text for one lecture. One-based chapter filters constrain speech, nearby excerpts and board candidates. The model receives numbered evidence. Citation range validation cannot prove entailment.
- A note edit changes title and explanation only. Its revision guards against stale saves. Source images, times and OCR stay server-controlled. Regeneration can replace the displayed edit. The authored text remains in the account export until the lecture is deleted.

## Compute choices

| Mode | Controls | Failure behavior |
| --- | --- | --- |
| Local CPU | `WHISPER_DEVICE=cpu`, `WHISPER_COMPUTE_TYPE=int8`, local MiniLM, optional GGUF | Without a generator use source excerpts, search and Quick Notes |
| CUDA worker | Compatible host and runtime, `WHISPER_DEVICE=cuda`, `WHISPER_COMPUTE_TYPE=float16` | `WHISPER_CPU_FALLBACK=true` retries the affected window on CPU on recognized device failures |
| Remote generation | Configure the server's OpenAI-compatible endpoint, model and optional key | No automatic remote retry. HTTP 429 can fall back once to an installed CPU model with `LLM_CPU_FALLBACK=true`. Long prompts can exceed that model's context |

The [generation interface](../backend/app/services/llm.py) and Whisper decoder keep provider selection out of the UI. The CPU container omits CUDA and the optional GGUF runtime. There is no deployed remote speech endpoint. Results arrive by polling, with resumable batches for notes and translation. No token streaming, automatic training or multimodal diagram interpretation is enabled.

See [measurements](benchmark-results.md), [security boundaries](security.md), [cost assumptions](cost-estimate.md) and [operator commands](deployment.md).
