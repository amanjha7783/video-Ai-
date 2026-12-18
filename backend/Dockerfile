FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HOME=/home/videomind HF_HOME=/home/videomind/.cache/huggingface \
    UPLOADS_DIR=/app/storage/uploads SLIDES_DIR=/app/storage/slides \
    TEMP_DIR=/app/storage/temp TMPDIR=/app/storage/temp \
    WORKER_MODE=external ENVIRONMENT=production

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg tesseract-ocr tesseract-ocr-hin tesseract-ocr-ben \
    fonts-dejavu-core fonts-noto-core fonts-ipafont-gothic \
    libgl1 libglib2.0-0 libgomp1 nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 videomind \
    && useradd --uid 10001 --gid videomind --create-home --shell /usr/sbin/nologin videomind \
    && install -d -m 0700 -o videomind -g videomind /home/videomind/.cache \
        /app/storage /app/storage/uploads /app/storage/slides /app/storage/temp

WORKDIR /app
COPY requirements.txt ./
# Install the CPU wheel first: the default Linux PyPI distribution can pull in CUDA.
RUN python -m pip install --index-url https://download.pytorch.org/whl/cpu torch \
    && python -m pip install -r requirements.txt \
    && python -m pip check

COPY app ./app
COPY logging.json ./
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--log-config", "logging.json"]
