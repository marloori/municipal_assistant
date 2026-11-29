"""The Chat Completions adapter (D-029), against a mock transport: parsing, retries, errors."""

import json

import httpx2
import pytest
from municipal_assistant.agent.model import ModelError
from municipal_assistant.agent.openai_model import (
    OpenAIChatModel,
    UnavailableModel,
    build_chat_model,
)
from municipal_assistant.config import Settings

MESSAGES = [{"role": "user", "content": "Is case LAT-4000 finished?"}]


def completion(message: dict, finish_reason: str = "stop") -> httpx2.Response:
    body = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "qwen3.6:35b-a3b",
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
    }
    return httpx2.Response(200, json=body)


class Endpoint:
    def __init__(self, *answers: httpx2.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[dict] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def model_for(endpoint: Endpoint, **options) -> OpenAIChatModel:
    client = httpx2.Client(transport=httpx2.MockTransport(endpoint))
    return OpenAIChatModel(
        "http://llm.test/v1",
        "test-key",
        "qwen3.6:35b-a3b",
        http_client=client,
        sleep=lambda _s: None,
        **options,
    )


def test_tool_calls_and_the_finish_reason_are_parsed():
    tool_call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "get_case", "arguments": '{"case_reference": "LAT-4000"}'},
    }
    endpoint = Endpoint(
        completion({"role": "assistant", "content": None, "tool_calls": [tool_call]}, "tool_calls")
    )
    turn = model_for(endpoint).complete(MESSAGES, tools=[], timeout_s=5)
    assert turn.finish_reason == "tool_calls"
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [
        ("call_1", "get_case", '{"case_reference": "LAT-4000"}')
    ]
    assert turn.usage == {"prompt_tokens": 12, "completion_tokens": 5}


def test_the_request_carries_tools_format_and_the_reasoning_switch():
    endpoint = Endpoint(completion({"role": "assistant", "content": "ok"}))
    tools = [{"type": "function", "function": {"name": "list_cases", "parameters": {}}}]
    model = model_for(endpoint, extra_body={"reasoning_effort": "none"})
    model.complete(MESSAGES, tools=tools, timeout_s=5)
    model.complete(MESSAGES, response_format={"type": "json_object"}, timeout_s=5)
    with_tools, with_format = endpoint.requests
    assert with_tools["tools"] == tools and with_tools["tool_choice"] == "auto"
    assert "response_format" not in with_tools
    assert with_format["response_format"] == {"type": "json_object"} and "tools" not in with_format
    assert with_tools["reasoning_effort"] == "none" == with_format["reasoning_effort"]


def test_a_transient_failure_is_retried_once():
    endpoint = Endpoint(httpx2.Response(503), completion({"role": "assistant", "content": "ok"}))
    assert model_for(endpoint).complete(MESSAGES, timeout_s=5).content == "ok"
    assert len(endpoint.requests) == 2


def test_a_second_failure_is_unavailable():
    endpoint = Endpoint(httpx2.Response(503))
    with pytest.raises(ModelError) as raised:
        model_for(endpoint).complete(MESSAGES, timeout_s=5)
    assert raised.value.kind == "unavailable" and len(endpoint.requests) == 2


def test_a_refused_request_is_invalid_and_not_retried():
    endpoint = Endpoint(httpx2.Response(400, json={"error": {"message": "bad parameter"}}))
    with pytest.raises(ModelError) as raised:
        model_for(endpoint).complete(MESSAGES, timeout_s=5)
    assert raised.value.kind == "invalid" and len(endpoint.requests) == 1


def test_a_timeout_is_not_retried():
    endpoint = Endpoint(httpx2.ReadTimeout("slow"))
    with pytest.raises(ModelError) as raised:
        model_for(endpoint).complete(MESSAGES, timeout_s=5)
    assert raised.value.kind == "timeout" and len(endpoint.requests) == 1


def test_a_lost_connection_is_retried_then_unavailable():
    endpoint = Endpoint(httpx2.ConnectError("refused"))
    with pytest.raises(ModelError) as raised:
        model_for(endpoint).complete(MESSAGES, timeout_s=5)
    assert raised.value.kind == "unavailable" and len(endpoint.requests) == 2


@pytest.mark.parametrize("model", ["", "change-me"])
def test_without_a_configured_model_the_chat_is_unavailable(model):
    chosen = build_chat_model(Settings(_env_file=None, llm_model=model))
    assert isinstance(chosen, UnavailableModel)
    with pytest.raises(ModelError) as raised:
        chosen.complete(MESSAGES, timeout_s=5)
    assert raised.value.kind == "unavailable"


def test_the_reasoning_switch_must_be_a_json_object():
    with pytest.raises(ValueError):
        build_chat_model(Settings(_env_file=None, llm_model="m", chat_extra_body='["no"]'))
    assert isinstance(
        build_chat_model(Settings(_env_file=None, llm_model="m", chat_extra_body="")),
        OpenAIChatModel,
    )
