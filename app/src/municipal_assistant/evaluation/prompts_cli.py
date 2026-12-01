"""The agent's prompt files and their versions in Phoenix (D-038).

    uv run municipal-assistant-prompts list           # files on disk, and the ones in use
    uv run municipal-assistant-prompts sync           # store the versions in use in Phoenix
    uv run municipal-assistant-prompts sync --all     # store every version on disk
    uv run municipal-assistant-prompts sync --dry-run # check only: what would be stored

`sync` is idempotent: a version already in Phoenix (same tag, same content) is kept. A file
that differs from the version stored under its label was edited after use: the command
stops with an error instead of rewriting the history. Every `municipal-assistant-agent-eval
run` also syncs the versions it uses, so a measured prompt is always in Phoenix.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from pydantic import ValidationError

from municipal_assistant.agent.prompt import PROMPT_DESCRIPTIONS, PROMPT_ROLES, AgentPrompts
from municipal_assistant.config import Settings, get_settings
from municipal_assistant.prompts.loader import (
    PromptNotFoundError,
    PromptTemplate,
    load_prompt,
    prompt_versions,
)

# The environment variable that selects each prompt's version (config.py).
SELECTORS = {
    "agent_system": "PROMPT_AGENT_SYSTEM",
    "agent_final_passages": "PROMPT_AGENT_FINAL_PASSAGES",
    "agent_final_no_passages": "PROMPT_AGENT_FINAL_NO_PASSAGES",
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="municipal-assistant-prompts",
        description="The agent's prompt files: list them, store their versions in Phoenix.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="Versions on disk, and the ones .env selects")
    sync = commands.add_parser("sync", help="Store prompt versions in Phoenix's Prompts")
    sync.add_argument("--all", action="store_true", help="Every version on disk, oldest first")
    sync.add_argument("--dry-run", action="store_true", help="Check, store nothing")
    return parser


def _list(settings: Settings) -> int:
    in_use = AgentPrompts.from_settings(settings)
    for prompt in in_use.all():
        selector = SELECTORS[prompt.name]
        chosen = getattr(settings, selector.lower()) or "latest"
        print(f"{prompt.name}  ({selector}={chosen})")
        for label in prompt_versions(prompt.name):
            version = load_prompt(prompt.name, label)
            marker = "*" if label == prompt.label else " "
            print(f"  {marker} {label}  hash {version.version}  {len(version.text)} chars")
    print("* in use")
    return 0


async def _sync(settings: Settings, every_version: bool, dry_run: bool) -> int:
    from phoenix.client import AsyncClient  # dev dependency: not in the app image

    from municipal_assistant.evaluation.phoenix_registry import PromptEditedError, sync_prompt

    if every_version:
        prompts: list[PromptTemplate] = [
            load_prompt(name, label) for name in SELECTORS for label in prompt_versions(name)
        ]
    else:
        prompts = AgentPrompts.from_settings(settings).all()
    client = AsyncClient(base_url=settings.phoenix_base_url)
    failed = 0
    for prompt in prompts:
        try:
            result = await sync_prompt(
                client,
                prompt,
                create=not dry_run,
                model_name=settings.llm_model,
                prompt_description=PROMPT_DESCRIPTIONS[prompt.name],
                role=PROMPT_ROLES[prompt.name],
            )
        except PromptEditedError as error:
            print(f"  ERROR {prompt.ref}: {error}", file=sys.stderr)
            failed += 1
            continue
        if result.created_version:
            state = f"stored, version {result.version_id}"
        elif result.version_id:
            state = f"already stored, version {result.version_id}"
        else:
            state = "not stored yet (dry run)"
        print(f"  {prompt.ref}  hash {prompt.version}: {state}")
    print(f"Phoenix: {settings.phoenix_base_url.rstrip('/')}/prompts")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = get_settings()
        if args.command == "list":
            return _list(settings)
        return asyncio.run(_sync(settings, args.all, args.dry_run))
    except PromptNotFoundError as error:
        print(f"Error [prompt file]: {error}", file=sys.stderr)
        return 2
    except ValidationError as error:
        print(f"Error [configuration]: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
