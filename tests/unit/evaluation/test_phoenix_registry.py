"""Versioned prompt and dataset records in Phoenix, over a fake client (no network)."""

from types import SimpleNamespace
from typing import Any

from municipal_assistant.evaluation import phoenix_registry
from municipal_assistant.evaluation.provenance import code_state
from municipal_assistant.prompts.loader import PromptTemplate

PROMPT = PromptTemplate(name="agent-test", text="You are the municipal assistant.")


async def sync(client: Any, prompt: PromptTemplate, create: bool = True) -> Any:
    return await phoenix_registry.sync_prompt(
        client,
        prompt,
        create=create,
        identifier="municipal-assistant-agent",
        model_name="qwen3.6",
        prompt_description="test prompt",
        source="agent/prompt.py",
    )


class FakePrompts:
    def __init__(self, latest: Any = None) -> None:
        self.latest = latest
        self.created: list[dict[str, Any]] = []

    async def get(self, *, prompt_identifier: str) -> Any:
        if self.latest is None:
            raise RuntimeError("404 prompt not found")
        return self.latest

    async def create(self, **kwargs: Any) -> Any:
        self.created.append(kwargs)
        self.latest = SimpleNamespace(
            id=f"pv-{len(self.created)}", metadata=kwargs["version"].metadata
        )
        return self.latest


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


def fake_client(**resources: Any) -> Any:
    return SimpleNamespace(**resources)


async def test_prompt_version_is_created_once_per_content() -> None:
    prompts = FakePrompts()
    client = fake_client(prompts=prompts)

    first = await sync(client, PROMPT)
    again = await sync(client, PROMPT)
    assert first.created_version and not again.created_version
    assert first.version_id == again.version_id == "pv-1"
    assert len(prompts.created) == 1
    version = prompts.created[0]["version"]
    assert version.metadata == {"content_hash": PROMPT.version, "file": "agent/prompt.py"}

    edited = PromptTemplate(name=PROMPT.name, text=PROMPT.text + "\nExtra rule.")
    changed = await sync(client, edited)
    assert changed.created_version and changed.version_id == "pv-2"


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
