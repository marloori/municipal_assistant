"""The real model: one Chat Completions call through the `openai` client (D-029).

The same code serves Ollama (development), OpenRouter (comparisons) and vLLM (the
Spark): only `LLM_BASE_URL`, `LLM_MODEL` and `CHAT_EXTRA_BODY` change (D-022).

- **Retries:** a model call writes nothing, so a transient failure (a dropped
  connection, 429, 5xx) is retried once, after a short pause. A timeout is not
  retried: the turn's deadline would be spent twice. The SDK's own retries are off
  (`max_retries=0`), so that ours are the only ones (L24 ch. 4).
- **Errors** become `ModelError` with a kind: `timeout`, `unavailable`, or `invalid`
  (a 4xx other than 429, such as an unsupported parameter).
- **Reasoning off:** `CHAT_EXTRA_BODY` carries the backend's switch (D-022: thinking
  costs seconds and wanders). It is sent with every request.

`UnavailableModel` stands in when no model is configured: every call fails as
"unavailable", so `/chat` answers that the assistant is temporarily unavailable,
instead of crashing at start-up.
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import openai

from municipal_assistant.agent.model import Message, ModelError, ModelTurn, ToolCall
from municipal_assistant.config import Settings

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class OpenAIChatModel:
    """Args:
    base_url, api_key, model: The OpenAI-compatible endpoint and the served model name.
    extra_body: Extra request fields (the reasoning switch).
    max_tokens: Cap on each answer; an answer that reaches it is "stopped" (D-028).
    http_client: For tests (an `httpx2.Client` with a mock transport).
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        extra_body: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        retry_pause_s: float = 1.0,
        http_client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = openai.OpenAI(
            base_url=base_url, api_key=api_key or "none", max_retries=0, http_client=http_client
        )
        self._model = model
        self._extra_body = extra_body or {}
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._retry_pause_s = retry_pause_s
        self._sleep = sleep

    def complete(
        self,
        messages: list[Message],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        timeout_s: float,
    ) -> ModelTurn:
        request: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "timeout": timeout_s,
        }
        if tools:
            request.update(tools=tools, tool_choice="auto")
        if response_format:
            request["response_format"] = response_format
        if self._extra_body:
            request["extra_body"] = self._extra_body
        for attempt in (1, 2):
            started = time.perf_counter()
            try:
                response = self._client.chat.completions.create(**request)
            except openai.APITimeoutError as error:
                raise ModelError("timeout", "The model did not answer in time.") from error
            except openai.APIConnectionError as error:
                if attempt == 2:
                    raise ModelError(
                        "unavailable", "The model endpoint cannot be reached."
                    ) from error
            except openai.APIStatusError as error:
                if error.status_code not in _RETRYABLE_STATUS:
                    raise ModelError(
                        "invalid", f"The model refused the request (HTTP {error.status_code})."
                    ) from error
                if attempt == 2:
                    raise ModelError(
                        "unavailable", f"The model answered HTTP {error.status_code}."
                    ) from error
            else:
                turn = _turn(response)
                logger.info(
                    "Model call: %.1f s, finish %s, %d prompt and %d completion tokens",
                    time.perf_counter() - started,
                    turn.finish_reason,
                    turn.usage.get("prompt_tokens", 0),
                    turn.usage.get("completion_tokens", 0),
                )
                return turn
            logger.warning("Model call failed (attempt %d); retrying once", attempt)
            self._sleep(self._retry_pause_s)
        raise ModelError("unavailable", "The model endpoint failed.")  # not reached


def _turn(response: Any) -> ModelTurn:
    if not response.choices:
        raise ModelError("invalid", "The model returned no choice.")
    choice = response.choices[0]
    message = choice.message
    calls = [
        ToolCall(id=call.id, name=call.function.name, arguments=call.function.arguments or "{}")
        for call in (message.tool_calls or [])
        if getattr(call, "type", "function") == "function"
    ]
    usage = response.usage
    return ModelTurn(
        content=message.content,
        tool_calls=calls,
        finish_reason=choice.finish_reason or "stop",
        usage={
            "prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
        },
    )


class UnavailableModel:
    """Used when no model is configured: every call is "unavailable"."""

    def complete(
        self,
        messages: list[Message],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        timeout_s: float,
    ) -> ModelTurn:
        raise ModelError("unavailable", "No chat model is configured (LLM_MODEL).")


def build_chat_model(settings: Settings) -> OpenAIChatModel | UnavailableModel:
    """The configured model, or `UnavailableModel` when LLM_MODEL is unset or a placeholder."""
    model = settings.llm_model.strip()
    if not model or model == "change-me":
        logger.warning("LLM_MODEL is not set: the chat answers that it is unavailable.")
        return UnavailableModel()
    extra_body = json.loads(settings.chat_extra_body) if settings.chat_extra_body.strip() else {}
    if not isinstance(extra_body, dict):
        raise ValueError("CHAT_EXTRA_BODY must be a JSON object.")
    return OpenAIChatModel(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        model,
        extra_body=extra_body,
        max_tokens=settings.max_output_tokens,
    )
