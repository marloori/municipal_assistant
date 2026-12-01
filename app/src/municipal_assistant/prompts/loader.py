"""A prompt and its content-hash version (L2 ch4), as recorded in evaluation runs.

The agent's prompt lives in `agent/prompt.py`; the evaluation joins it with the tool
specs into one `PromptTemplate` (`evaluation/agent/experiments.py`).
"""

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class PromptTemplate:
    name: str
    text: str

    @property
    def version(self) -> str:
        """Content hash, recorded in traces so a quality change maps to a prompt."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:12]
