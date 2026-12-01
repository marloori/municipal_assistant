"""Versioned dataset and prompt records in Phoenix.

Both syncs are idempotent, so they can run on every evaluation:

- Dataset: uploaded with stable example ids (`case_id`). Phoenix diffs the
  upload against its latest version by id and content: unchanged cases are
  carried over, edited ones patched, removed ones deleted, new ones added, and
  a new dataset version is created only when something changed.
- Prompt: the agent's prompt is stored in Phoenix's prompt hub. A new
  prompt version is created only when the template's content hash differs
  from the latest stored version.
"""

from dataclasses import dataclass
from typing import Any

from phoenix.client import AsyncClient
from phoenix.client.types import PromptVersion

from municipal_assistant.prompts.loader import PromptTemplate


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
    *,
    create: bool = True,
    identifier: str,
    model_name: str,
    prompt_description: str,
    source: str,
) -> PromptSync:
    """Store `prompt` under `identifier`, unless its content hash is already the latest."""
    latest = await _latest_prompt_version(client, identifier)
    if latest is not None and latest.metadata.get("content_hash") == prompt.version:
        return PromptSync(identifier, latest.id, created_version=False)
    if not create:
        return PromptSync(identifier, None, created_version=False)
    created = await client.prompts.create(
        name=identifier,
        prompt_description=prompt_description,
        version=PromptVersion(
            [{"role": "system", "content": prompt.text}],
            model_name=model_name,
            model_provider="OPENAI",  # OpenAI-compatible API (OpenRouter, Ollama, vLLM)
            template_format="NONE",
            description=f"{source}, content hash {prompt.version}",
            metadata=_prompt_metadata(prompt, source),
        ),
    )
    return PromptSync(identifier, created.id, created_version=True)


def _prompt_metadata(prompt: PromptTemplate, source: str) -> dict[str, Any]:
    return {"content_hash": prompt.version, "file": source}


async def _latest_prompt_version(client: AsyncClient, identifier: str) -> PromptVersion | None:
    try:
        return await client.prompts.get(prompt_identifier=identifier)
    except Exception:  # no prompt with this identifier yet
        return None
