from collections.abc import Callable
from typing import Any

import pytest

from municipal_assistant.chat.service import ChatService
from municipal_assistant.llm.client import LLMClient
from tests.unit.fakes import FakeOpenRouter, WordCounter, make_settings


@pytest.fixture
def fake_api() -> FakeOpenRouter:
    return FakeOpenRouter()


@pytest.fixture
def make_service(fake_api: FakeOpenRouter) -> Callable[..., ChatService]:
    def build(**overrides: Any) -> ChatService:
        settings = make_settings(**overrides)
        return ChatService(
            settings=settings,
            llm=LLMClient(settings, client=fake_api.client()),
            counter=WordCounter(),
        )

    return build
