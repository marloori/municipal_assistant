"""Single settings module: every value comes from the environment (or `.env`).

Configuration lives in one place: the client depends on it, nothing depends on the
client. The context budget is a versioned policy: the output buffer and `max_output_tokens` are the
same number, read from one variable.
Application settings, read from the environment and `.env` (never from code).

Development and release differ only here: Ollama on this machine versus vLLM
on the DGX Spark, local versus hosted case service.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# config.py -> municipal_assistant -> src -> app -> repository root. The single
# `.env` lives at the root (docker compose reads it there too), so it is found
# whatever the working directory. A `.env` in the cwd, if any, overrides it, and
# real environment variables override both (containers set them directly).
REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILES = (REPO_ROOT / ".env", Path(".env"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,  # `KEY=` in .env means "use the default"
    )

    # --- Context budget (five-zone model) ------------------------------------------
    # Application policy, not the model's advertised window.
    context_window: int = Field(default=16_000, gt=0, alias="CONTEXT_WINDOW")
    max_output_tokens: int = Field(default=1_500, gt=0, alias="MAX_OUTPUT_TOKENS")
    context_margin: int = Field(default=256, ge=0, alias="CONTEXT_MARGIN")
    # The instruction zone is estimated from the agent's real prompt (agent/budget.py).
    retrieved_context_budget: int = Field(default=6_000, ge=0, alias="RETRIEVED_CONTEXT_BUDGET")

    # --- Tracing (docs/tracing.md) -------------------------------------------------
    # The API traces when this is true (`municipal-assistant-serve --trace` sets it);
    # the evaluation and the acceptance runner use `--trace`.
    trace_enabled: bool = Field(default=False, alias="TRACE_ENABLED")
    phoenix_project_name: str = Field(default="municipal-assistant", alias="PHOENIX_PROJECT_NAME")
    phoenix_collector_endpoint: str = Field(
        default="http://localhost:6006/v1/traces", alias="PHOENIX_COLLECTOR_ENDPOINT"
    )
    # Phoenix REST API (datasets, prompts, experiments), used by the evaluation.
    phoenix_base_url: str = Field(default="http://localhost:6006", alias="PHOENIX_BASE_URL")
    # Redact prompts/answers from exported spans (citizen data); metrics stay.
    trace_hide_payloads: bool = Field(default=False, alias="TRACE_HIDE_PAYLOADS")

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
    # Longest wait for a pooled connection. Short on purpose: with the database down, an
    # audit write must not hold a contract request (psycopg_pool's default is 30 s).
    postgres_pool_timeout_s: float = 3.0

    # Web UI sessions (Step 4b): a signed cookie; the role is re-read on every request.
    session_secret: SecretStr = SecretStr("")  # at least 32 characters, or the app refuses to start
    session_max_age_s: int = 8 * 3600
    # True only when the UI is served over HTTPS; over plain HTTP the browser would drop the cookie.
    session_cookie_secure: bool = False
    login_max_failures: int = 5
    login_window_s: int = 15 * 60

    # Development users created by `python -m municipal_assistant.db.manage seed-dev`.
    seed_admin_password: SecretStr | None = None
    seed_helpdesk_password: SecretStr | None = None
    seed_resident_password: SecretStr | None = None

    # Document ingestion.
    ocr_model_dir: Path = Path("models/ocr")
    document_storage_dir: Path = Path("storage/documents")
    chunk_max_tokens: int = 350
    chunk_overlap_share: float = 0.12
    # Longest processing of one upload (D-024). The slowest corpus file takes about 29 s,
    # and the acceptance client waits 600 s, so the server always answers first.
    ingest_max_s: float = Field(default=180.0, gt=0)

    # Case service (Step 6, D-025): our dummy in development, the hosted one on release day.
    # The token stays in the backend: never in prompts, the browser, logs or the image.
    case_service_url: str = "http://127.0.0.1:8001"
    case_service_token: SecretStr = SecretStr("")
    case_service_timeout_s: float = Field(default=10.0, gt=0)

    # Chat agent (Step 6, D-028, D-029). The model is LLM_BASE_URL / LLM_MODEL above, called
    # through Chat Completions. The whole turn has a deadline: the acceptance runner waits
    # 180 s and the web page 120 s, so the server always answers first.
    chat_deadline_s: float = Field(default=100.0, gt=0)
    chat_model_timeout_s: float = Field(default=60.0, gt=0)
    chat_max_iterations: int = Field(default=6, ge=1, le=20)
    # Phase 2 (the strict-JSON answer) sees the earlier turns too. False: only the current
    # turn (its message, tool results and draft), which already used the history (D-049).
    chat_phase2_history: bool = Field(default=True, alias="CHAT_PHASE2_HISTORY")
    # The LLM guardrail at ingestion (Step 3b pass 2, D-050): the chat model rates every
    # chunk the safety checks passed; flagged chunks are withheld for review. Off by
    # default: nobody reviews during an acceptance run, so a false alarm would hide a
    # passage an answer needs.
    guardrail_enabled: bool = Field(default=False, alias="GUARDRAIL_ENABLED")
    guardrail_threshold: float = Field(default=0.5, gt=0, le=1, alias="GUARDRAIL_THRESHOLD")
    # Extra JSON fields of each model request, to switch reasoning ("thinking") off. Ollama:
    # {"reasoning_effort": "none"}; vLLM with Qwen: {"chat_template_kwargs":
    # {"enable_thinking": false}} (to verify on the Spark); empty: send nothing.
    chat_extra_body: str = '{"reasoning_effort": "none"}'
    # The agent's prompt files (`prompts/{name}_{version}.txt`, D-038): a version such as
    # "v3", or empty for the highest version on disk. Changing one needs no code change.
    prompt_agent_system: str = Field(default="", alias="PROMPT_AGENT_SYSTEM")
    prompt_agent_final_passages: str = Field(default="", alias="PROMPT_AGENT_FINAL_PASSAGES")
    prompt_agent_final_no_passages: str = Field(default="", alias="PROMPT_AGENT_FINAL_NO_PASSAGES")

    # Monitoring dashboard (`municipal-assistant-dashboard`, D-039). It reads Phoenix: the live
    # project PHOENIX_PROJECT_NAME and the `evaluators` project. Live panels refresh every
    # DASHBOARD_REFRESH_S seconds and read at most DASHBOARD_MAX_SPANS spans of each kind.
    dashboard_refresh_s: int = Field(default=10, ge=2)
    dashboard_max_spans: int = Field(default=5_000, ge=100)
    # Price per million tokens, to estimate cost: the spans carry token counts, not money.
    # Empty: cost panels show tokens only. A local model has no per-token price; set what
    # the hosted equivalent would cost to compare, and say so when you report it.
    dashboard_price_input_per_mtok: float | None = Field(default=None, ge=0)
    dashboard_price_output_per_mtok: float | None = Field(default=None, ge=0)
    dashboard_currency: str = "USD"

    # Web frontend served by the API (same origin, no CORS).
    frontend_dir: Path = Path("frontend/src")

    @model_validator(mode="after")
    def _check_budget(self) -> "Settings":
        if self.max_output_tokens + self.context_margin >= self.context_window:
            raise ValueError("MAX_OUTPUT_TOKENS + CONTEXT_MARGIN must be below CONTEXT_WINDOW")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read once."""
    return Settings()  # filled from the environment
