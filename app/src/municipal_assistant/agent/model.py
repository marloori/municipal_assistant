"""The smallest model interface the agent needs: one Chat Completions call (D-028).

Chat Completions with function tools is served the same way by Ollama, OpenRouter and
vLLM (D-022), so the agent depends only on this protocol. The adapter for a real
endpoint comes in Step 6f; tests use a scripted fake.

The adapter owns the transport: timeouts, and retries of transient failures (a model
call writes nothing, so it may be retried; D-022 asks for `max_retries=0` in the SDK
when retries are our own).
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Message = dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # the raw JSON text the model produced; validated by the toolbox


@dataclass(frozen=True)
class ModelTurn:
    """One model answer: text, tool calls, or both, and why it stopped."""

    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"  # "stop", "tool_calls", "length", ...
    usage: dict[str, int] = field(default_factory=dict)


class ModelError(Exception):
    """The model endpoint failed; `kind` says how (for the reply and the audit)."""

    def __init__(self, kind: Literal["timeout", "unavailable", "invalid"], message: str) -> None:
        super().__init__(message)
        self.kind = kind


class ChatModel(Protocol):
    def complete(
        self,
        messages: list[Message],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        timeout_s: float,
    ) -> ModelTurn:
        """One call. Raises ModelError; never retries a write (it makes none)."""
        ...


def assistant_message(turn: ModelTurn) -> Message:
    """The assistant message to append to the conversation after `turn`."""
    message: Message = {"role": "assistant", "content": turn.content}
    if turn.tool_calls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in turn.tool_calls
        ]
    return message


def tool_message(call: ToolCall, content: str) -> Message:
    return {"role": "tool", "tool_call_id": call.id, "content": content}
