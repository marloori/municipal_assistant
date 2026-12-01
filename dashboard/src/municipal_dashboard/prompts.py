"""The prompt files as the dashboard shows them: versions on disk, the `.env` selection,
and each version's changelog entry (D-038). Read-only: the files are the source of truth."""

import re
from dataclasses import dataclass

from municipal_assistant.agent.prompt import AgentPrompts
from municipal_assistant.config import Settings
from municipal_assistant.prompts import loader
from municipal_assistant.prompts.loader import PromptNotFoundError

from municipal_dashboard.source import PROMPT_NAMES


@dataclass(frozen=True)
class LocalSelection:
    """What `.env` selects on this machine: name -> (label, hash), or the reason it fails."""

    versions: dict[str, tuple[str, str]]
    error: str | None = None


def local_selection(settings: Settings) -> LocalSelection:
    try:
        prompts = AgentPrompts.from_settings(settings)
    except PromptNotFoundError as error:
        return LocalSelection({}, str(error))
    return LocalSelection({p.name: (p.label, p.version) for p in prompts.all()})


def versions_on_disk(name: str) -> list[str]:
    return loader.prompt_versions(name)


def prompt_text(name: str, label: str) -> str | None:
    try:
        return loader.load_prompt(name, label).text
    except PromptNotFoundError:
        return None


def changelog_entry(changelog: str, name: str, label: str) -> str | None:
    """The text under `### <name> <label>` in `prompts/changelog.md`, up to the next heading."""
    match = re.search(
        rf"^### {re.escape(name)} {re.escape(label)}\s*$(.*?)(?=^#{{2,3}} |\Z)",
        changelog,
        flags=re.MULTILINE | re.DOTALL,
    )
    return match.group(1).strip() if match else None


def read_changelog() -> str:
    path = loader.PROMPTS_DIR / "changelog.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def short_versions(versions: dict[str, tuple[str, str]]) -> str:
    """`system v5 · final v4 · no passages v4`."""
    names = {
        "agent_system": "system",
        "agent_final_passages": "final",
        "agent_final_no_passages": "no passages",
    }
    return " · ".join(
        f"{names[name]} {versions[name][0]}" for name in PROMPT_NAMES if name in versions
    )
