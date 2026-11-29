"""Token estimates from characters (D-031): no tokenizer, no download, no dependency.

`tiktoken` downloads its tables on first use, and the release machine may be offline. A
character ratio is enough to keep a prompt inside a window when it errs on the safe side:
3.0 characters per token against 3.18 measured on Qwen3.6 through Ollama (29 Nov), chat
template tokens included.
"""

import json
import math
from collections.abc import Sequence
from typing import Any

CHARS_PER_TOKEN = 3.0
MESSAGE_OVERHEAD = 4  # role and framing tokens per message, as in L7 ch5


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def estimate_messages(
    messages: Sequence[dict[str, Any]], tools: list[dict[str, Any]] | None = None
) -> int:
    """Estimated prompt tokens of a model call: messages, tool calls and tool specs."""
    total = sum(
        MESSAGE_OVERHEAD
        + estimate_tokens(str(m.get("content") or ""))
        + (estimate_tokens(json.dumps(m["tool_calls"])) if m.get("tool_calls") else 0)
        for m in messages
    )
    return total + (estimate_tokens(json.dumps(tools)) if tools else 0)
