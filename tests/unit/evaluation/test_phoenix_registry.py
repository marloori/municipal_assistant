"""Versioned prompt and dataset records in Phoenix, over a fake client (no network)."""

from types import SimpleNamespace
from typing import Any

import pytest
from municipal_assistant.evaluation import phoenix_registry
from municipal_assistant.evaluation.provenance import code_state
from municipal_assistant.prompts.loader import PromptTemplate

PROMPT = PromptTemplate(name="agent_system", text="You are the municipal assistant.", label="v3")


async def sync(client: Any, prompt: PromptTemplate, create: bool = True) -> Any:
    return await phoenix_registry.sync_prompt(
        client,
        prompt,
        create=create,
        model_name="qwen3.6",
        prompt_description="test prompt",
    )


class FakeTags:
    def __init__(self, prompts: "FakePrompts") -> None:
        self._prompts = prompts

    async def create(self, *, prompt_version_id: str, name: str, description: str = "") -> None:
        self._prompts.tags[name] = prompt_version_id


class FakePrompts:
    """Phoenix's prompt hub: versions by id, tags pointing at versions."""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.versions: dict[str, Any] = {}
        self.tags: dict[str, str] = {}

    @property
    def tags_api(self) -> FakeTags:
        return FakeTags(self)

    async def get(self, *, prompt_identifier: str, tag: str | None = None) -> Any:
        if tag not in self.tags:
            raise ValueError(f"Prompt not found: {prompt_identifier}")
        return self.versions[self.tags[tag]]

    async def create(self, **kwargs: Any) -> Any:
        self.created.append(kwargs)
        version = SimpleNamespace(id=f"pv-{len(self.created)}", metadata=kwargs["version"].metadata)
        self.versions[version.id] = version
        return version


def fake_client(**resources: Any) -> Any:
    if "prompts" in resources:
        prompts = resources["prompts"]
        resources["prompts"] = SimpleNamespace(
            get=prompts.get, create=prompts.create, tags=prompts.tags_api
        )
    return SimpleNamespace(**resources)


class FakeDatasets:
    def __init__(self) -> None:
        self.versions: list[str] = []
        self.uploads: list[dict[str, Any]] = []
        self.content: Any = None

    async def get_dataset_versions(self, *, dataset: str, limit: int) -> list[dict]:
        if not self.versions:
            raise RuntimeError("404 dataset not found")
        return [{"version_id": self.versions[-1]}]

    async def create_dataset(self, **kwargs: Any) -> Any:
        self.uploads.append(kwargs)
        if kwargs["examples"] != self.content:  # server-side diff, simplified
            self.content = kwargs["examples"]
            self.versions.append(f"dv-{len(self.versions) + 1}")
        return SimpleNamespace(id="ds-1", version_id=self.versions[-1])


async def test_a_prompt_version_is_stored_once_and_tagged_with_its_label() -> None:
    prompts = FakePrompts()
    client = fake_client(prompts=prompts)

    first = await sync(client, PROMPT)
    again = await sync(client, PROMPT)
    assert first.identifier == "municipal-assistant-agent-system"
    assert first.created_version and not again.created_version
    assert first.version_id == again.version_id == "pv-1"
    assert prompts.tags == {"v3": "pv-1"}
    version = prompts.created[0]["version"]
    assert version.metadata == {
        "content_hash": PROMPT.version,
        "file": "prompts/agent_system_v3.txt",
        "label": "v3",
    }

    newer = PromptTemplate(name=PROMPT.name, text=PROMPT.text + "\nExtra rule.", label="v4")
    changed = await sync(client, newer)
    assert changed.created_version and changed.version_id == "pv-2"
    # Going back to v3 reuses its stored version: no duplicate.
    back = await sync(client, PROMPT)
    assert not back.created_version and back.version_id == "pv-1"


async def test_a_file_edited_after_it_was_stored_is_refused() -> None:
    client = fake_client(prompts=FakePrompts())
    await sync(client, PROMPT)
    edited = PromptTemplate(name=PROMPT.name, text=PROMPT.text + " Edited.", label="v3")
    with pytest.raises(phoenix_registry.PromptEditedError, match="agent_system_v3.txt"):
        await sync(client, edited)


async def test_dry_run_never_creates_a_prompt_version() -> None:
    prompts = FakePrompts()
    result = await sync(fake_client(prompts=prompts), PROMPT, create=False)
    assert result.version_id is None and prompts.created == []


async def test_dataset_upload_versions_only_real_changes() -> None:
    datasets = FakeDatasets()
    client = fake_client(datasets=datasets)
    examples = [{"id": "case-001", "input": {"q": "a"}}, {"id": "case-002", "input": {"q": "b"}}]

    first = await phoenix_registry.upload_examples(client, "golden", examples, description="v1")
    again = await phoenix_registry.upload_examples(client, "golden", examples, description="v1")
    assert first.created_version and not again.created_version
    assert first.version_id == again.version_id == "dv-1"
    assert first.examples == 2

    edited = [examples[0], {"id": "case-002", "input": {"q": "changed"}}]
    changed = await phoenix_registry.upload_examples(client, "golden", edited, description="v2")
    assert changed.created_version and changed.version_id == "dv-2"
    assert datasets.uploads[-1]["dataset_description"] == "v2"


def test_code_state_records_the_git_commit() -> None:
    state = code_state()
    assert set(state) == {"app_version", "git_commit", "git_dirty"}
    assert state["git_commit"] is None or len(str(state["git_commit"])) == 40
