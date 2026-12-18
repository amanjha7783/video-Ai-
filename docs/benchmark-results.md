# Measurements and validation

Measured locally on 18 December 2026. Windows, Intel Core i5-12500H, Python 3.13.1, Node 25, CPU only. All inputs were synthetic. Treat these as regression checks. Real classroom accuracy, user concurrency, WAN transfer rate and GPU throughput remain unmeasured.

## Paired runs

The **intake** column uses a saved copy of the uncommitted backend at the start of this pass, already containing worker leasing, bounded speech windows and pgvector search. Both copies ran consecutively on the same machine with the same Python environment, inputs, cached weights and scripts. The Git comparison below has a different baseline. A clean checkout of 6c6f7a6 cannot reproduce the uncommitted intake.

| Workload | Intake | Updated | Measurement |
| --- | ---: | ---: | --- |
| English OCR, 5 distinct images | 207.25 ms | 124.90 ms | median of 5 after warm-up |
| Select original boards, 9 frames, OCR disabled | 63.64 ms | 65.57 ms | median of 5 |
| Board PDF, 4 inputs | 25.69 ms | 28.37 ms | median of 5 |
| BM25, 1,000 bilingual strings | 7.95 ms | 8.46 ms | median of 5 |
| Health request via TestClient | 1.54 ms | 1.57 ms | median of 30 |
| SQLite search with MiniLM | 29.02 ms | 26.12 ms | median of 5 |
| Cold process, upload through indexing | 10.11 s | 9.94 s | single run each, cached model files |
| Same-owner re-upload | 11.45 ms | 13.35 ms | single run each, same ID returned |
| Read 30 minutes PCM, decoder stub | 67.17 ms | 67.21 ms | median of 5 after warm-up |
| Peak traced PCM allocations | 27.60 MiB | 27.60 MiB | maximum of 5, excludes model and process RSS |
| Main JS / CSS gzip, default Vite build | 92.99 / 13.27 kB | 94.43 / 13.51 kB | separate optional TUS chunk adds 16.48 kB on demand |

The board, PDF and lexical timings regressed slightly in this pair. No claim of improvement for those paths or cold start. Counts matched on both sides, with 32 speech words, one board and one result for “linear algebra” with OCR off. The manual benchmark drains jobs in the same process to exclude polling delay. The PCM guard fails at 48 MiB so a full int16 copy of the 30-minute stream fails CI.

**PostgreSQL comparison against Git 6c6f7a6.** In [benchmark_postgres.py](../backend/benchmark_postgres.py) the legacy Python scan took **109.91 ms** and current retrieval **14.91 ms** on PostgreSQL 16.13 with pgvector 0.8.6. Both found 4,270 seconds. Same connection, 1,000 normalized 384-dimensional vectors, seed 934, deterministic query embedding at index 427, no reranker, one warm-up and seven timed samples per implementation. Earlier pairs were 144.30/26.11, 120.51/17.19 and 109.69/15.59 ms. The sample EXPLAIN did **not** choose HNSW. This measures the retrieval implementations, including the cost of transferring vectors to Python. It excludes model encoding and does not establish ANN recall. Measure filtered recall@K, MRR, citation support and p95 latency across many videos before tuning or promising an index benefit.

## What the models got right and wrong

- [Board fixture](../backend/benchmark.py) has a partial board, additions, a blank, a second board and a return. Both versions recovered timestamps 2 and 5 exactly, precision 2/2 and recall 2/2. Both saved JPEGs matched their labeled source bytes. All four duplicate labels matched. Byte equality checks preservation only. Visibility, blur, obstructions, blackboards, perspective, handwriting and real math still need independent human scores.
- [OCR fixture](../backend/benchmark_models.py) used tesserocr 2.13.0, Tesseract 5.5.4, English and confidence floor 55. Reusing an engine per extraction returned the same five predictions. Four lines matched exactly. The equation “x + 3 = 7” became “x+3=7”, giving 35.71% WER and 6.15% CER across the set. An earlier paired run took 309.73/178.81 ms. This result applies to the native binding. Docker uses the CLI.
- Synthetic English speech, 32 reference words, 14.21 seconds decoded audio, four CPU threads, VAD and multilingual detection enabled, word timing and diarization off. Faster-whisper 1.2.1 and CTranslate2 4.9.3. Each row is a median of three warm transcriptions after loading the model. NFC, case folding and whitespace normalization preserve punctuation and number spelling.

| Checkpoint | Compute | Time | WER | CER |
| --- | --- | ---: | ---: | ---: |
| Systran/faster-whisper-tiny | int8 | 653.36 ms | 18.75% | 16.57% |
| Systran/faster-whisper-base | int8 | 1,341.07 ms | 18.75% | 16.57% |
| Systran/faster-whisper-base | float32 | 2,045.91 ms | 18.75% | 16.57% |

Keep base int8 as the default. One synthetic sentence sequence cannot justify switching every language to tiny. Cached revisions were tiny `d90ca5fe260221311c53c58e660288d3deb8d356`, base `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66` and sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. The app resolves model names at first use. Pin and retain the approved cache for a controlled comparison.

## Reproduce

Use the [Windows setup](../README.md#windows-setup), including optional tesserocr and English data. Use Windows PowerShell with System.Speech and FFmpeg. Run from backend. Keep the returned folder outside Git. The default voice, installed fonts and encoder version can change the result. Reuse **one file** when comparing versions. The tested clip is 19.6 s and 120,415 bytes with SHA-256 `bb2e6fbff4f67a57a576ad32930f94a5ad9a9f80fe5a5fe07de88cb6e1ca84a2`.

```powershell
$python = '.\.venv313\Scripts\python.exe'
$fixture = .\make_benchmark_clip.ps1
$clip = Join-Path $fixture 'sample.mp4'
Get-FileHash -LiteralPath $clip
# First use only, downloads public weights into the user's model cache.
& $python -c "from huggingface_hub import snapshot_download as get; get('Systran/faster-whisper-tiny',revision='d90ca5fe260221311c53c58e660288d3deb8d356'); get('Systran/faster-whisper-base',revision='ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66')"
& $python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', revision='e8f8c211226b894fcb81acc59f3b34ba3efd5f42')"
# Name-based offline loaders use the local main refs. Resolve once on a new cache and check revisions.
& $python -c "from app.services.transcription import get_whisper_model; from sentence_transformers import SentenceTransformer; from faster_whisper.utils import download_model; get_whisper_model(); download_model('tiny'); SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')"
& $python benchmark.py --clip $clip
& $python benchmark_models.py --ocr --clip $clip --reference "$fixture\reference.txt" --models tiny:int8 base:int8 base:float32
& $python -m pytest -q -s tests/benchmark_pcm.py
& $python verify_pipeline.py $clip --query 'linear algebra' --ocr tesserocr
```

For the database run inject `VM_TEST_POSTGRES_URL` privately using postgresql+psycopg, a **disposable loopback database** with vector in public, and a role able to create test schemas. The baseline parameter executes Python, so use a trusted local revision only.

```powershell
& $python -c "import pathlib,subprocess,sys;pathlib.Path(sys.argv[1]).write_bytes(subprocess.check_output(['git','show','6c6f7a6:backend/app/services/rag.py']))" "$fixture\baseline_rag.py"
& $python benchmark_postgres.py --baseline "$fixture\baseline_rag.py"
& $python verify_pipeline.py $clip --query 'linear algebra' --ocr tesserocr --postgres
```

[verify_pipeline.py](../backend/verify_pipeline.py) uses TestClient, fresh temporary storage and a separate worker subprocess. The PostgreSQL run queued before starting the worker, checked duplicate admission, indexed 32 words, extracted one board with OCR, returned two sources, edited a section, downloaded a 62,740-byte PDF and checked deletion. The report exercises actual CPU inference and excerpt notes. It excludes browser networking, a paid generator and cloud storage.

**Next experiment.** On an approved CUDA host with compatible libraries and the same cache, add `--device cuda --models base:float16 base:int8_float16` to the speech benchmark. It disables CPU fallback and rejects differing repeated predictions. Record hardware, driver, warm-up, VRAM, median and tail timings, plus failure rate. Split consented lectures by instructor into development and held-out sets and report English, Hindi, code-switching and noise separately. Add time-aligned reference speech, human-marked board intervals and exact equation symbols, visibility ratings, duplicate pairs and evidence labels to [evaluate.py](../backend/evaluate.py). Compare [PaddleOCR formula recognition](https://paddlepaddle.github.io/PaddleX/main/en/pipeline_usage/tutorials/ocr_pipelines/formula_recognition.html) on cropped copies before adding another runtime. Keep originals, gate any diagram model on evidence accuracy, latency, license and consent. No GPU, vision model, LoRA or QLoRA results were collected.
