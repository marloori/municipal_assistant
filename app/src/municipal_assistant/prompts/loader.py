"""Prompt templates as versioned text files (L2 ch4)."""

import hashlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).parent


@dataclass(frozen=True)
class PromptTemplate:
    name: str
    text: str

    @property
    def version(self) -> str:
        """Content hash, recorded in traces so a quality change maps to a prompt."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:12]


@cache
def load_prompt(name: str) -> PromptTemplate:
    """Load a prompt template by filename (without extension)."""
    path = PROMPTS_DIR / f"{name}.txt"
    return PromptTemplate(name=name, text=path.read_text(encoding="utf-8").strip())
