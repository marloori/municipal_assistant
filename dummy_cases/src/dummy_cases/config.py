"""Settings of the dummy case service, read from the environment or a `.env` file.

The service accepts the same `CASE_SERVICE_TOKEN` the main app sends, so one value in the
repository's `.env` serves both in development.
"""

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_TOKEN_LENGTH = 16
PLACEHOLDER_TOKENS = frozenset({"change-me", "changeme"})


class Settings(BaseSettings):
    """Configuration; every field maps to the environment variable of the same name."""

    # env_ignore_empty: `KEY=` (as in .env.example and compose) means "use the default".
    # An empty token still fails, because the default token is rejected below.
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    # The default is invalid on purpose: the validator rejects it, so the token is required
    # while the class still builds without arguments for the type checker.
    case_service_token: SecretStr = SecretStr("")
    # First case number after each reset. Unset means a random start, so a client that
    # hardcodes a reference fails in development rather than on release day
    # (docs/technical-documentation.md §2.2).
    dummy_cases_reference_start: int | None = Field(default=None, ge=1, le=99_000)
    # POST /_test/reset and /_test/outage; disable them for a run that must not be reset.
    dummy_cases_test_controls: bool = True

    @field_validator("case_service_token")
    @classmethod
    def _token_must_be_real(cls, value: SecretStr) -> SecretStr:
        # Fail closed: a missing or placeholder token would let anyone write records.
        token = value.get_secret_value().strip()
        if len(token) < MIN_TOKEN_LENGTH or token.lower() in PLACEHOLDER_TOKENS:
            raise ValueError(
                f"CASE_SERVICE_TOKEN must be a random value of at least {MIN_TOKEN_LENGTH} characters"
            )
        return value
