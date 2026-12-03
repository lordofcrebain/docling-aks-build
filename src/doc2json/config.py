"""Runtime configuration, read from environment variables with the prefix DOC2JSON_."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOC2JSON_", env_file=".env", extra="ignore")

    # --- API ---
    api_keys: str = Field("", description="Comma-separated API keys. Empty = no authentication (local development only).")
    max_file_mb: int = Field(100, description="Maximum upload size in MB.")
    max_concurrent: int = Field(1, description="Parallel conversions per replica. Docling is CPU-heavy; scale out with replicas instead.")
    queue_wait_seconds: float = Field(30, description="How long a request waits for a free conversion slot before 503.")

    # --- Conversion ---
    document_timeout: float = Field(200, description="Docling time budget per document in seconds (API stays below the 240 s ingress limit).")
    max_pages: int = Field(1000, description="Reject PDFs with more pages than this.")
    ocr_engine: Literal["tesseract", "rapidocr", "easyocr"] = "tesseract"
    ocr_lang: str = Field("deu,eng", description="OCR languages (Tesseract codes for tesseract, e.g. deu,eng).")
    table_mode: Literal["accurate", "fast"] = "accurate"
    warmup: bool = Field(True, description="Load the PDF models at startup so the first request is not slow.")

    # --- Output defaults ---
    chunk_max_tokens: int = Field(512, description="Target chunk size (approximate tokens).")

    # --- Azure Storage (async jobs + worker) ---
    blob_account_url: str = Field("", description="https://<account>.blob.core.windows.net")
    queue_account_url: str = Field("", description="https://<account>.queue.core.windows.net")
    input_container: str = "doc2json-in"
    output_container: str = "doc2json-out"
    queue_name: str = "doc2json-events"
    worker_max_messages: int = Field(5, description="Messages a single job execution processes before it exits.")
    worker_max_attempts: int = Field(3, description="After this many failed attempts a message is dropped and an error file is written.")

    @property
    def api_key_set(self) -> set[str]:
        return {k.strip() for k in self.api_keys.split(",") if k.strip()}

    @property
    def ocr_lang_list(self) -> list[str]:
        return [x.strip() for x in self.ocr_lang.split(",") if x.strip()]

    @property
    def storage_enabled(self) -> bool:
        return bool(self.blob_account_url)


@lru_cache
def get_settings() -> Settings:
    return Settings()
