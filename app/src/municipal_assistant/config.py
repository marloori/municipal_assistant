"""Application settings, read from the environment and `.env` (never from code).

Development and release differ only here: Ollama on this machine versus vLLM
on the DGX Spark, local versus hosted case service.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Language model and embeddings: any OpenAI-compatible endpoint.
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_api_key: SecretStr = SecretStr("ollama")
    llm_model: str = ""
    embedding_base_url: str = "http://127.0.0.1:11434/v1"
    embedding_api_key: SecretStr = SecretStr("ollama")
    embedding_model: str = "qwen3-embedding:0.6b"
    embedding_batch_size: int = 32
    embedding_timeout_s: float = 120.0

    # Vector index.
    qdrant_url: str = "http://127.0.0.1:6333"

    # Document ingestion.
    ocr_model_dir: Path = Path("models/ocr")
    document_storage_dir: Path = Path("storage/documents")
    chunk_max_tokens: int = 350
    chunk_overlap_share: float = 0.12

    # Web frontend served by the API (same origin, no CORS).
    frontend_dir: Path = Path("frontend/src")


@lru_cache
def get_settings() -> Settings:
    """Settings loaded once per process."""
    return Settings()
