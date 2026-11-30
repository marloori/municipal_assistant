import pytest
from pydantic import ValidationError

from tests.unit.fakes import make_settings


def test_defaults_follow_the_course_setup() -> None:
    settings = make_settings()
    assert settings.openai_base_url == "https://openrouter.ai/api/v1"
    assert settings.model_name == "openai/gpt-5-mini"
    assert settings.effective_summary_model == settings.model_name
    assert settings.phoenix_collector_endpoint == "http://localhost:6006/v1/traces"


def test_api_key_is_never_rendered() -> None:
    settings = make_settings(OPENAI_API_KEY="sk-or-secret-value")
    assert "sk-or-secret-value" not in repr(settings)
    assert "sk-or-secret-value" not in str(settings.model_dump())
    assert settings.openai_api_key.get_secret_value() == "sk-or-secret-value"


def test_settings_load_without_an_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # The whole app reads Settings: a missing OpenRouter key must not stop the
    # parts that never call it (Ollama, vLLM, ingestion, the database).
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from municipal_assistant.config import Settings

    settings = Settings(_env_file=None)
    assert settings.openai_api_key.get_secret_value() == ""


def test_chat_client_needs_a_key_for_openrouter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from municipal_assistant.config import Settings
    from municipal_assistant.llm.client import LLMClient, LLMConfigurationError

    with pytest.raises(LLMConfigurationError, match="OPENAI_API_KEY"):
        LLMClient(Settings(_env_file=None))


def test_local_endpoints_need_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:11434/v1")  # Ollama
    from municipal_assistant.config import Settings
    from municipal_assistant.llm.client import LLMClient

    LLMClient(Settings(_env_file=None))  # does not raise


def test_environment_overrides_and_empty_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODEL_NAME", "mistralai/ministral-8b-2512")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "")  # empty -> default
    monkeypatch.setenv("CONTEXT_WINDOW", "32000")
    settings = make_settings()
    assert settings.model_name == "mistralai/ministral-8b-2512"
    assert settings.llm_reasoning_effort == "low"
    assert settings.context_window == 32000


def test_api_tracing_is_off_unless_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACE_ENABLED", raising=False)
    assert make_settings().trace_enabled is False
    monkeypatch.setenv(
        "TRACE_ENABLED", "true"
    )  # what `municipal-assistant-serve --trace` sets
    assert make_settings().trace_enabled is True


def test_output_buffer_must_leave_room_for_input() -> None:
    with pytest.raises(ValidationError, match="CONTEXT_WINDOW"):
        make_settings(CONTEXT_WINDOW=1000, MAX_OUTPUT_TOKENS=900, CONTEXT_MARGIN=100)


@pytest.mark.parametrize("ratio", [0, 1, 1.5])
def test_summary_trigger_ratio_is_a_fraction(ratio: float) -> None:
    with pytest.raises(ValidationError):
        make_settings(SUMMARY_TRIGGER_RATIO=ratio)


def test_dotenv_is_found_at_repo_root_from_any_directory(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from municipal_assistant.config import ENV_FILES, REPO_ROOT, Settings

    assert (REPO_ROOT / "CLAUDE.md").exists()  # REPO_ROOT really is the root
    assert ENV_FILES[0] == REPO_ROOT / ".env"

    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=from-file\nMODEL_NAME=file/model\n")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    monkeypatch.chdir(tmp_path)  # cwd .env is the second, overriding entry
    settings = Settings()
    assert settings.openai_api_key.get_secret_value() == "from-file"
    assert settings.model_name == "file/model"
