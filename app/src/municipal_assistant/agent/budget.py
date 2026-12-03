"""The context budget of one chat turn (D-031), on Lorenzo's zones (`agent/context_budget.py`).

Why: a prompt longer than the model's window is not refused by every server. Ollama cuts
it from the start, which is where the system prompt and its rules are (measured on
29 Nov: this PC's Ollama runs Qwen3.6 with an 8,192-token window). So every model call
must fit, by construction:

| Zone | Size | Kept by |
| --- | --- | --- |
| output buffer | `MAX_OUTPUT_TOKENS` | the window minus it, minus `CONTEXT_MARGIN`, is the input |
| instructions | the system prompt, the tool specs and the final instruction, estimated | fixed |
| retrieved context | `RETRIEVED_CONTEXT_BUDGET`, for every tool result of the turn | `PolicySearch`, `Toolbox` |
| the message | at most 4,000 characters | never cut: a message that cannot fit is refused |
| history | what is left | the oldest messages are dropped first |

Tokens are estimated from characters, not counted with a tokenizer: `tiktoken` downloads
its tables on first use, and the release machine may be offline. 3.0 characters per token
errs on the safe side; the measured ratio on Qwen3.6 through Ollama was 3.18, template
tokens included. A last check before every model call stops the turn ("stopped:context")
rather than send a prompt that could be cut.

`CONTEXT_WINDOW` must be the window the server really uses: Ollama's context length
(`OLLAMA_CONTEXT_LENGTH`, shown by `ollama ps`) or vLLM's `--max-model-len`.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from municipal_assistant.agent.context_budget import ContextBudget, ContextOverflowError
from municipal_assistant.agent.estimate import MESSAGE_OVERHEAD, estimate_messages, estimate_tokens
from municipal_assistant.agent.model import Message
from municipal_assistant.agent.prompt import AgentPrompts
from municipal_assistant.agent.tools import STAFF_TOOLS, tool_specs
from municipal_assistant.config import Settings

__all__ = ["ContextOverflowError", "TurnBudget", "estimate_messages", "estimate_tokens"]


def instruction_tokens(prompts: AgentPrompts | None = None) -> int:
    """The fixed zone: what every turn sends whatever the question (staff tools, the largest).

    `prompts`: the prompt files in use (D-038); None: the highest version of each.
    """
    prompts = prompts or AgentPrompts.load()
    finals = (prompts.final_passages.text, prompts.final_no_passages.text)
    return (
        estimate_tokens(prompts.system.text)
        + estimate_tokens(json.dumps(tool_specs(STAFF_TOOLS)))
        # Phase 2 sends one of the two final instructions (D-033): count the longer.
        + max(estimate_tokens(text) for text in finals)
        + 3 * MESSAGE_OVERHEAD
    )


@dataclass(frozen=True)
class TurnBudget:
    zones: ContextBudget

    @classmethod
    def from_settings(cls, settings: Settings, prompts: AgentPrompts | None = None) -> "TurnBudget":
        """Raises ValueError when the zones cannot fit the window: the app does not start.

        `prompts`: the prompt files in use; None: those the settings select.
        """
        prompts = prompts or AgentPrompts.from_settings(settings)
        try:
            zones = ContextBudget(
                context_window=settings.context_window,
                output_buffer=settings.max_output_tokens,
                system_instruction=instruction_tokens(prompts),
                retrieved_context=settings.retrieved_context_budget,
                margin=settings.context_margin,
            )
        except ValueError as error:
            raise ValueError(
                f"The chat's context budget does not fit CONTEXT_WINDOW={settings.context_window}: "
                f"{error}. Lower RETRIEVED_CONTEXT_BUDGET or MAX_OUTPUT_TOKENS, or raise the "
                "model server's window (D-031)."
            ) from error
        return cls(zones)

    @property
    def input_tokens(self) -> int:
        return self.zones.available_for_input

    @property
    def retrieved_tokens(self) -> int:
        return self.zones.retrieved_context

    def fit_history(
        self, history: list[Message], message: str, counted_as_retrieved: int = 0
    ) -> list[Message]:
        """The newest history that fits beside the message; raises ContextOverflowError if
        the message itself cannot fit.

        Args:
            counted_as_retrieved: Tokens of `message` that the turn already takes from the
                room for retrieved text: an attached letter (D-048). Not counted twice.
        """
        message_tokens = estimate_tokens(message) + MESSAGE_OVERHEAD - counted_as_retrieved
        room = self.zones.history_budget(max(0, message_tokens))
        kept = list(history)
        while kept and estimate_messages(kept) > room:
            step = 2 if len(kept) >= 2 else 1  # the oldest user/assistant pair first
            del kept[:step]
        return kept

    def fits(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None) -> bool:
        return estimate_messages(messages, tools) <= self.input_tokens
