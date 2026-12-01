"""Prompt files, one immutable file per version (L2 ch4, L3 ch5).

A prompt is a text file in this folder named `{name}_v{N}.txt`, for example
`agent_system_v3.txt`. A change is a new file with the next number: a file that has been
used is never edited, so every score, trace and Phoenix prompt version keeps pointing to
the text it was made with. `changelog.md` records each version's change and rationale.

`load_prompt(name, version)` reads one version, or the highest when `version` is None
(as in the L3 companion loader). The text is used as written: no placeholders are filled,
so braces need no escaping.

Each loaded prompt carries two versions: its label (`v3`, from the file name) and its
content hash, the one recorded in traces and evaluations, which also catches a file edited
in place.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR = Path(__file__).parent
_VERSION = re.compile(r"v[1-9][0-9]*")


class PromptNotFoundError(FileNotFoundError):
    """No file for this prompt name and version."""


@dataclass(frozen=True)
class PromptTemplate:
    name: str  # e.g. "agent_system"
    text: str
    label: str = ""  # e.g. "v3"; empty for a prompt not loaded from a file

    @property
    def version(self) -> str:
        """Content hash, recorded in traces so a quality change maps to a prompt."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:12]

    @property
    def file_name(self) -> str:
        return f"{self.name}_{self.label}.txt"

    @property
    def ref(self) -> str:
        """`agent_system@v3`: the readable id used in logs, metadata and experiment names."""
        return f"{self.name}@{self.label}"


def prompt_versions(name: str, prompts_dir: Path | None = None) -> list[str]:
    """The labels on disk for `name`, oldest first (`v2` before `v10`)."""
    prompts_dir = prompts_dir or PROMPTS_DIR
    labels = []
    for path in prompts_dir.glob(f"{name}_v*.txt"):
        label = path.stem.removeprefix(f"{name}_")
        if _VERSION.fullmatch(label):  # skips e.g. `agent_system_vfinal.txt`
            labels.append(label)
    return sorted(labels, key=lambda label: int(label[1:]))


def load_prompt(
    name: str, version: str | None = None, prompts_dir: Path | None = None
) -> PromptTemplate:
    """Read `{name}_{version}.txt`; with `version` None (or empty), the highest version."""
    prompts_dir = prompts_dir or PROMPTS_DIR
    if version:
        if not _VERSION.fullmatch(version):
            raise PromptNotFoundError(f"Prompt version must look like v1, v2, ...: {version!r}")
        label = version
    else:
        labels = prompt_versions(name, prompts_dir)
        if not labels:
            raise PromptNotFoundError(f"No prompt files for {name!r} in {prompts_dir}")
        label = labels[-1]
    path = prompts_dir / f"{name}_{label}.txt"
    if not path.is_file():
        available = ", ".join(prompt_versions(name, prompts_dir)) or "none"
        raise PromptNotFoundError(f"Prompt not found: {path.name} (available: {available})")
    return PromptTemplate(name=name, text=path.read_text(encoding="utf-8").strip(), label=label)
