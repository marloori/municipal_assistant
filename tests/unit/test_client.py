import httpx2 as httpx  # the transport openai>=3 is built on (as in L19)
import pytest

from municipal_assistant.llm.client import (
    LLMAuthenticationError,
    LLMBadRequestError,
    LLMClient,
    LLMConnectionError,
    LLMEmptyResponseError,
    LLMRateLimitError,
    LLMServerError,
)
from municipal_assistant.llm.tokens import InputMessage
from tests.unit.fakes import FakeOpenRouter, make_settings, response_json

USER: list[InputMessage] = [{"role": "user", "content": "Ciao"}]


async def generate(client: LLMClient):
    return await client.generate(
        instructions="Be brief.", input=USER, max_output_tokens=50
    )


async def test_request_body_matches_course_conventions(
    fake_api: FakeOpenRouter,
) -> None:
    client = LLMClient(make_settings(), client=fake_api.client())
    await generate(client)
    body = fake_api.requests[0]
    assert body["model"] == "openai/gpt-5-mini"
    assert body["instructions"] == "Be brief."
    assert body["input"] == USER
    assert body["max_output_tokens"] == 50
    assert body["store"] is False
    assert body["reasoning"] == {"effort": "low"}
    assert "provider" not in body


async def test_optional_parameters(fake_api: FakeOpenRouter) -> None:
    settings = make_settings(LLM_REASONING_EFFORT="none", OPENROUTER_PROVIDER="openai")
    await generate(LLMClient(settings, client=fake_api.client()))
    body = fake_api.requests[0]
    assert "reasoning" not in body
    assert body["provider"] == {
        "only": ["openai"],
        "allow_fallbacks": False,
        "require_parameters": True,
    }


async def test_result_carries_metadata(fake_api: FakeOpenRouter) -> None:
    result = await generate(LLMClient(make_settings(), client=fake_api.client()))
    assert result.text == "Answer to: Ciao"
    assert result.requested_model == result.model == "openai/gpt-5-mini"
    assert result.status == "completed"
    assert (result.input_tokens, result.output_tokens) == (42, 7)
    assert result.reasoning_tokens == 3
    assert result.cost == pytest.approx(0.00012)
    assert result.provider == "OpenAI"
    assert not result.truncated


async def test_truncated_answer_is_flagged(fake_api: FakeOpenRouter) -> None:
    fake_api.responder = lambda body: httpx.Response(
        200,
        json=response_json(
            "Partial",
            body["model"],
            status="incomplete",
            incomplete_reason="max_output_tokens",
        ),
    )
    result = await generate(LLMClient(make_settings(), client=fake_api.client()))
    assert result.truncated
    assert result.text == "Partial"


async def test_empty_answer_raises(fake_api: FakeOpenRouter) -> None:
    fake_api.responder = lambda body: httpx.Response(
        200, json=response_json("  ", body["model"])
    )
    with pytest.raises(LLMEmptyResponseError):
        await generate(LLMClient(make_settings(), client=fake_api.client()))


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, LLMAuthenticationError),
        (429, LLMRateLimitError),
        (400, LLMBadRequestError),
        (500, LLMServerError),
        (503, LLMServerError),
    ],
)
async def test_http_errors_are_typed(
    fake_api: FakeOpenRouter, status: int, error: type[Exception]
) -> None:
    fake_api.responder = lambda body: httpx.Response(
        status, json={"error": {"message": "nope", "code": status}}
    )
    with pytest.raises(error) as info:
        await generate(LLMClient(make_settings(), client=fake_api.client()))
    assert info.value.status_code == status  # ty: ignore[missing-attribute]


async def test_network_failure_is_a_connection_error(fake_api: FakeOpenRouter) -> None:
    def refuse(body: dict) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    fake_api.responder = refuse
    with pytest.raises(LLMConnectionError):
        await generate(LLMClient(make_settings(), client=fake_api.client()))
