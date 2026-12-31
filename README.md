# VideoMind AI

VideoMind turns a lecture into a searchable transcript, a gallery of original board captures and a study guide. A student can check a formula against the frame it came from, jump back to the explanation and export only the boards they want.

![The VideoMind player and synchronized transcript](docs/workspace.png)

These screenshots are from the running application processing a synthetic algebra lecture with synthesized speech. No external language model was configured for the screenshots.

## What works

| Workflow | Implementation |
| --- | --- |
| Import | MP4, MOV, AVI, MKV, WebM and MPEG uploads. Public YouTube captions, supported public media files and provider adapters where access is permitted |
| Listen | FFmpeg PCM audio, pretrained faster-whisper with VAD, original script, timestamped corrections, re-indexing and optional pyannote speaker labels |
| Review | Logical board sections, thumbnails, full captures, keyboard navigation, timestamps, OCR preview, inclusion controls and a ZIP of all images |
| AI Lecture Notes | Timestamped sections, images, OCR, source excerpts or model explanations, formulas, examples, revision guide and optional practice questions. Update individual sections without decoding the video again |
| Ask video | Per-video keyword and vector retrieval, conversational follow-ups, numbered evidence, time queries and associated board previews |
| Study | Summaries, chapter outlines, topic explanations, revision, definitions, formula sheets, flashcards, short answers, viva and MCQs with hidden answers and explanations |
| Export | Original or translated transcript PDF, selected board PDF, complete notes PDF, DOCX, Markdown, TXT, SRT and WebVTT. Summary, study and chat exports remain available |

Without an LLM, **Source excerpts** displays actual speech, available board text and extractive notes. Chat returns matching excerpts. Configuring a compatible model enables generated explanations, translation, summaries, quizzes and model-written answers. The selected endpoint receives the applicable text, including OCR and chat context. The optional CPU model runs locally and requires no API key.

![A lecture notes section with its source board](docs/notes.png)

## Architecture

```mermaid
flowchart TD
    UI[React + TypeScript + Vite] --> API[FastAPI / JWT]
    API --> DB[(SQLAlchemy / SQLite or PostgreSQL + pgvector)]
    API --> Jobs[Persisted video and extraction job state]
    Jobs --> Input[Local upload or permitted provider]
    Input --> Audio[FFmpeg mono PCM / Whisper + VAD]
    Input --> Frames[FFmpeg JPEG stream / OpenCV]
    Input --> Captions[Public YouTube captions]
    Audio --> Speech[Timestamped speech]
    Captions --> Speech
    Frames --> Gallery[Selected JPEGs / optional Tesseract OCR]
    Gallery --> Notes[Time-aligned lecture notes]
    Speech --> Notes
    Speech --> Search[BM25 + multilingual cosine / rank fusion]
    Gallery --> Search
    Notes -->|topic hints| Search
    Search --> Answer[Evidence excerpts or grounded LLM]
    Notes --> Export[ReportLab / python-docx / Markdown]
```

### How a board becomes a page

1. FFprobe checks video metadata. FFmpeg streams sampled JPEGs at the chosen resolution. A sample budget reduces the rate on long recordings. The extractor keeps small comparison images and the current candidates in memory.
2. OpenCV looks for a large quadrilateral, rectifies it for comparison when found and falls back to the full frame. Morphology isolates dark marker or light chalk. Phase correlation compensates for small camera shifts. Laplacian sharpness and large foreground or glare regions influence selection.
3. The tracker compares added and lost strokes. Progressive additions replace the previous partial state. Erasure, a persistent edit or a stable scene change opens a new section. The section start and the chosen frame time are stored separately.
4. SHA-256, DCT perceptual hashes, local SSIM, stroke differences and optional OCR comparisons help remove returns and preserve changes to formulas. OCR uses confidence filtering. The exported evidence is the full sampled JPEG. No generative model redraws it.
5. Review **Boards & slides** before exporting. Re-extraction publishes a new gallery on success. The selection controls notes, board retrieval and the board-only PDF. Previously extracted galleries need re-extraction to gain OCR and section metadata.

**Board-only PDF** compares selected screenshots across the whole recording, including older galleries. Download again to skip repeats caused by small cursor movements or a presenter in a fixed corner window. The first selected copy keeps its original timestamp and full image. Tiny edits can be mistaken for cursor motion, and moving camera windows can still produce repeats. The gallery and ZIP keep all extracted images.

**Quick notes PDF** is available on each ready library card, in AI Lecture Notes and in Export. It combines selected slides, timestamped excerpts in the original language and space for handwritten notes. It works with speech alone or slides alone. It samples the transcript and requires no model. If an uploaded video still exists but a selected image is missing, the download can temporarily recover the exact frame by its hash. This can take longer for large videos. It never downloads a remote video for quick notes or replaces saved AI notes.

For explanations, choose **AI Lecture Notes**, select the language (including Hinglish) and choose **Generate & download PDF**. To include new images, extract and select the slides first. Repeated captures of the same board are combined before generating notes.

### Speech, retrieval and generation

- Whisper performs pretrained inference with automatic language detection and silence filtering. It can switch language by segment. YouTube captions depend on the published tracks. Timing is kept on translation and corrections.
- Speech chunks overlap at segment boundaries with duration and silence-gap checks. The default Sentence Transformer produces 384-dimensional multilingual embeddings. SQLAlchemy stores them as pgvector on PostgreSQL or JSON on SQLite. Cosine scoring currently runs in Python over one video's chunks. OCR is embedded during extraction when the speech index is available. Missing board vectors are computed at query time when possible.
- BM25 and semantic rankings are combined by reciprocal rank fusion. Optional cross-encoder reranking considers up to 30 matches. Explicit timestamps resolve to real speech intervals or nearby board text. Broad requests sample chronological ranges. Generated topic labels are search hints. Numbered sources contain the underlying transcript or OCR, surrounding speech, seek time and available board reference.
- The model sees at most eight recent messages for the same video and user. The UI loads the latest 100. Unsupported or invalid numbered citations are rejected. Correct numbering alone cannot establish that a claim is true.
- Notes align sections with board starts, available chapters and time windows. The PDF includes a cover, page-numbered contents and revision pages. Markdown embeds images as data URLs. When sources change, regenerate notes and affected translations.
- This repository uses pretrained models, traditional computer vision, retrieval and optional LLM generation. It contains no model training or fine-tuning.

## Windows setup

For private, zero-hosting-cost laptop deployment, use the [automated laptop launcher](docs/laptop-hosting.md). It builds the UI, installs CPU dependencies and (optionally) the verified local Qwen model, and serves the application and API from a single loopback origin. Remote access is gated on the actual dependency audit.


The verified development path uses Python 3.13, npm and FFmpeg with FFprobe on PATH. The older Python 3.11 beta on the original machine could not load PyTorch. Use a separate environment to preserve existing installations. First use downloads Whisper and multilingual MiniLM weights unless already cached.

**Terminal 1** in PowerShell

```powershell
Set-Location E:\videomind-ai\backend
ffmpeg -version
ffprobe -version
if (!(Test-Path .\.venv313\Scripts\python.exe)) { py -3.13 -m venv .venv313 }
.\.venv313\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Set a private random `SECRET_KEY` in `backend/.env`. If you already have a configured database, keep its connection and back it up before upgrading. Startup creates missing tables, including `generation_drafts` for resumable work, and runs the additive migration in `app/migrations.py` for legacy slides, videos and translations.

**Local AI for Windows**. From the same `backend` directory, install the optional CPU runtime and download the pretrained quantized Qwen3.5 2B model once (about 1.3 GB). Skip this step if using a separate model endpoint or source excerpts.

```powershell
.\.venv313\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv313\Scripts\python.exe setup_local_model.py
```

The installer checks the SHA-256 digest and loads the weights from `storage/models`. Leave `LLM_BASE_URL` and `LLM_API_KEY` empty for in-process generation. Restart the API, check that `/api/health` reports `"llm_provider": "local"`, then look for **Local AI · Qwen** in the workspace. The default Docker image skips this optional runtime.

Choose **Hinglish** for Hindi written in Roman letters with familiar English terms in Translate, AI Lecture Notes, Summary, Ask video, Study assistant or Chapters. Exports retain source timestamps, board images and original OCR. CPU inference can take a long time for a full lecture. The web app saves completed translation batches and AI note sections. Pause and generate again with the same settings to resume. Editing the source invalidates those checkpoints. Check technical terms and calculations against the recording.

**Optional Windows OCR** in the same terminal

```powershell
.\.venv313\Scripts\python.exe -m pip install -r requirements-ocr-windows.txt
New-Item -ItemType Directory -Force .\.venv313\tessdata | Out-Null
foreach ($lang in 'eng','hin','ben') {
  Invoke-WebRequest "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/$lang.traineddata" -OutFile ".\.venv313\tessdata\$lang.traineddata"
}
```

Use `OCR_BACKEND=tesserocr` and `OCR_LANGUAGES=eng+hin` in `backend/.env` for mixed English and Hindi boards. Use just `eng` for English. The default searches for the Tesseract executable, then tries tesserocr with local traineddata. Missing OCR still allows visual selection. Check `/api/system/capabilities` and inspect actual OCR in the gallery.

**Start the API** from the backend folder

```powershell
.\.venv313\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

**Terminal 2**

```powershell
Set-Location E:\videomind-ai\frontend
npm ci
if (!(Test-Path .env)) { Copy-Item .env.example .env }
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open [VideoMind](http://127.0.0.1:5173), [health](http://127.0.0.1:8000/api/health) and [API documentation](http://127.0.0.1:8000/docs). Keep `VITE_API_URL` pointed at the running API.

### Docker Compose

From the repository root, copy `.env.example` to `.env` only if absent, replace development secrets and run `docker compose up --build` with Docker Desktop running. Compose uses PostgreSQL 16 with pgvector, a model cache volume and local storage. The backend image includes FFmpeg, Tesseract with English, Hindi and Bengali data, and Unicode fonts. The Compose credentials and Vite server are for development. Configuration validation alone does not test the containers.

### Settings

See [backend/.env.example](backend/.env.example) for local settings and [.env.example](.env.example) for Compose overrides.

| Setting | Use |
| --- | --- |
| `DATABASE_URL`, `UPLOADS_DIR`, `SLIDES_DIR`, `TEMP_DIR` | SQLite by default. Local paths resolve from the backend directory |
| `MAX_UPLOAD_MB`, `SLIDE_MAX_VIDEO_SIZE_MB`, `SLIDE_MAX_DURATION_MINUTES` | 500 MB upload and remote limits, 240-minute duration cap |
| `WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE_TYPE`, `WHISPER_THREADS` | Defaults are base, cpu, int8 and 4. Avoid English-only models for multilingual speech |
| `DIARIZATION_MODEL`, `HF_TOKEN` | Optional pyannote.audio 4 compatible pipeline. Install separately and obtain any required model access. Speaker labels use maximum overlap. An unavailable pipeline leaves labels empty |
| `SLIDE_SAMPLE_FPS`, `MAX_SAMPLED_FRAMES`, `SLIDE_OUTPUT_WIDTH`, `SLIDE_MAX_EXTRACTED` | Defaults are 1 fps, 18000 samples, 1280 pixels and 200 captures |
| `SLIDE_MIN_INTERVAL_SECONDS`, `SLIDE_DETECTION_THRESHOLD`, `SLIDE_SIMILARITY_THRESHOLD`, `BOARD_ERASE_FRACTION` | Default interval 1.5 seconds, stroke sensitivity 0.02, similarity 0.88 and erase fraction 0.28 |
| `OCR_BACKEND`, `TESSERACT_CMD`, `TESSDATA_DIR`, `OCR_LANGUAGES`, `OCR_MIN_CONFIDENCE` | Select off, tesseract or tesserocr. Default confidence floor 55 |
| `PDF_FONT_PATHS` | Extra TrueType font paths separated by semicolons on Windows or colons on Linux. ReportLab uses HarfBuzz and available system fonts including Nirmala and Noto. Verify script coverage on the target host |
| `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, `MIN_SEMANTIC_SCORE`, `RERANKER_MODEL` | Match dimensions to the database and re-index if the embedding model changes. Optional cross-encoder defaults off |
| `LLM_LOCAL_MODEL`, `LLM_THREADS` | Path to the local Qwen GGUF relative to backend and CPU thread count (default 6). Set the path to an empty string to disable it |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | A configured OpenAI-compatible endpoint takes precedence. For local inference set the base URL, e.g. `http://localhost:11434/v1`, and the name of an installed model |
| `RATE_LIMIT_PER_MINUTE`, `SLIDE_MAX_CONCURRENT_JOBS` | Per-process write request limit per client IP and concurrent media job slots. Defaults are 90 and 2 |

## API map

Authenticate with `POST /api/auth/register` or `POST /api/auth/login`. Use a bearer token for private calls. Video-specific paths below begin with `/api/videos/{id}`.

| Action | Routes |
| --- | --- |
| Library | `POST /api/videos/upload`, `POST /api/videos/process-url`, `GET /api/videos`, `GET /status`, `POST /retry`, `DELETE /api/videos/{id}` |
| Playback | `POST /media-ticket`, `GET /media?token=…`. The browser uses an expiring ticket scoped to a video |
| Speech | `GET/PUT /transcript`, `POST /translate`, `GET /translations`, `GET /translations/{language}`, `GET /subtitles/{language}?fmt=vtt` |
| Quick notes | `GET /notes/quick.pdf` |
| Boards | `POST /slides/extract`, `POST /api/videos/slides/extract-url`, `GET /slides/status`, `POST /slides/cancel`, `GET/DELETE /slides` |
| Review | `PATCH /slides/{slide_id}` with `{"included":false}`, `GET /slides/{slide_id}/image` or `/thumbnail`, `GET /slides/export.pdf` or `/slides/export.zip` |
| Notes | `POST /notes` with `{"language":"original","mode":"auto","quiz":false}`. Supply zero-based `section` to refresh one section. Preview via `GET /notes?language=original` |
| Learning | `POST /search`, `POST /chat`, `GET /chat-history`, `POST /study`, `POST /summarize`, `GET/POST /chapters` |
| Documents | `GET /export?kind=notes&fmt=pdf&language=original`. Also supports transcript, summary, study and chat |

## Check a real classroom lecture

1. Register and upload a recording you have permission to process. Choose a short clip containing progressive writing, a pause, a small equation correction and an erasure. Record their actual times first.
2. Compare transcript language, original script and timing against the audio. Save a correction and verify search finds the new text. If configured, generate a translation and compare subtitle times.
3. Review **Boards & slides** at full size. Check whether the completed board survived, the teacher obscures any writing and a changed equation has its own capture. Try 2 fps for brief states. Exclude unwanted frames.
4. Generate **AI Lecture Notes**, compare each section with playback and check the OCR. Update a section, then open all three PDFs. Verify the contents page, image order, formulas and language glyphs.
5. Ask about an actual timestamp, a board equation and a follow-up. Click the evidence and check the seek position. Ask an unrelated question to check abstention. With a model configured, try MCQs before revealing answers.

## Tests and evaluation

```powershell
Set-Location E:\videomind-ai\backend
.\.venv313\Scripts\python.exe -m pytest -q
.\.venv313\Scripts\python.exe -m pip check
Set-Location ..\frontend
npm run build
Set-Location ..
docker compose config --quiet
```

Tests isolate uploads, slides and SQLite in a temporary directory. Synthetic frames cover accumulation, erasure, equation changes, glare/occlusion heuristics, repeats, jitter and blur. API tests cover exports, permissions, limits, job recovery, timestamps, translations and citation validation. Model-dependent unit tests use controlled responses. They do not benchmark pretrained model quality.

For independent evaluation, run `python evaluate.py labels.json --k 5 --tolerance 2` from the backend environment. Supply your own JSON arrays using the schema below. The sample illustrates field types only. Omit unavailable categories.

```json
{
  "speech": [{"reference":"human transcript", "prediction":"recognized text"}],
  "queries": [{"relevant":["source-A"], "ranked":["source-B","source-A"], "citation_supported":[true,false]}],
  "boards": [{"reference":[12.0,48.0], "prediction":[11.5,48.5]}],
  "duplicates": [{"reference":true, "prediction":false}]
}
```

WER and CER use Unicode NFC, case folding and normalized whitespace. Punctuation and number spelling matter. Recall@K and MRR use labeled source IDs. Citation accuracy requires manual support judgments. Board precision and recall use one-to-one timestamp matching within the specified tolerance. Duplicate accuracy compares labeled pairs. Undefined ratios are null.

## Operational limits and next work

- Use one API process. Video and board job records resume on startup and active work is bounded. Retry failed speech or rerun extraction. Board cancellation is cooperative. There are no distributed job leases. Generation calls are synchronous. The web app sends `incremental: true` for translation and notes and repeats the request while `done` is false. Non-incremental API calls wait for the whole result. A separate persistent worker with leasing and quotas is the next step for multi-server deployments.
- Frame sampling can miss brief edits. The foreground heuristic is not a trained person detector. Blur, camera motion, glare and handwriting can defeat OCR. Review original images. Evaluate handwriting-specific recognition against labeled classroom material before relying on it for math.
- The chatbot reads speech and OCR. It cannot interpret an unlabeled diagram from pixels. Models can still produce errors. Long-video overview retrieval samples sections and may omit details. Verify citations. Speaker diarization, CJK and complex right-to-left typography depend on local models and fonts.
- Public URLs are limited by provider support, permissions, captions, media format and platform restrictions. No credentials or DRM workarounds are provided. Direct URLs require a supported file extension. Each redirect is revalidated. Use network egress rules and sandbox external media tools before exposing them publicly. Some containers and codecs cannot play in every browser. YouTube uses embed start times, without continuous playback synchronization.
- Before deployment, configure HTTPS, a private media volume, strong secrets, a reverse-proxy body limit, request quotas and redacted logs. Legacy query tokens remain accepted for compatibility. Avoid logging URLs with credentials or tickets. Add distributed rate limiting, retention and backup policies.
- **Repository hygiene**. The original checkout already tracked 410 JPEGs, two PDFs and two ZIPs under `storage/slides`, plus `frontend/tsconfig.tsbuildinfo`. Review `git ls-files storage/slides`, back up any needed files, then use `git rm -r --cached -- storage/slides` and `git rm --cached -- frontend/tsconfig.tsbuildinfo` only when ready to stage untracking. These commands leave local files in place. Existing Git history still contains prior artifacts. Review privacy before publishing.
