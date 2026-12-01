"""The agent's static instructions (D-028; course L22 ch. 4–5), read from prompt files (D-038).

The texts live in `prompts/` as one immutable file per version (`prompts/loader.py`):

| Prompt | Sent | Selected by |
| --- | --- | --- |
| `agent_system` | first, as the system message of every model call | `PROMPT_AGENT_SYSTEM` |
| `agent_final_passages` | last, in phase 2, when this turn received passages | `PROMPT_AGENT_FINAL_PASSAGES` |
| `agent_final_no_passages` | last, in phase 2, when it received none | `PROMPT_AGENT_FINAL_NO_PASSAGES` |

An empty variable selects the highest version on disk. Nothing in these texts depends on
the user, a document, a case or a tool result. Retrieved text and case records reach the
model only as tool results, wrapped and marked as untrusted data.

The rules encode what D-022 measured: tool choice, "an inspection is not a completed
repair", "unavailable is not missing", no invented details in a proposal, and the three
answer statuses, with "I cannot verify" kept out of a full answer (SM-01). Phase 2 ends
with one of the two final instructions, chosen by code: without passages, the model looked
for them in the history and repeated an earlier policy answer (D-033). The history of each
version is in `prompts/changelog.md`.
"""

from dataclasses import dataclass, fields
from typing import Literal

from municipal_assistant.config import Settings
from municipal_assistant.prompts.loader import PromptTemplate, load_prompt

# What each prompt file is, and the role it is sent with (for Phoenix's Prompts section).
PROMPT_ROLES: dict[str, Literal["system", "user"]] = {
    "agent_system": "system",
    "agent_final_passages": "user",
    "agent_final_no_passages": "user",
}
PROMPT_DESCRIPTIONS = {
    "agent_system": "The chat agent's system prompt (POST /chat): its rules for every turn.",
    "agent_final_passages": (
        "The chat agent's last instruction when the turn received passages: "
        "answer as strict JSON, citing them."
    ),
    "agent_final_no_passages": (
        "The chat agent's last instruction when the turn received no passages: "
        "answer as strict JSON from the other tool results, citing nothing."
    ),
}


@dataclass(frozen=True)
class AgentPrompts:
    system: PromptTemplate
    final_passages: PromptTemplate
    final_no_passages: PromptTemplate

    @classmethod
    def load(
        cls,
        system: str | None = None,
        final_passages: str | None = None,
        final_no_passages: str | None = None,
    ) -> "AgentPrompts":
        """Each argument is a version (`v3`); None or empty: the highest on disk."""
        return cls(
            system=load_prompt("agent_system", system),
            final_passages=load_prompt("agent_final_passages", final_passages),
            final_no_passages=load_prompt("agent_final_no_passages", final_no_passages),
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "AgentPrompts":
        """The versions named in the environment. Raises if a named file does not exist,
        so a typo stops the app at start-up instead of serving another prompt."""
        return cls.load(
            settings.prompt_agent_system,
            settings.prompt_agent_final_passages,
            settings.prompt_agent_final_no_passages,
        )

    def all(self) -> list[PromptTemplate]:
        return [getattr(self, f.name) for f in fields(self)]

    def final_instruction(self, with_passages: bool) -> str:
        return (self.final_passages if with_passages else self.final_no_passages).text

    @property
    def label(self) -> str:
        """`v3`, or `v4-v3-v3` (system, final with passages, without) when they differ."""
        labels = [p.label for p in self.all()]
        return labels[0] if len(set(labels)) == 1 else "-".join(labels)

    def refs(self) -> dict[str, str]:
        """`{"agent_system": "v3", ...}`: for audit records and experiment metadata."""
        return {p.name: p.label for p in self.all()}

    def attributes(self, prefix: str) -> dict[str, str]:
        """Label and content hash of each prompt, as span attributes (no prompt text)."""
        attributes: dict[str, str] = {}
        for prompt in self.all():
            attributes[f"{prefix}.{prompt.name}"] = prompt.label
            attributes[f"{prefix}.{prompt.name}.hash"] = prompt.version
        return attributes
