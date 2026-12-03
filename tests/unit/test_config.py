"""The settings module: defaults, environment overrides, secrets, where `.env` is read."""

from typing import Any

import pytest
from municipal_assistant.config import ENV_FILES, REPO_ROOT, Settings
from pydantic import ValidationError


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_tracing_defaults_point_at_a_local_phoenix() -> None:
    settings = make_settings()
    assert settings.phoenix_collector_endpoint == "http://localhost:6006/v1/traces"
    assert settings.phoenix_base_url == "http://localhost:6006"


def test_secrets_are_never_rendered() -> None:
    settings = make_settings(llm_api_key="sk-secret-value")
    assert "sk-secret-value" not in repr(settings)
    assert "sk-secret-value" not in str(settings.model_dump())
    assert settings.llm_api_key.get_secret_value() == "sk-secret-value"


def test_environment_overrides_and_empty_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:35b")
    monkeypatch.setenv("CONTEXT_MARGIN", "")  # empty -> default
    monkeypatch.setenv("CONTEXT_WINDOW", "32000")
    settings = make_settings()
    assert settings.llm_model == "qwen3.6:35b"
    assert settings.context_margin == 256
    assert settings.context_window == 32000


def test_api_tracing_is_off_unless_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACE_ENABLED", raising=False)
    assert make_settings().trace_enabled is False
    monkeypatch.setenv("TRACE_ENABLED", "true")  # what `municipal-assistant-serve --trace` sets
    assert make_settings().trace_enabled is True


def test_phase_2_history_is_on_unless_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHAT_PHASE2_HISTORY", raising=False)
    assert make_settings().chat_phase2_history is True
    monkeypatch.setenv("CHAT_PHASE2_HISTORY", "false")  # D-049
    assert make_settings().chat_phase2_history is False


def test_output_buffer_must_leave_room_for_input() -> None:
    with pytest.raises(ValidationError, match="CONTEXT_WINDOW"):
        make_settings(CONTEXT_WINDOW=1000, MAX_OUTPUT_TOKENS=900, CONTEXT_MARGIN=100)


def test_dotenv_is_found_at_repo_root_from_any_directory(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (REPO_ROOT / "uv.lock").exists()  # REPO_ROOT really is the root (the workspace lock)
    assert ENV_FILES[0] == REPO_ROOT / ".env"

    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=from-file\nLLM_MODEL=file/model\n")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.chdir(tmp_path)  # cwd .env is the second, overriding entry
    settings = Settings()
    assert settings.llm_api_key.get_secret_value() == "from-file"
    assert settings.llm_model == "file/model"
