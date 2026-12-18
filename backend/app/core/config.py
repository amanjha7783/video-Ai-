from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "VideoMind AI"
    environment: Literal["development", "test", "production"] = "development"
    secret_key: str = "change-this-development-secret-before-deployment"
    access_token_expire_minutes: int = 1440
    database_url: str = "sqlite:///./videomind.db"
    db_pool_size: int = Field(3, ge=1)
    db_max_overflow: int = Field(2, ge=0)
    db_pool_timeout_seconds: int = Field(10, gt=0)
    worker_mode: Literal["embedded", "external", "manual"] = "embedded"
    job_lease_seconds: int = Field(120, ge=15)
    job_timeout_seconds: int = Field(21600, ge=30)
    job_max_attempts: int = Field(3, ge=1, le=10)
    max_active_jobs_per_user: int = Field(4, ge=1)
    max_storage_mb_per_user: int = Field(2048, ge=1)
    retention_days: int = Field(0, ge=0)
    storage_backend: Literal["local", "supabase"] = "local"
    supabase_url: str = ""
    supabase_service_role_key: SecretStr = SecretStr("")
    supabase_bucket: str = "videomind-private"
    supabase_max_object_mb: int = Field(50, ge=1)
    isolated_extractor_egress: bool = False
    uploads_dir: str = "../storage/uploads"
    rate_limit_per_minute: int = 90
    max_upload_mb: int = Field(500, ge=1)
    whisper_model: str = "base"
    whisper_device: str = "cpu"
    whisper_threads: int = 4
    whisper_chunk_seconds: int = Field(300, ge=30, le=900)
    whisper_word_timestamps: bool = False
    whisper_cpu_fallback: bool = True
    whisper_multilingual: bool = True
    diarization_model: str = ""
    hf_token: str = ""
    whisper_compute_type: str = "int8"
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    reranker_model: str = ""
    min_semantic_score: float = 0.28
    embedding_dimensions: int = 384
    llm_local_model: str = "../storage/models/Qwen3.5-2B-Q4_K_M.gguf"
    llm_cpu_fallback: bool = False
    llm_threads: int = 6
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "gpt-4o-mini"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Slide Extraction Settings
    slides_enabled: bool = True
    slides_dir: str = "../storage/slides"
    temp_dir: str = "../storage/temp"
    slide_sample_fps: float = 1.0
    slide_output_width: int = 1280
    slide_max_concurrent_jobs: int = Field(2, ge=1, le=16)
    slide_min_interval_seconds: float = 1.5
    slide_detection_threshold: float = 0.02
    slide_max_video_size_mb: int = 500
    slide_max_duration_minutes: int = 240
    slide_similarity_threshold: float = 0.88
    slide_max_extracted: int = 200

    board_erase_fraction: float = 0.28
    pdf_font_paths: str = ""
    ocr_backend: str = "tesseract"
    tessdata_dir: str = ""
    tesseract_cmd: str = "tesseract"
    ocr_languages: str = "eng"
    ocr_min_confidence: float = 55
    max_sampled_frames: int = 18000

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


settings = Settings()
