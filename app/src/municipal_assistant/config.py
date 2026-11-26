"""Application settings, read from the environment and `.env` (never from code).

Development and release differ only here: Ollama on this machine versus vLLM
on the DGX Spark, local versus hosted case service.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    # Development name (Ollama); on vLLM the same model is "BAAI/bge-m3" (D-016).
    embedding_model: str = "bge-m3"
    embedding_batch_size: int = 32
    embedding_timeout_s: float = 120.0
    # Prepended to queries only (never to documents). Qwen3 embedding models need one;
    # bge-m3 is used without (D-015, D-016). In .env, write the line break of a Qwen
    # instruction as a backslash-n escape inside a double-quoted value.
    embedding_query_instruction: str = ""

    # Vector index.
    qdrant_url: str = "http://127.0.0.1:6333"

    # Retrieval: values chosen by measurement in Step 3 (D-015, D-016, docs/retrieval-eval.md).
    retrieval_mode: Literal["dense", "sparse", "hybrid"] = "hybrid"
    retrieval_k: int = 10
    retrieval_candidates: int = 40
    retrieval_fusion: Literal["rrf", "dbsf"] = "rrf"
    retrieval_rrf_k: int = 60
    retrieval_sparse_weight: float = 1.0
    retrieval_rerank_candidates: int = 0  # 0: no reranking (measured, no gain at k=10: D-016)
    reranker_model: str = ""
    reranker_cache_dir: Path = Path("models/rerank")

    # PostgreSQL: users, roles and the audit log (Step 4). 127.0.0.1, not localhost (D-012).
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_user: str = "latentia"
    postgres_password: SecretStr = SecretStr("")
    postgres_db: str = "latentia"
    postgres_pool_max: int = 4
    postgres_connect_timeout_s: int = 5

    # Development users created by `python -m municipal_assistant.db.manage seed-dev`.
    seed_admin_password: SecretStr | None = None
    seed_helpdesk_password: SecretStr | None = None
    seed_resident_password: SecretStr | None = None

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
