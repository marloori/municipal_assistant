"""Five-zone context budget, adapted from L7 ch5 (context-budgeting-01..06).

Zones: system instruction, history, retrieved context, user request, output
buffer, plus a safety margin. Instruction and retrieved context are fixed
allocations; history is the flexible zone that absorbs what is left. Impossible
allocations raise instead of silently producing a zero-length history.
"""

from dataclasses import dataclass

from municipal_assistant.config import Settings


@dataclass(frozen=True)
class ContextBudget:
    context_window: int
    output_buffer: int  # equals max_output_tokens sent to the API (L7 ch8)
    system_instruction: int
    retrieved_context: int
    margin: int = 32

    def __post_init__(self) -> None:
        if min(self.context_window, self.output_buffer) <= 0:
            raise ValueError("Context and output limits must be positive")
        if min(self.system_instruction, self.retrieved_context, self.margin) < 0:
            raise ValueError("Zone limits and margin must be non-negative")
        if self.output_buffer + self.margin >= self.context_window:
            raise ValueError("No space remains for input")
        if self.system_instruction + self.retrieved_context > self.available_for_input:
            raise ValueError("Fixed zone allocations exceed the input budget")

    @classmethod
    def from_settings(cls, settings: Settings) -> "ContextBudget":
        return cls(
            context_window=settings.context_window,
            output_buffer=settings.max_output_tokens,
            system_instruction=settings.system_instruction_budget,
            retrieved_context=settings.retrieved_context_budget,
            margin=settings.context_margin,
        )

    @property
    def available_for_input(self) -> int:
        return self.context_window - self.output_buffer - self.margin

    def history_budget(self, user_request_tokens: int) -> int:
        """Tokens left for history once the fixed zones and the request are paid."""
        if user_request_tokens < 0:
            raise ValueError("Token counts must be non-negative")
        remaining = (
            self.available_for_input
            - self.system_instruction
            - self.retrieved_context
            - user_request_tokens
        )
        if remaining < 0:
            raise ContextOverflowError(
                "The request does not fit the input budget; it must be shortened"
            )
        return remaining  # Message framing still has to fit in this remainder.


class ContextOverflowError(ValueError):
    """Mandatory content (instructions or the request) does not fit.

    Instructions and the user request are never truncated (L7 ch5/ch6): the
    request is rejected instead.
    """
