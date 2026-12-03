"""The prompt files (D-038): loading by version, selection from the environment, the
immutability of used files, and one changelog entry per version."""

import re
from pathlib import Path
from typing import Any

import pytest
from agent_fakes import FakeModel, FakeSearcher, answers, says
from municipal_assistant.agent.budget import TurnBudget, instruction_tokens
from municipal_assistant.agent.loop import Agent
from municipal_assistant.agent.policy_search import PolicySearch
from municipal_assistant.agent.prompt import PROMPT_DESCRIPTIONS, PROMPT_ROLES, AgentPrompts
from municipal_assistant.agent.tools import Toolbox
from municipal_assistant.config import Settings
from municipal_assistant.evaluation.prompts_cli import SELECTORS
from municipal_assistant.prompts import loader
from municipal_assistant.prompts.loader import PromptNotFoundError, load_prompt, prompt_versions

AGENT_PROMPTS = ("agent_system", "agent_final_passages", "agent_final_no_passages")
# The letter prompts (D-048): always the highest version, no selector.
LETTER_PROMPTS = (
    "letter_context",
    "letter_explain_resident",
    "letter_explain_staff",
    "letter_final",
)
# The guardrail prompt (D-050): always the highest version, no selector.
GUARDRAIL_PROMPTS = ("guardrail",)

# Content hashes of the prompt files already used (in traces, evaluations, Phoenix). A used
# file never changes: a new text is a new version. Add a version here once it is used.
RELEASED = {
    "agent_system_v3.txt": "1616d18ad6af",
    "agent_final_passages_v3.txt": "17997d2afee6",
    "agent_final_no_passages_v3.txt": "4bfda6dbc316",
    # Measured on 3 Dec (D-048) and committed with the feature.
    "letter_context_v1.txt": "8ae505b562f6",
    "letter_explain_resident_v1.txt": "ae639b495ac4",
    "letter_explain_staff_v1.txt": "06363af237f7",
    "letter_final_v1.txt": "43ba9b4581d9",
    # Measured on 3 Dec (D-050): corpus and planted attacks.
    "guardrail_v1.txt": "1e8e204c1c17",
}


@pytest.fixture
def prompts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A prompt folder of its own, read by the loader: independent of the real one, so
    adding a prompt version to the project never breaks these tests."""
    files = {
        "agent_system_v3.txt": "You are the municipal assistant. " * 40,  # the long one
        "agent_system_v4.txt": "You are a test assistant.",
        "agent_system_v10.txt": "Version ten.",
        "agent_system_vfinal.txt": "Not a version.",
        "agent_final_passages_v3.txt": "Answer as JSON, citing the passages.",
        "agent_final_no_passages_v3.txt": "Answer as JSON, citing nothing.",
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text + "\n", encoding="utf-8")
    monkeypatch.setattr(loader, "PROMPTS_DIR", tmp_path)
    return tmp_path


def settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)


# ---------------------------------------------------------------- loading


def test_versions_sort_by_number_and_the_latest_is_the_default(prompts_dir: Path) -> None:
    assert prompt_versions("agent_system") == ["v3", "v4", "v10"]
    latest = load_prompt("agent_system")
    assert (latest.label, latest.text) == ("v10", "Version ten.")
    assert load_prompt("agent_system", "v4").ref == "agent_system@v4"


def test_a_missing_or_malformed_version_is_an_error(prompts_dir: Path) -> None:
    with pytest.raises(PromptNotFoundError, match="available: v3, v4, v10"):
        load_prompt("agent_system", "v7")
    with pytest.raises(PromptNotFoundError, match="must look like v1"):
        load_prompt("agent_system", "4")
    with pytest.raises(PromptNotFoundError, match="No prompt files"):
        load_prompt("agent_nothing")


def test_the_version_is_the_content_hash_and_the_label_the_file() -> None:
    prompt = load_prompt("agent_system", "v3")
    assert prompt.file_name == "agent_system_v3.txt"
    assert re.fullmatch(r"[0-9a-f]{12}", prompt.version)


# ---------------------------------------------------------------- selection by .env


def test_the_environment_selects_each_prompt(prompts_dir: Path) -> None:
    pinned = AgentPrompts.from_settings(settings(PROMPT_AGENT_SYSTEM="v4"))
    assert pinned.refs() == {
        "agent_system": "v4",
        "agent_final_passages": "v3",
        "agent_final_no_passages": "v3",
    }
    assert pinned.label == "v4-v3-v3"
    # Empty (unset): the highest version on disk.
    assert AgentPrompts.from_settings(settings()).system.label == "v10"
    with pytest.raises(PromptNotFoundError):
        AgentPrompts.from_settings(settings(PROMPT_AGENT_FINAL_PASSAGES="v9"))


def test_the_agent_sends_the_selected_texts(prompts_dir: Path) -> None:
    prompts = AgentPrompts.from_settings(settings(PROMPT_AGENT_SYSTEM="v4"))
    model = FakeModel(says("Hi."), answers("cannot_verify", "I cannot verify."))
    toolbox = Toolbox(PolicySearch(FakeSearcher(), lambda: True), None)
    Agent(model, toolbox, prompts=prompts).run("Hello?", [], role=None)
    assert model.calls[0]["messages"][0] == {
        "role": "system",
        "content": "You are a test assistant.",
    }
    assert model.calls[-1]["messages"][-1]["content"] == prompts.final_no_passages.text


def test_the_budget_counts_the_selected_prompts(prompts_dir: Path) -> None:
    short = AgentPrompts.from_settings(settings(PROMPT_AGENT_SYSTEM="v4"))
    assert instruction_tokens(short) < instruction_tokens(AgentPrompts.load("v3"))
    budget = TurnBudget.from_settings(settings(PROMPT_AGENT_SYSTEM="v4"))
    assert budget.zones.system_instruction == instruction_tokens(short)


def test_span_attributes_carry_labels_and_hashes_not_texts() -> None:
    attributes = AgentPrompts.load("v3", "v3", "v3").attributes("agent.prompt")
    assert attributes["agent.prompt.agent_system"] == "v3"
    assert attributes["agent.prompt.agent_system.hash"] == RELEASED["agent_system_v3.txt"]
    assert all(len(value) <= 12 for value in attributes.values())


# ---------------------------------------------------------------- the folder itself


def test_used_prompt_files_never_change() -> None:
    for file_name, content_hash in RELEASED.items():
        name, label = file_name.removesuffix(".txt").rsplit("_", 1)
        assert load_prompt(name, label).version == content_hash, (
            f"{file_name} was edited after use: restore it, and put the new text in the next "
            "version (prompts/changelog.md)."
        )


def test_every_prompt_version_has_a_changelog_entry() -> None:
    changelog = (loader.PROMPTS_DIR / "changelog.md").read_text(encoding="utf-8")
    entries = set(re.findall(r"^### (\w+ v\d+)$", changelog, flags=re.MULTILINE))
    for name in AGENT_PROMPTS + LETTER_PROMPTS + GUARDRAIL_PROMPTS:
        for label in prompt_versions(name):
            assert f"{name} {label}" in entries, f"prompts/changelog.md: add '### {name} {label}'"


def test_every_agent_prompt_is_described_selectable_and_present() -> None:
    assert set(PROMPT_ROLES) == set(PROMPT_DESCRIPTIONS) == set(SELECTORS) == set(AGENT_PROMPTS)
    for name, selector in SELECTORS.items():
        assert prompt_versions(name), f"no prompt file for {name}"
        assert selector.lower() in Settings.model_fields, f"config.py: add {selector}"


def test_experiment_metadata_records_each_prompt_version(prompts_dir: Path) -> None:
    from municipal_assistant.evaluation.agent.experiments import agent_provenance, tools_version

    prompts = AgentPrompts.from_settings(settings(PROMPT_AGENT_SYSTEM="v4"))
    meta = agent_provenance(settings(LLM_MODEL="qwen3.6"), prompts)
    assert meta["prompt_label"] == "v4-v3-v3"
    assert meta["prompt_agent_system"] == "v4"
    assert meta["prompt_agent_system_hash"] == prompts.system.version
    assert meta["prompt_agent_final_no_passages"] == "v3"
    assert meta["tools_version"] == tools_version() and len(tools_version()) == 12
