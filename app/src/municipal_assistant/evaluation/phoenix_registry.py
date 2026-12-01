"""Versioned dataset and prompt records in Phoenix.

Both syncs are idempotent, so they can run on every evaluation:

- Dataset: uploaded with stable example ids (`case_id`). Phoenix diffs the
  upload against its latest version by id and content: unchanged cases are
  carried over, edited ones patched, removed ones deleted, new ones added, and
  a new dataset version is created only when something changed.
- Prompts (D-038): each prompt file name is one prompt in Phoenix's Prompts section
  (`agent_system` -> `municipal-assistant-agent-system`), and each file version is one
  Phoenix prompt version, tagged with its label (`v3`). A version already stored under
  its tag is reused; one whose stored content differs was edited in place, which breaks
  the history, so the sync refuses it (`PromptEditedError`).
"""

from dataclasses import dataclass
from typing import Any, Literal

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


class PromptEditedError(RuntimeError):
    """A prompt file differs from the version already stored in Phoenix under its label."""


def phoenix_prompt_identifier(name: str) -> str:
    """`agent_system` -> `municipal-assistant-agent-system` (Phoenix identifiers use `-`)."""
    return "municipal-assistant-" + name.replace("_", "-")


async def sync_prompt(
    client: AsyncClient,
    prompt: PromptTemplate,
    *,
    create: bool = True,
    model_name: str,
    prompt_description: str,
    role: Literal["system", "user"] = "system",
) -> PromptSync:
    """Store one prompt file version in Phoenix, tagged with its label, unless already there.

    `create=False` (a dry run) looks the version up but stores nothing. `role` is the
    message role the text is sent with (the agent's final instructions are user messages).
    """
    identifier = phoenix_prompt_identifier(prompt.name)
    stored = await _tagged_prompt_version(client, identifier, prompt.label)
    if stored is not None:
        if (stored.metadata or {}).get("content_hash") != prompt.version:
            raise PromptEditedError(
                f"{prompt.file_name} differs from the version stored in Phoenix as "
                f"{identifier}:{prompt.label} (hash {(stored.metadata or {}).get('content_hash')}, "
                f"now {prompt.version}). A used prompt file must not change: restore it, "
                f"and put the new text in the next version."
            )
        return PromptSync(identifier, stored.id, created_version=False)
    if not create:
        return PromptSync(identifier, None, created_version=False)
    created = await client.prompts.create(
        name=identifier,
        prompt_description=prompt_description,
        version=PromptVersion(
            [{"role": role, "content": prompt.text}],
            model_name=model_name,
            model_provider="OPENAI",  # OpenAI-compatible API (OpenRouter, Ollama, vLLM)
            template_format="NONE",
            description=f"{prompt.file_name}, content hash {prompt.version}",
            metadata=_prompt_metadata(prompt),
        ),
    )
    if created.id is None:
        raise RuntimeError(f"Phoenix stored {prompt.ref} without returning its version id")
    await client.prompts.tags.create(
        prompt_version_id=created.id,
        name=prompt.label,
        description=f"prompts/{prompt.file_name}",
    )
    return PromptSync(identifier, created.id, created_version=True)


def _prompt_metadata(prompt: PromptTemplate) -> dict[str, Any]:
    return {
        "content_hash": prompt.version,
        "file": f"prompts/{prompt.file_name}",
        "label": prompt.label,
    }


async def _tagged_prompt_version(
    client: AsyncClient, identifier: str, tag: str
) -> PromptVersion | None:
    try:
        return await client.prompts.get(prompt_identifier=identifier, tag=tag)
    except ValueError:  # the client's 404: no such prompt, or no version with this tag
        return None
