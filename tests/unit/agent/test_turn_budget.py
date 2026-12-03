"""The context budget of a turn (D-031): estimates, zones, history, documents, the last check."""

import pytest
from agent_fakes import (
    FakeCases,
    FakeModel,
    FakeSearcher,
    answers,
    call,
    policy_hit,
    says,
    uses,
)
from municipal_assistant.agent.budget import ContextOverflowError, TurnBudget, instruction_tokens
from municipal_assistant.agent.citations import PassageSet
from municipal_assistant.agent.estimate import estimate_messages, estimate_tokens
from municipal_assistant.agent.loop import Agent
from municipal_assistant.agent.policy_search import PolicySearch
from municipal_assistant.agent.tools import Toolbox, TurnState
from municipal_assistant.config import Settings
from municipal_assistant.ingestion.index import SearchHit


def budget(window: int = 16_000, retrieved: int = 6_000, output: int = 1_500) -> TurnBudget:
    # By alias: these are Lorenzo's settings, declared with alias="CONTEXT_WINDOW" etc.
    settings = Settings(
        _env_file=None,
        CONTEXT_WINDOW=window,
        RETRIEVED_CONTEXT_BUDGET=retrieved,
        MAX_OUTPUT_TOKENS=output,
    )
    return TurnBudget.from_settings(settings)


def long_hit(chunk_id: str, characters: int = 1_200) -> SearchHit:
    hit = policy_hit(chunk_id)
    return SearchHit(hit.chunk_id, hit.score, {**hit.payload, "text": "x" * characters})


# ---------------------------------------------------------------- estimates and zones


def test_estimates_err_on_the_safe_side_of_the_measured_ratio():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abc") == 1
    assert estimate_tokens("a" * 318) >= 100  # 3.18 characters per token were measured


def test_message_estimates_count_tool_calls_and_tool_specs():
    plain = [{"role": "user", "content": "hello"}]
    with_call = [{"role": "assistant", "content": None, "tool_calls": [{"id": "x" * 30}]}]
    assert estimate_messages(with_call) > estimate_messages([{"role": "assistant"}])
    assert estimate_messages(plain, [{"name": "t" * 300}]) > estimate_messages(plain)


def test_the_zones_follow_the_settings():
    turn = budget()
    assert turn.input_tokens == 16_000 - 1_500 - 256
    assert turn.retrieved_tokens == 6_000
    assert 1_000 < instruction_tokens() < 2_000  # system prompt, five tool specs, final instruction


def test_a_budget_that_cannot_fit_stops_the_app_at_start_up():
    with pytest.raises(ValueError, match="CONTEXT_WINDOW=8192"):
        budget(window=8_192)  # 6,000 for documents leaves no room for the rest
    assert budget(window=8_192, retrieved=3_500).input_tokens == 8_192 - 1_500 - 256


# ---------------------------------------------------------------- history


def history(pairs: int, characters: int = 600) -> list[dict]:
    messages = []
    for n in range(pairs):
        messages += [
            {"role": "user", "content": f"q{n} " + "u" * characters},
            {"role": "assistant", "content": f"a{n} " + "a" * characters},
        ]
    return messages


def test_history_that_fits_is_kept_whole():
    assert budget().fit_history(history(3), "hello") == history(3)


def test_the_oldest_history_goes_first():
    small = budget(window=6_000, retrieved=1_500, output=1_000)
    kept = small.fit_history(history(12), "hello")
    assert 0 < len(kept) < 24 and len(kept) % 2 == 0
    assert kept[-1]["content"].startswith("a11")  # the newest pair stays


def test_a_message_that_cannot_fit_is_refused_not_cut():
    with pytest.raises(ContextOverflowError):
        budget(window=4_000, retrieved=500, output=1_000).fit_history([], "m" * 9_000)


# ---------------------------------------------------------------- documents


def test_a_search_keeps_only_the_passages_that_fit_and_labels_only_those():
    found = PassageSet()
    search = PolicySearch(FakeSearcher([long_hit(f"c{i}") for i in range(10)]), lambda: True)
    outcome = search.run("water supply", found, max_tokens=1_000)
    assert 0 < len(outcome.passages) < 10
    assert len(found) == len(outcome.passages)  # a passage the model never saw has no label
    assert "left out" in outcome.text


def test_with_no_room_left_a_search_adds_nothing():
    found = PassageSet()
    outcome = PolicySearch(FakeSearcher([long_hit("c1")]), lambda: True).run(
        "water supply", found, max_tokens=50
    )
    assert outcome.status == "budget" and len(found) == 0
    assert "no room left" in outcome.text


def test_tool_results_use_up_the_turns_room():
    state = TurnState(retrieved_budget=1_500)
    box = Toolbox(
        PolicySearch(FakeSearcher([long_hit(f"c{i}") for i in range(10)]), lambda: True),
        FakeCases(),
    )
    box.execute(call("search_policies", query="first"), state, ("search_policies",))
    first = len(state.passages)
    box.execute(call("search_policies", query="second"), state, ("search_policies",))
    assert state.retrieved_used <= 1_500 + 200  # the wrappers are estimated, not exact
    assert len(state.passages) == first  # nothing new fitted


def test_a_long_case_record_is_shortened_when_room_is_short():
    cases = FakeCases()
    case = cases.cases["LAT-4000"]
    cases.cases["LAT-4000"] = case.model_copy(
        update={"observations": [f"Visit {n}: " + "o" * 200 for n in range(20)]}
    )
    box = Toolbox(PolicySearch(FakeSearcher(), lambda: True), cases)
    roomy, tight = TurnState(retrieved_budget=10_000), TurnState(retrieved_budget=600)
    full = box.execute(call("get_case", case_reference="LAT-4000"), roomy, ("get_case",))
    short = box.execute(call("get_case", case_reference="LAT-4000"), tight, ("get_case",))
    assert short.count("- Visit") == 5 < full.count("- Visit") == 20
    assert "Visit 19" in short  # the newest are kept


# ---------------------------------------------------------------- the turn


def test_every_model_call_fits_the_window():
    turn_budget = budget(window=8_192, retrieved=3_500)
    model = FakeModel(
        uses(call("search_policies", query="one")),
        uses(call("search_policies", query="two")),
        uses(call("search_policies", query="three")),
        says("Done."),
        answers("answered", "The Directorate.", "S1"),
    )
    searcher = FakeSearcher([long_hit(f"c{i}") for i in range(10)])
    agent = Agent(
        model, Toolbox(PolicySearch(searcher, lambda: True), FakeCases()), budget=turn_budget
    )
    reply = agent.run("Who repairs what?", history(12), role=None)
    assert reply.outcome == "answered"
    for sent in model.calls:
        tools = [{"function": {"name": n}} for n in sent["tools"] or []]
        assert (
            estimate_messages(sent["messages"]) + estimate_messages([], tools)
            <= turn_budget.input_tokens
        )


def test_a_long_history_is_trimmed_before_the_first_call():
    model = FakeModel(says("Hi."), answers("cannot_verify", "I cannot verify that."))
    small = budget(window=6_000, retrieved=1_500, output=1_000)
    Agent(
        model, Toolbox(PolicySearch(FakeSearcher(), lambda: True), FakeCases()), budget=small
    ).run("hello", history(12), role=None)
    sent = model.calls[0]["messages"]
    assert len(sent) < 2 + 24
    assert all(not m["content"].startswith("q0 ") for m in sent if m["role"] == "user")


def test_a_message_too_long_for_the_window_stops_before_any_model_call():
    model = FakeModel()
    tiny = budget(window=4_000, retrieved=500, output=1_000)
    agent = Agent(
        model, Toolbox(PolicySearch(FakeSearcher(), lambda: True), FakeCases()), budget=tiny
    )
    reply = agent.run("m" * 9_000, [], role=None)
    assert reply.outcome == "stopped:context"
    assert "too long" in reply.reply and model.calls == []


def test_the_last_check_stops_what_no_zone_counts():
    """The model's own tool-call arguments belong to no zone: only the check before each call
    keeps them from pushing the prompt past the window."""
    small = budget(window=6_000, retrieved=1_500, output=1_000)
    long_report = "r" * 1_900
    model = FakeModel(
        *[uses(call("propose_case", title=f"Case {n}", report=long_report)) for n in range(10)]
    )
    agent = Agent(
        model,
        Toolbox(PolicySearch(FakeSearcher(), lambda: True), FakeCases()),
        budget=small,
        max_iterations=10,  # so that only the context check can stop it
    )
    reply = agent.run("Open cases for everything.", [], role=None)
    assert reply.outcome == "stopped:context"
    for sent in model.calls:
        tools = [{"function": {"name": n}} for n in sent["tools"] or []]
        assert (
            estimate_messages(sent["messages"]) + estimate_messages([], tools) <= small.input_tokens
        )
