"""Unit-test doubles. No network: the OpenAI SDK talks to an httpx MockTransport,
so the real request serialisation and response parsing are exercised."""

import json
from collections.abc import Callable, Sequence
from typing import Any

import httpx2 as httpx  # the transport openai>=3 is built on (as in L19)
from openai import AsyncOpenAI

from municipal_assistant.assistant_output import EXTRACTION_FIELDS
from municipal_assistant.config import Settings
from municipal_assistant.llm.tokens import InputMessage


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"OPENAI_API_KEY": "test-key"} | overrides
    return Settings(_env_file=None, **values)


class WordCounter:
    """Deterministic counter: one token per whitespace word, 1 per message."""

    def count_text(self, text: str) -> int:
        return len(text.split())

    def count_messages(self, messages: Sequence[InputMessage]) -> int:
        return sum(1 + self.count_text(m["content"]) for m in messages)


def response_json(
    text: str,
    model: str,
    *,
    status: str = "completed",
    incomplete_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "id": "resp_test",
        "object": "response",
        "created_at": 0,
        "model": model,
        "status": status,
        "incomplete_details": (
            {"reason": incomplete_reason} if incomplete_reason else None
        ),
        "output": [
            {
                "type": "message",
                "id": "msg_test",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "usage": {
            "input_tokens": 42,
            "output_tokens": 7,
            "total_tokens": 49,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 3},
            "cost": 0.00012,
        },
        "provider": "OpenAI",
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
    }


def contract_json(
    answer: str,
    *,
    urgency_level: str = "routine",
    **fields: Any,
) -> str:
    """A valid assistant output (see `assistant_output.py`) as raw JSON text."""
    base: dict[str, Any] = dict.fromkeys(EXTRACTION_FIELDS)
    return json.dumps(
        {
            "answer": answer,
            "fields": base | fields,
            "urgency_level": urgency_level,
            "urgency_rationale": "No deadline or hazard is described.",
        }
    )


Responder = Callable[[dict[str, Any]], httpx.Response]


class FakeOpenRouter:
    """Records request bodies; replies via `responder` (default: echo a text)."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responder: Responder = self.default_responder

    @staticmethod
    def default_responder(body: dict[str, Any]) -> httpx.Response:
        if "Summarise" in body["instructions"]:
            text = "- The citizen is called Giulia and lives in Via Roma 1."
        elif "text" in body:  # structured chat call: answer with the contract
            last = body["input"][-1]["content"]
            text = contract_json(f"Answer to: {last}")
        else:
            last = body["input"][-1]["content"]
            text = f"Answer to: {last}"
        return httpx.Response(200, json=response_json(text, body["model"]))

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        return self.responder(body)

    def client(self) -> AsyncOpenAI:
        return AsyncOpenAI(
            api_key="test-key",
            base_url="https://openrouter.test/api/v1",
            max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)),
        )

    @property
    def chat_requests(self) -> list[dict[str, Any]]:
        return [r for r in self.requests if "Summarise" not in r["instructions"]]

    @property
    def summary_requests(self) -> list[dict[str, Any]]:
        return [r for r in self.requests if "Summarise" in r["instructions"]]
