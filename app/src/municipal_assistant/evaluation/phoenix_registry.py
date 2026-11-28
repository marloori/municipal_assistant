"""Versioned dataset and prompt records in Phoenix.

Both syncs are idempotent, so they can run on every evaluation:

- Dataset: uploaded with stable example ids (`case_id`). Phoenix diffs the
  upload against its latest version by id and content: unchanged cases are
  carried over, edited ones patched, removed ones deleted, new ones added, and
  a new dataset version is created only when something changed.
- Prompt: the chat system prompt is stored in Phoenix's prompt hub. A new
  prompt version is created only when the template's content hash differs
  from the latest stored version.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from phoenix.client import AsyncClient
from phoenix.client.types import PromptVersion

from municipal_assistant.config import Settings
from municipal_assistant.evaluation.dataset import (
    DEFAULT_DATASET_PATH,
    dataset_examples,
    load_dataset,
)
from municipal_assistant.prompts.loader import PromptTemplate

PROMPT_IDENTIFIER = "municipal-assistant-chat-system"


@dataclass(frozen=True)
class DatasetSync:
    name: str
    dataset_id: str
    version_id: str
    examples: int
    created_version: bool  # False: content identical to the latest version


@dataclass(frozen=True)
class PromptSync:
    identifier: str
    version_id: str | None  # None only when not created (dry run, absent)
    created_version: bool


async def upload_dataset(
    client: AsyncClient,
    dataset_name: str,
    dataset_path: Path = DEFAULT_DATASET_PATH,
) -> DatasetSync:
    dataset = load_dataset(dataset_path)
    examples = dataset_examples(dataset)
    before = await _latest_dataset_version(client, dataset_name)
    uploaded = await client.datasets.create_dataset(
        name=dataset_name,
        examples=examples,
        dataset_description=(
            f"Municipal assistant golden set {dataset['dataset_id']} "
            f"(local version {dataset['version']}): {dataset.get('description', '')}"
        ),
    )
    return DatasetSync(
        name=dataset_name,
        dataset_id=uploaded.id,
        version_id=uploaded.version_id,
        examples=len(examples),
        created_version=uploaded.version_id != before,
    )


async def _latest_dataset_version(client: AsyncClient, name: str) -> str | None:
    try:
        versions = await client.datasets.get_dataset_versions(dataset=name, limit=1)
    except Exception:  # the dataset does not exist yet
        return None
    return str(versions[0]["version_id"]) if versions else None


async def sync_prompt(
    client: AsyncClient,
    prompt: PromptTemplate,
    settings: Settings,
    *,
    create: bool = True,
) -> PromptSync:
    latest = await _latest_prompt_version(client)
    if latest is not None and latest.metadata.get("content_hash") == prompt.version:
        return PromptSync(PROMPT_IDENTIFIER, latest.id, created_version=False)
    if not create:
        return PromptSync(PROMPT_IDENTIFIER, None, created_version=False)
    created = await client.prompts.create(
        name=PROMPT_IDENTIFIER,
        prompt_description="System prompt of the municipal assistant chatbot.",
        version=PromptVersion(
            [{"role": "system", "content": prompt.text}],
            model_name=settings.model_name,
            model_provider="OPENAI",  # OpenAI-compatible API, served via OpenRouter
            template_format="NONE",
            description=f"{prompt.name}.txt, content hash {prompt.version}",
            metadata=_prompt_metadata(prompt),
        ),
    )
    return PromptSync(PROMPT_IDENTIFIER, created.id, created_version=True)


def _prompt_metadata(prompt: PromptTemplate) -> dict[str, Any]:
    return {"content_hash": prompt.version, "file": f"prompts/{prompt.name}.txt"}


async def _latest_prompt_version(client: AsyncClient) -> PromptVersion | None:
    try:
        return await client.prompts.get(prompt_identifier=PROMPT_IDENTIFIER)
    except Exception:  # no prompt with this identifier yet
        return None
