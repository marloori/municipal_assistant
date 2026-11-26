"""Live checks against OpenRouter. Paid and opt-in:

    uv run --project app pytest tests/smoke -m integration

They read OPENAI_API_KEY and the rest of the configuration from `.env`.
"""

from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from pydantic import ValidationError

from municipal_assistant.chat.service import ChatService
from municipal_assistant.config import Settings
from municipal_assistant.llm.client import LLMClient


def live_settings(**overrides: Any) -> Settings:
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        # Fail (not skip): a silently skipped smoke test hides a broken setup.
        pytest.fail(
            "Live tests need a valid configuration: copy .env.example to .env "
            f"and set OPENAI_API_KEY.\n{exc}",
            pytrace=False,
        )


@pytest.fixture
async def llm_client() -> AsyncIterator[LLMClient]:
    client = LLMClient(live_settings())
    yield client
    await client.aclose()


@pytest.fixture
async def make_live_service() -> AsyncIterator[Callable[..., ChatService]]:
    services: list[ChatService] = []

    def build(**overrides: Any) -> ChatService:
        service = ChatService.from_settings(live_settings(**overrides))
        services.append(service)
        return service

    yield build
    for service in services:
        await service.aclose()
