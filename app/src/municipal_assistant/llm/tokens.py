"""Local token counting before a call (L7 ch4).

The OpenAI family is counted with tiktoken. OpenAI publishes no chat serializer
for the Responses API, so message framing is a configurable per-message overhead.
The result is a pre-flight estimate: the provider's `usage.input_tokens` is the
number to trust, and the chat span records the gap between the two so the
overhead can be calibrated against real calls.
"""

from collections.abc import Sequence
from typing import Literal, Protocol, TypedDict

import tiktoken

Role = Literal["user", "assistant", "developer"]


class InputMessage(TypedDict):
    """One Responses API input message (EasyInputMessage shape)."""

    role: Role
    content: str


class TokenCounter(Protocol):
    def count_text(self, text: str) -> int: ...

    def count_messages(self, messages: Sequence[InputMessage]) -> int: ...


class TiktokenCounter:
    """Token counter for OpenAI-family models served through OpenRouter.

    Note: the routing id (`openai/gpt-5-mini`) is not a tiktoken model name, so
    the encoding is configured explicitly instead of derived from the model.
    `tiktoken.get_encoding` downloads the BPE file on first use and caches it;
    build the counter once at startup, not per request.
    """

    def __init__(
        self,
        encoding: str = "o200k_base",
        message_overhead: int = 4,
        reply_priming: int = 3,
    ) -> None:
        if message_overhead < 0 or reply_priming < 0:
            raise ValueError("Token overheads must be non-negative")
        self._encoding = tiktoken.get_encoding(encoding)
        self.encoding_name = encoding
        self.message_overhead = message_overhead
        self.reply_priming = reply_priming

    def count_text(self, text: str) -> int:
        return len(self._encoding.encode(text, disallowed_special=()))

    def count_messages(self, messages: Sequence[InputMessage]) -> int:
        return self.reply_priming + sum(
            self.message_overhead + self.count_text(m["content"]) for m in messages
        )
