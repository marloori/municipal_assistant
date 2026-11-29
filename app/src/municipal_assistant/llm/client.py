"""Thin async client for OpenRouter's OpenAI-compatible Responses API.

The client sends and receives, nothing else: no prompts and no chat logic
(L2 ch4). It is created once because the SDK keeps a connection pool. API
failures are raised as typed `LLMError`s, never turned into empty strings
(L2 ch6), so the chat layer can return a clear message to the user.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Any
from urllib.parse import urlparse

import openai
from openai import AsyncOpenAI
from openai.types.responses import Response

from municipal_assistant.config import Settings
from municipal_assistant.llm.tokens import InputMessage


class LLMError(Exception):
    """A model call failed. `kind` follows the L2 ch2 error categories."""

    kind = "unknown"

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMAuthenticationError(LLMError):
    kind = "authentication"  # 401: wrong key or .env not loaded


class LLMRateLimitError(LLMError):
    kind = "rate_limit"  # 429


class LLMConnectionError(LLMError):
    kind = "connection"  # network, proxy, DNS: the request never arrived


class LLMTimeoutError(LLMError):
    kind = "timeout"


class LLMBadRequestError(LLMError):
    kind = "bad_request"  # 400/404/422: e.g. a wrong model name


class LLMServerError(LLMError):
    kind = "server"  # 5xx from OpenRouter or the upstream provider


class LLMEmptyResponseError(LLMError):
    kind = "empty_response"  # call succeeded but produced no text


class LLMConfigurationError(LLMError):
    kind = "configuration"  # e.g. no API key for an endpoint that needs one


# The OpenAI SDK requires some key; local servers (Ollama, vLLM) ignore it.
_PLACEHOLDER_KEY = "not-needed"


def _requires_api_key(base_url: str) -> bool:
    host = urlparse(base_url).hostname or ""
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


@dataclass(frozen=True)
class LLMResult:
    """Text plus the metadata L2 ch2 says to always log."""

    text: str
    response_id: str
    requested_model: str
    model: str  # model actually served; compare with requested_model
    status: str
    incomplete_reason: str | None  # e.g. "max_output_tokens" (L7 ch8)
    input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    cached_tokens: int | None
    cost: float | None  # OpenRouter adds `usage.cost` (credits/USD) when available
    provider: str | None
    latency_seconds: float

    @property
    def truncated(self) -> bool:
        return self.incomplete_reason == "max_output_tokens"


class LLMClient:
    def __init__(self, settings: Settings, client: AsyncOpenAI | None = None) -> None:
        self._settings = settings
        key = settings.openai_api_key.get_secret_value()
        if client is None and not key and _requires_api_key(settings.openai_base_url):
            raise LLMConfigurationError(
                f"OPENAI_API_KEY is not set, but {settings.openai_base_url} "
                "requires one. Add it to the .env file at the repository root."
            )
        self._client = client or AsyncOpenAI(
            api_key=key or _PLACEHOLDER_KEY,
            base_url=settings.openai_base_url,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )

    @property
    def default_model(self) -> str:
        return self._settings.model_name

    def build_request(
        self,
        *,
        instructions: str,
        input: Sequence[InputMessage],
        max_output_tokens: int,
        model: str | None = None,
        text_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return the exact keyword arguments sent to `responses.create`.

        `text_format` is a Responses `text.format` value, e.g. a strict
        `json_schema` that constrains the output to a contract (L9).
        """
        if max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive")
        request: dict[str, Any] = {
            "model": model or self._settings.model_name,
            "instructions": instructions,
            "input": list(input),
            "max_output_tokens": max_output_tokens,
            # History is owned by the application, not stored server-side.
            "store": False,
        }
        if text_format is not None:
            request["text"] = {"format": text_format}
        if self._settings.llm_reasoning_effort != "none":
            request["reasoning"] = {"effort": self._settings.llm_reasoning_effort}
        if self._settings.openrouter_provider:
            request["extra_body"] = {
                "provider": {
                    "only": [self._settings.openrouter_provider],
                    "allow_fallbacks": False,
                    "require_parameters": True,
                }
            }
        return request

    async def generate(
        self,
        *,
        instructions: str,
        input: Sequence[InputMessage],
        max_output_tokens: int,
        model: str | None = None,
        text_format: dict[str, Any] | None = None,
    ) -> LLMResult:
        request = self.build_request(
            instructions=instructions,
            input=input,
            max_output_tokens=max_output_tokens,
            model=model,
            text_format=text_format,
        )
        start = perf_counter()
        try:
            response = await self._client.responses.create(**request)
        except openai.APIError as exc:
            raise _map_error(exc) from exc
        result = _to_result(response, request["model"], perf_counter() - start)
        if not result.text:
            raise LLMEmptyResponseError(
                f"Model returned no text (status={result.status}, "
                f"reason={result.incomplete_reason})"
            )
        return result

    async def aclose(self) -> None:
        await self._client.close()


def _map_error(exc: openai.APIError) -> LLMError:
    status = getattr(exc, "status_code", None)
    message = f"{type(exc).__name__}: {exc.message}"
    match exc:
        case openai.AuthenticationError() | openai.PermissionDeniedError():
            cls: type[LLMError] = LLMAuthenticationError
        case openai.RateLimitError():
            cls = LLMRateLimitError
        case openai.APITimeoutError():  # subclass of APIConnectionError: check first
            cls = LLMTimeoutError
        case openai.APIConnectionError():
            cls = LLMConnectionError
        case openai.InternalServerError():
            cls = LLMServerError
        case openai.APIStatusError() if status is not None and status >= 500:
            cls = LLMServerError
        case openai.APIStatusError():
            cls = LLMBadRequestError
        case _:
            cls = LLMError
    return cls(message, status_code=status)


def _to_result(response: Response, requested_model: str, latency: float) -> LLMResult:
    usage = response.usage
    extra_usage = (usage.model_extra or {}) if usage else {}
    extra_response = response.model_extra or {}
    cost = extra_usage.get("cost")
    return LLMResult(
        text=response.output_text.strip(),
        response_id=response.id,
        requested_model=requested_model,
        model=response.model,
        status=response.status or "unknown",
        incomplete_reason=(
            response.incomplete_details.reason if response.incomplete_details else None
        ),
        input_tokens=usage.input_tokens if usage else None,
        output_tokens=usage.output_tokens if usage else None,
        reasoning_tokens=(
            usage.output_tokens_details.reasoning_tokens
            if usage and usage.output_tokens_details
            else None
        ),
        cached_tokens=(
            usage.input_tokens_details.cached_tokens
            if usage and usage.input_tokens_details
            else None
        ),
        cost=float(cost) if isinstance(cost, int | float) else None,
        provider=extra_response.get("provider"),
        latency_seconds=latency,
    )
