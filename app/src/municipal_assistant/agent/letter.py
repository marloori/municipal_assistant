"""A letter attached to a chat (D-048): its prompts, its wrapper and its share of the context.

"Explain my letter" (residents) and "Explain a letter" (help desk, administrators) attach
the text of one letter to the chat. From then on, every turn of that chat shows the model
the letter, so the person can ask about it. The letter stays only in the chat's memory.

How the model sees it, on each turn:
- the current message becomes `letter_context` (a fixed preamble), the letter wrapped in
  `<letter>` tags and escaped like a passage, then the person's own message;
- phase 2 adds `letter_final` (fixed) after the usual final instruction.

The history keeps only the person's message, never the letter, so the letter is shown
once per call, at the end, where it cannot push the system prompt out of the window. A
chat without a letter sends exactly what it sent before D-048.

Room: the letter takes `LETTER_SHARE` of the turn's room for retrieved text
(`RETRIEVED_CONTEXT_BUDGET`, D-031), and the policy search gets the rest. The budget is
counted once: `TurnBudget.fit_history` is told that these tokens are already in that zone.

All four texts are prompt files (D-038) and none depends on the person or the letter.
"""

from dataclasses import dataclass
from typing import Literal

from municipal_assistant.agent.citations import escape_data
from municipal_assistant.agent.estimate import CHARS_PER_TOKEN, estimate_tokens
from municipal_assistant.ingestion.letter import Letter
from municipal_assistant.prompts.loader import PromptTemplate, load_prompt

# The letter's share of the room for retrieved text; the policy search keeps the rest.
LETTER_SHARE = 0.6
# Appended by code to a reply that rests on the letter alone (no citation, no case record).
LETTER_ONLY_NOTE = "This answer comes from the letter only: no policy document was cited."

Audience = Literal["resident", "staff"]


@dataclass(frozen=True)
class LetterPrompts:
    context: PromptTemplate
    explain_resident: PromptTemplate
    explain_staff: PromptTemplate
    final: PromptTemplate

    @classmethod
    def load(cls) -> "LetterPrompts":
        """The highest version of each letter prompt on disk."""
        return cls(
            context=load_prompt("letter_context"),
            explain_resident=load_prompt("letter_explain_resident"),
            explain_staff=load_prompt("letter_explain_staff"),
            final=load_prompt("letter_final"),
        )

    def explain_request(self, audience: Audience) -> str:
        """The fixed message of the "explain" turn, in the words of who asks."""
        return (self.explain_resident if audience == "resident" else self.explain_staff).text

    def refs(self) -> dict[str, str]:
        return {
            p.name: p.label
            for p in (self.context, self.explain_resident, self.explain_staff, self.final)
        }


def audience_for(role: str | None) -> Audience:
    """Residents get the resident's wording; staff and administrators the staff's."""
    return "resident" if role == "citizen" else "staff"


def letter_message(prompts: LetterPrompts, letter: Letter, message: str) -> str:
    """The current message as the model sees it when a letter is attached."""
    return (
        f"{prompts.context.text}\n"
        f'<letter pages="{letter.pages}">\n{escape_data(letter.text)}\n</letter>\n\n'
        f"{message}"
    )


def fixed_overhead_tokens(prompts: LetterPrompts) -> int:
    """Tokens a letter turn adds besides the letter text: the preamble, tags, final note."""
    return estimate_tokens(prompts.context.text) + estimate_tokens(prompts.final.text) + 20


def letter_room_chars(retrieved_tokens: int, prompts: LetterPrompts) -> int:
    """The most letter text (characters, escaped) that one turn can carry.

    `retrieved_tokens`: the turn's room for retrieved text (D-031).
    """
    tokens = int(retrieved_tokens * LETTER_SHARE) - fixed_overhead_tokens(prompts)
    return max(0, int(tokens * CHARS_PER_TOKEN))


def letter_tokens(prompts: LetterPrompts, letter: Letter) -> int:
    """What a letter costs a turn, out of the room for retrieved text."""
    return estimate_tokens(escape_data(letter.text)) + fixed_overhead_tokens(prompts)
