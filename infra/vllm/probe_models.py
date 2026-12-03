"""Probe the model servers through the app's own code, before the app starts (release day).

Run it in the app image, on the compose network, with the app's environment, so it
checks exactly what the app will send: the served model names, `CHAT_EXTRA_BODY`,
the tool specs, the strict answer schema and the container URLs.

    docker compose run --rm --no-deps -v "$PWD/infra/vllm:/srv/infra/vllm:ro" \\
      app python /srv/infra/vllm/probe_models.py

Checks (docs/release-runbook.md, checklist D3):
  config     LLM_MODEL is set, CHAT_EXTRA_BODY is valid JSON
  embed      the embedding model answers with a 1024-dimension vector (bge-m3)
  answer     a strict `response_format` answer parses as the app's answer object
  thinking   a trivial answer stays short: reasoning is really off
  read_tool  a look-up request comes back as a parsed `get_case` tool call
  write_tool a note request comes back as a parsed `propose_follow_up` tool call
  latency    median and maximum of three answers, after the warm-up

A tool call written as text, a `length` finish or an invalid answer is a FAIL: the
agent would stop the turn. Exit code 0 when nothing failed, 1 otherwise. No secret
is printed: only URLs, model names and the keys of CHAT_EXTRA_BODY.
"""

import json
import math
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

from municipal_assistant.agent.citations import (
    InvalidAnswer,
    answer_response_format,
    parse_answer,
)
from municipal_assistant.agent.loop import _TEXT_TOOL_CALL  # the agent's own guard
from municipal_assistant.agent.model import ModelError, ModelTurn
from municipal_assistant.agent.openai_model import OpenAIChatModel, build_chat_model
from municipal_assistant.agent.tools import (
    GET_CASE,
    PROPOSE_FOLLOW_UP,
    STAFF_TOOLS,
    tool_specs,
)
from municipal_assistant.config import get_settings
from municipal_assistant.ingestion.embeddings import OpenAICompatibleEmbedder

EMBEDDING_DIMENSIONS = 1024  # bge-m3 dense vectors
# A one-sentence answer object is ~30-80 tokens; with thinking on, Qwen spends
# hundreds to thousands of reasoning tokens first (D-022).
THINKING_OFF_MAX_TOKENS = 300
SLOW_MEDIAN_S = 10.0  # a tool loop makes 2-3 calls; S2 asks p95 <= 60 s per message
FIRST_CALL_TIMEOUT_S = 180.0  # the first call may include CUDA-graph warm-up
CASE = "HR-2041"  # fictional; nothing is looked up or written

SYSTEM = (
    "You are the front-desk assistant of a municipality. Use the tools to look up "
    "cases and to propose notes; never answer a case question from memory."
)


@dataclass
class Result:
    name: str
    status: str  # PASS, WARN or FAIL
    detail: str


def _answer(model: OpenAIChatModel, timeout_s: float) -> tuple[ModelTurn, float]:
    started = time.perf_counter()
    turn = model.complete(
        [
            {"role": "system", "content": "Answer in one short sentence."},
            {"role": "user", "content": "Say hello to the help desk."},
        ],
        response_format=answer_response_format(),
        timeout_s=timeout_s,
    )
    return turn, time.perf_counter() - started


def _tool_call(model: OpenAIChatModel, request: str, timeout_s: float) -> ModelTurn:
    return model.complete(
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": request}],
        tools=tool_specs(STAFF_TOOLS),
        timeout_s=timeout_s,
    )


def _check_tool(turn: ModelTurn, expected: str, required: dict[str, str]) -> Result:
    name = f"{'write' if expected == PROPOSE_FOLLOW_UP else 'read'}_tool"
    if turn.content and _TEXT_TOOL_CALL.search(turn.content):
        return Result(name, "FAIL", f"tool call written as text: {turn.content[:120]!r}")
    if turn.finish_reason == "length":
        return Result(name, "FAIL", "finish_reason=length (cut off)")
    calls = [call for call in turn.tool_calls if call.name == expected]
    if not calls:
        got = [call.name for call in turn.tool_calls] or f"text {turn.content!r:.120}"
        return Result(name, "FAIL", f"expected a {expected} call, got {got}")
    try:
        arguments = json.loads(calls[0].arguments)
    except json.JSONDecodeError:
        return Result(name, "FAIL", f"arguments are not JSON: {calls[0].arguments[:120]!r}")
    for key, value in required.items():
        if value.lower() not in str(arguments.get(key, "")).lower():
            return Result(name, "FAIL", f"{key}={arguments.get(key)!r}, expected {value!r}")
    return Result(name, "PASS", f"{expected}({json.dumps(arguments)[:100]})")


def run() -> list[Result]:
    settings = get_settings()
    results: list[Result] = []

    def guarded(name: str, check: Callable[[], Result]) -> None:
        try:
            results.append(check())
        except ModelError as error:
            results.append(Result(name, "FAIL", f"model error ({error.kind}): {error}"))
        except Exception as error:  # report every failure, keep probing the rest
            results.append(Result(name, "FAIL", f"{type(error).__name__}: {error}"))

    # config
    configured = build_chat_model(settings)
    try:
        extra = json.loads(settings.chat_extra_body) if settings.chat_extra_body.strip() else {}
    except json.JSONDecodeError:
        extra = None
    print(f"chat:  {settings.llm_base_url}  model={settings.llm_model or '(unset)'}")
    print(f"embed: {settings.embedding_base_url}  model={settings.embedding_model}")
    print(f"CHAT_EXTRA_BODY keys: {sorted(extra) if isinstance(extra, dict) else 'INVALID'}")
    if not isinstance(configured, OpenAIChatModel) or not isinstance(extra, dict):
        results.append(Result("config", "FAIL", "LLM_MODEL unset or CHAT_EXTRA_BODY invalid"))
        return results
    model: OpenAIChatModel = configured
    results.append(Result("config", "PASS", f"max_tokens={settings.max_output_tokens}"))

    # embed
    def embed() -> Result:
        embedder = OpenAICompatibleEmbedder(
            settings.embedding_base_url,
            settings.embedding_api_key.get_secret_value(),
            settings.embedding_model,
            timeout_s=FIRST_CALL_TIMEOUT_S,
        )
        started = time.perf_counter()
        vector = embedder.embed_documents(["health check"])[0]
        seconds = time.perf_counter() - started
        norm = math.sqrt(sum(x * x for x in vector))
        if len(vector) != EMBEDDING_DIMENSIONS or not norm or not math.isfinite(norm):
            return Result("embed", "FAIL", f"{len(vector)} dimensions, norm {norm:.3f}")
        return Result("embed", "PASS", f"{len(vector)} dimensions in {seconds:.2f} s")

    guarded("embed", embed)

    # answer (doubles as the warm-up) and thinking
    def answer() -> Result:
        turn, seconds = _answer(model, FIRST_CALL_TIMEOUT_S)
        if turn.finish_reason == "length":
            return Result("answer", "FAIL", "finish_reason=length (cut off)")
        try:
            parsed = parse_answer(turn.content)
        except InvalidAnswer as error:
            return Result("answer", "FAIL", f"{error} content={turn.content!r:.120}")
        results.append(Result("answer", "PASS", f"{parsed.status}: {parsed.reply[:60]!r}"))
        tokens = turn.usage.get("completion_tokens", 0)
        status = "PASS" if tokens <= THINKING_OFF_MAX_TOKENS else "FAIL"
        return Result("thinking", status, f"{tokens} completion tokens (warm-up {seconds:.1f} s)")

    guarded("answer", answer)

    # tools: the parser must turn the model's output into real tool calls
    guarded(
        "read_tool",
        lambda: _check_tool(
            _tool_call(model, f"What is the status of case {CASE}? Look it up.", 120),
            GET_CASE,
            {"case_reference": CASE},
        ),
    )
    guarded(
        "write_tool",
        lambda: _check_tool(
            _tool_call(
                model,
                f"Leave a note on case {CASE}: the tenant called back about the leak.",
                120,
            ),
            PROPOSE_FOLLOW_UP,
            {"case_reference": CASE},
        ),
    )

    # latency, after the warm-up
    def latency() -> Result:
        seconds = [_answer(model, settings.chat_model_timeout_s)[1] for _ in range(3)]
        median, worst = statistics.median(seconds), max(seconds)
        status = "PASS" if median <= SLOW_MEDIAN_S else "WARN"
        return Result("latency", status, f"median {median:.2f} s, max {worst:.2f} s (3 calls)")

    guarded("latency", latency)
    return results


def main() -> int:
    results = run()
    print()
    for result in results:
        print(f"{result.status:<4}  {result.name:<10}  {result.detail}")
    failed = [r.name for r in results if r.status == "FAIL"]
    print(f"\n{'FAILED: ' + ', '.join(failed) if failed else 'All model checks passed.'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
