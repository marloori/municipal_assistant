"""Single settings module: every value comes from the environment (or `.env`).

Follows the L2 ch4 skeleton (configuration lives in one place, the client depends
on it, nothing depends on the client) and the L7 ch5/ch8 rule that the context
budget is a versioned policy: the output buffer and `max_output_tokens` are the
same number, read from one variable.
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

ReasoningEffort = Literal["none", "minimal", "low", "medium", "high"]
HistoryStrategy = Literal["truncate", "summarize"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,  # `KEY=` in .env means "use the default"
    )

    # --- OpenRouter (OpenAI-compatible Responses API) ---------------------------
    # Names follow the interface expected by the OpenAI SDK, as in the course.
    openai_api_key: SecretStr = Field(alias="OPENAI_API_KEY")
    openai_base_url: str = Field(
        default="https://openrouter.ai/api/v1", alias="OPENAI_BASE_URL"
    )
    model_name: str = Field(default="openai/gpt-5-mini", alias="MODEL_NAME")
    # Model used to compress old conversation turns; defaults to MODEL_NAME.
    summary_model_name: str | None = Field(default=None, alias="SUMMARY_MODEL_NAME")
    # gpt-5-mini is a reasoning model: reasoning tokens count against
    # max_output_tokens, so keep the effort low for chat. "none" = not sent.
    llm_reasoning_effort: ReasoningEffort = Field(
        default="low", alias="LLM_REASONING_EFFORT"
    )
    # Optional OpenRouter provider pin (e.g. "openai"), sent with
    # allow_fallbacks=false and require_parameters=true as in L13-L15.
    openrouter_provider: str | None = Field(default=None, alias="OPENROUTER_PROVIDER")
    llm_timeout_seconds: float = Field(default=30.0, gt=0, alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(default=2, ge=0, alias="LLM_MAX_RETRIES")

    # --- Token counting -----------------------------------------------------------
    # Local pre-flight estimate only (L7 ch4); provider `usage` is the source of truth.
    tokenizer_encoding: str = Field(default="o200k_base", alias="TOKENIZER_ENCODING")
    message_overhead_tokens: int = Field(
        default=4, ge=0, alias="MESSAGE_OVERHEAD_TOKENS"
    )

    # --- Context budget (L7 ch5 five-zone model) ----------------------------------
    # Application policy, not the model's advertised window.
    context_window: int = Field(default=16_000, gt=0, alias="CONTEXT_WINDOW")
    max_output_tokens: int = Field(default=1_500, gt=0, alias="MAX_OUTPUT_TOKENS")
    context_margin: int = Field(default=256, ge=0, alias="CONTEXT_MARGIN")
    system_instruction_budget: int = Field(
        default=800, ge=0, alias="SYSTEM_INSTRUCTION_BUDGET"
    )
    retrieved_context_budget: int = Field(
        default=6_000, ge=0, alias="RETRIEVED_CONTEXT_BUDGET"
    )

    # --- History management (L7 ch6) ---------------------------------------------
    history_strategy: HistoryStrategy = Field(
        default="summarize", alias="HISTORY_STRATEGY"
    )
    # Summarise when history uses more than this share of its zone (L7: 70-80%).
    summary_trigger_ratio: float = Field(
        default=0.75, gt=0, lt=1, alias="SUMMARY_TRIGGER_RATIO"
    )
    summary_max_tokens: int = Field(default=400, gt=0, alias="SUMMARY_MAX_TOKENS")
    # Most recent turns always kept verbatim when summarising.
    keep_recent_turns: int = Field(default=4, ge=0, alias="KEEP_RECENT_TURNS")

    # --- Tracing (L2 ch5, enabled with --trace) ----------------------------------
    phoenix_project_name: str = Field(
        default="municipal-assistant", alias="PHOENIX_PROJECT_NAME"
    )
    phoenix_collector_endpoint: str = Field(
        default="http://localhost:6006/v1/traces", alias="PHOENIX_COLLECTOR_ENDPOINT"
    )
    # Phoenix REST API (datasets, prompts, experiments), used by the evaluation.
    phoenix_base_url: str = Field(
        default="http://localhost:6006", alias="PHOENIX_BASE_URL"
    )
    # Redact prompts/answers from exported spans (citizen data); metrics stay.
    trace_hide_payloads: bool = Field(default=False, alias="TRACE_HIDE_PAYLOADS")

    @model_validator(mode="after")
    def _check_budget(self) -> "Settings":
        if self.max_output_tokens + self.context_margin >= self.context_window:
            raise ValueError(
                "MAX_OUTPUT_TOKENS + CONTEXT_MARGIN must be below CONTEXT_WINDOW"
            )
        return self

    @property
    def effective_summary_model(self) -> str:
        return self.summary_model_name or self.model_name


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read once."""
    return Settings()  # filled from the environment
