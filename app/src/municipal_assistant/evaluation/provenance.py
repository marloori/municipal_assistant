"""What a run was made of, so a score change can be traced to its cause.

L7 ch9 / L16: record prompt version, model, decoding settings and code version
with every run. The dataset version is recorded by the caller. The prompt
version is the content hash of the template file, the same value the chat
traces carry as `chat.prompt.version`.
"""

import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version

from municipal_assistant.config import REPO_ROOT, Settings
from municipal_assistant.prompts.loader import PromptTemplate


@dataclass(frozen=True)
class RunProvenance:
    prompt_name: str
    prompt_version: str
    model: str
    reasoning_effort: str
    max_output_tokens: int
    app_version: str | None
    git_commit: str | None
    git_dirty: bool | None  # uncommitted changes to tracked files
    started_at: str  # ISO 8601, UTC

    @property
    def prompt_label(self) -> str:
        return f"{self.prompt_name}@{self.prompt_version}"

    def as_metadata(self) -> dict[str, str | int | bool | None]:
        return asdict(self)


def collect_provenance(settings: Settings, prompt: PromptTemplate) -> RunProvenance:
    commit, dirty = _git_state()
    return RunProvenance(
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        model=settings.model_name,
        reasoning_effort=settings.llm_reasoning_effort,
        max_output_tokens=settings.max_output_tokens,
        app_version=_app_version(),
        git_commit=commit,
        git_dirty=dirty,
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )


def code_state() -> dict[str, str | bool | None]:
    """App version and git state, for runs whose provenance is not a `RunProvenance`."""
    commit, dirty = _git_state()
    return {"app_version": _app_version(), "git_commit": commit, "git_dirty": dirty}


def _app_version() -> str | None:
    try:
        return version("municipal-assistant")
    except PackageNotFoundError:
        return None


def _git_state() -> tuple[str | None, bool | None]:
    def git(*args: str) -> str | None:
        try:
            # Fixed git subcommands, no user input: the subprocess warnings do not apply.
            done = subprocess.run(  # noqa: S603
                ["git", "-C", str(REPO_ROOT), *args],  # noqa: S607
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip()

    commit = git("rev-parse", "HEAD")
    if commit is None:
        return None, None
    status = git("status", "--porcelain", "--untracked-files=no")
    return commit, (bool(status) if status is not None else None)
