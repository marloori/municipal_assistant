"""What code a run was made of, so a score change can be traced to its cause.

L7 ch9 / L16: record the code version with every run. The agent evaluation
(`evaluation/agent/experiments.py`) records the prompt, model and settings itself.
"""

import subprocess
from importlib.metadata import PackageNotFoundError, version

from municipal_assistant.config import REPO_ROOT


def code_state() -> dict[str, str | bool | None]:
    """App version and git state (commit, uncommitted changes to tracked files)."""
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
