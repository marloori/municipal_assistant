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
    return await upload_examples(
        client,
        dataset_name,
        dataset_examples(dataset),
        description=(
            f"Municipal assistant golden set {dataset['dataset_id']} "
            f"(local version {dataset['version']}): {dataset.get('description', '')}"
        ),
    )


async def upload_examples(
    client: AsyncClient,
    dataset_name: str,
    examples: list[dict[str, Any]],
    *,
    description: str,
) -> DatasetSync:
    """Create or update a dataset from ready examples (stable ids: see above)."""
    before = await _latest_dataset_version(client, dataset_name)
    uploaded = await client.datasets.create_dataset(
        name=dataset_name,
        examples=examples,
        dataset_description=description,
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
    identifier: str = PROMPT_IDENTIFIER,
    model_name: str | None = None,
    prompt_description: str = "System prompt of the municipal assistant chatbot.",
    source: str | None = None,
) -> PromptSync:
    """`identifier`, `model_name` and `source` default to the terminal chat's prompt;
    the agent evaluation passes its own (evaluation/agent/experiments.py)."""
    latest = await _latest_prompt_version(client, identifier)
    if latest is not None and latest.metadata.get("content_hash") == prompt.version:
        return PromptSync(identifier, latest.id, created_version=False)
    if not create:
        return PromptSync(identifier, None, created_version=False)
    source = source or f"prompts/{prompt.name}.txt"
    created = await client.prompts.create(
        name=identifier,
        prompt_description=prompt_description,
        version=PromptVersion(
            [{"role": "system", "content": prompt.text}],
            model_name=model_name or settings.model_name,
            model_provider="OPENAI",  # OpenAI-compatible API (OpenRouter, Ollama, vLLM)
            template_format="NONE",
            description=f"{source}, content hash {prompt.version}",
            metadata=_prompt_metadata(prompt, source),
        ),
    )
    return PromptSync(identifier, created.id, created_version=True)


def _prompt_metadata(prompt: PromptTemplate, source: str) -> dict[str, Any]:
    return {"content_hash": prompt.version, "file": source}


async def _latest_prompt_version(
    client: AsyncClient, identifier: str = PROMPT_IDENTIFIER
) -> PromptVersion | None:
    try:
        return await client.prompts.get(prompt_identifier=identifier)
    except Exception:  # no prompt with this identifier yet
        return None
