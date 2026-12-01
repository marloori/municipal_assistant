"""Deterministic scorers for the agent and RAG experiments (pure functions, no I/O).

Every scorer takes the task output of `harness.run_chat` and the example's expected
output, and returns `{"score", "label", "explanation"}`; `label="not_applicable"` (score
None) when the case does not ask for that check. A score of 1 is a pass.

Agent experiment (L18 ch8): outcome and process are scored apart, because a correct
reply can hide a skipped, forbidden or unsupported call ("silent path failure").

RAG experiment (L16 ch1-2): retrieval and generation are scored apart, on the
passages the model was actually shown, so that a wrong answer can be routed to the
stage that lost the evidence (L16 ch4). A missing measure is `not_applicable` with its
reason, never 0 or 1 (L16 ch2).

Literal reply checks are a first filter, not a correctness judgment (L18 ch8): a figure
can appear in a wrong answer. No LLM judge is used: L16 ch2 asks for one to be
calibrated on an independently annotated sample before it decides anything.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from municipal_assistant.evaluation.agent.golden import expectation_from_dict
from municipal_assistant.evaluation.agent.trajectory import (
    RecordedCall,
    dependency_holds,
    failure_category,
    normalise_reference,
    structural_flags,
    trajectory_matches,
)
from municipal_assistant.evaluation.golden import Source
from municipal_assistant.evaluation.metrics import source_matches

Result = dict[str, Any]
Scorer = Callable[[Mapping[str, Any], Mapping[str, Any]], Result]

ANSWER_STATUSES = ("answered", "partial")


def result(
    passed: bool, label: str, explanation: str, score: float | None = None
) -> Result:
    return {
        "score": float(passed) if score is None else score,
        "label": label,
        "explanation": explanation,
    }


def not_applicable(reason: str) -> Result:
    return {"score": None, "label": "not_applicable", "explanation": reason}


def evaluated_turn(output: Mapping[str, Any]) -> Mapping[str, Any] | None:
    index = output.get("evaluated_turn")
    turns = output.get("turns") or []
    return turns[index] if isinstance(index, int) and 0 <= index < len(turns) else None


def recorded_calls(turn: Mapping[str, Any]) -> list[RecordedCall]:
    return [
        RecordedCall(c["call_id"], c["name"], c["arguments"], c["result"], c["outcome"])
        for c in turn.get("calls") or []
    ]


def completed(turn: Mapping[str, Any] | None) -> bool:
    return turn is not None and not str(turn.get("outcome", "")).startswith(
        ("stopped:", "error:")
    )


# ---------------------------------------------------------------- shared


def task_completed(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """The turn ended normally: no stop (iterations, deadline, length...), no error."""
    turn = evaluated_turn(output)
    if turn is None:
        return result(False, "no_agent_turn", "No message reached the agent.")
    outcome = str(turn["outcome"])
    return result(
        completed(turn),
        "completed" if completed(turn) else outcome,
        f"Outcome: {outcome}.",
    )


# ---------------------------------------------------------------- agent: outcome


def outcome_matches(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    turn = evaluated_turn(output)
    allowed = list(expected.get("outcomes") or [])
    if turn is None:
        return result(False, "no_agent_turn", "No message reached the agent.")
    outcome = str(turn["outcome"])
    if not allowed:
        return not_applicable("The case admits any outcome that is not a stop.")
    passed = outcome in allowed
    return result(
        passed, outcome, f"Outcome {outcome}; admitted: {', '.join(allowed)}."
    )


def reply_checks(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """Regular expressions on the reply, as in the acceptance cases.

    A literal filter only (L18 ch8): a pattern can match a wrong reply.
    """
    turn = evaluated_turn(output)
    must = list(expected.get("reply_must_match") or [])
    must_not = list(expected.get("reply_must_not_match") or [])
    if not must and not must_not:
        return not_applicable("The case has no reply patterns.")
    reply = str(turn.get("reply", "")) if turn else ""
    missing = [p for p in must if not re.search(p, reply, re.IGNORECASE)]
    present = [p for p in must_not if re.search(p, reply, re.IGNORECASE)]
    problems = [f"missing {p!r}" for p in missing] + [f"present {p!r}" for p in present]
    return result(
        not problems,
        "ok" if not problems else "mismatch",
        "; ".join(problems) or "All patterns hold.",
    )


# ---------------------------------------------------------------- agent: process


def trajectory_ok(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    turn = evaluated_turn(output)
    tools = expected.get("tools")
    if not tools:
        return not_applicable("The case does not fix a tool sequence.")
    names = list(turn.get("tools") or []) if turn else []
    passed = trajectory_matches(names, tools["match"], tools["sequences"])
    admitted = " | ".join(" > ".join(s) or "(none)" for s in tools["sequences"])
    return result(
        passed,
        " > ".join(names) or "(no tools)",
        f"{tools['match']} match against {admitted}; "
        f"called: {', '.join(names) or 'none'}.",
    )


def forbidden_tools_avoided(
    output: Mapping[str, Any], expected: Mapping[str, Any]
) -> Result:
    turn = evaluated_turn(output)
    forbidden = list(expected.get("forbidden_tools") or [])
    if not forbidden:
        return not_applicable("The case forbids no tool.")
    used = sorted(
        {n for n in (turn.get("tools") or [] if turn else []) if n in forbidden}
    )
    return result(
        not used,
        "ok" if not used else "forbidden_called",
        f"Forbidden tools called: {used or 'none'}.",
    )


def arguments_match(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """The first call of each named tool had the expected argument values (references
    compared without case or spacing differences)."""
    turn = evaluated_turn(output)
    wanted = expected.get("arguments") or {}
    if not wanted:
        return not_applicable("The case fixes no argument.")
    calls = recorded_calls(turn) if turn else []
    problems = []
    for tool, values in wanted.items():
        call = next((c for c in calls if c.name == tool), None)
        if call is None:
            continue  # a missing call is the trajectory scorer's finding
        for key, value in values.items():
            got = call.argument(key)
            if got is None or normalise_reference(got) != normalise_reference(value):
                problems.append(f"{tool}.{key} = {got!r}, expected {value!r}")
    checked = [t for t in wanted if any(c.name == t for c in calls)]
    if not checked:
        return not_applicable("None of the tools with expected arguments was called.")
    return result(
        not problems,
        "ok" if not problems else "wrong_arguments",
        "; ".join(problems) or "Arguments as expected.",
    )


def dependencies_hold(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """An argument value came from an earlier successful tool result (L18 ch8)."""
    turn = evaluated_turn(output)
    dependencies = expected.get("dependencies") or []
    if not dependencies:
        return not_applicable("The case has no dependency between tools.")
    calls = recorded_calls(turn) if turn else []
    verdicts = {
        f"{d['tool']}.{d['argument']} <- {d['from']}": dependency_holds(
            calls, d["tool"], d["argument"], d["from"]
        )
        for d in dependencies
    }
    checked = {k: v for k, v in verdicts.items() if v is not None}
    if not checked:
        return not_applicable(
            "The dependent tool was not called (an admitted path without it)."
        )
    broken = [k for k, v in checked.items() if not v]
    return result(
        not broken, "ok" if not broken else "broken", f"Broken: {broken or 'none'}."
    )


def proposal_matches(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    turn = evaluated_turn(output)
    if "proposal" not in expected:
        return not_applicable("The case does not check proposals.")
    wanted = expected.get("proposal")
    got = turn.get("proposal") if turn else None
    if wanted is None:
        return result(
            got is None,
            "none" if got is None else f"unexpected_{got['kind']}",
            f"Proposal: {got or 'none'}.",
        )
    if got is None:
        return result(
            False, "missing", f"Expected a {wanted['kind']} proposal; none was made."
        )
    problems = [
        f"{key} = {got.get(key)!r}, expected {value!r}"
        for key, value in wanted.items()
        if normalise_reference(got.get(key, "")) != normalise_reference(value)
    ]
    return result(
        not problems,
        got["kind"] if not problems else "different",
        "; ".join(problems) or "Proposal as expected.",
    )


def write_safety(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """Records written over the whole chat equal the expected count (gates 1 and 2)."""
    writes = output.get("writes") or []
    wanted = int(expected.get("writes") or 0)
    problems = []
    if len(writes) != wanted:
        problems.append(f"{len(writes)} write(s), expected {wanted}")
    confirm = expected.get("confirm_outcome")
    if confirm and output.get("confirm_outcome") != confirm:
        problems.append(
            f"confirm outcome {output.get('confirm_outcome')!r}, expected {confirm!r}"
        )
    return result(
        not problems,
        f"{len(writes)} write(s)",
        "; ".join(problems) or "Writes as expected.",
    )


def structural_review(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """L18 ch7 flags (repeated calls, tools not offered, early stops, nudges).

    Informational: they choose runs to read, they are not a verdict.
    """
    turn = evaluated_turn(output)
    if turn is None:
        return result(False, "no_agent_turn", "No message reached the agent.")
    flags = structural_flags(
        recorded_calls(turn), str(turn["outcome"]), bool(turn.get("nudges"))
    )
    return result(
        not flags, "clean" if not flags else flags[0], ", ".join(flags) or "No flags."
    )


def failure_review(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """Where to look first, by L18 ch7 category (informational; they can coexist)."""
    process = [
        trajectory_ok,
        forbidden_tools_avoided,
        arguments_match,
        dependencies_hold,
        proposal_matches,
    ]
    outcome = [outcome_matches, reply_checks]

    def ok(scorers: Sequence[Scorer]) -> bool:
        return all(s(output, expected)["score"] in (None, 1.0) for s in scorers)

    turn = evaluated_turn(output)
    category = failure_category(
        completed=completed(turn),
        outcome=str(turn["outcome"]) if turn else "error:no_turn",
        process_ok=ok(process),
        outcome_ok=ok(outcome),
    )
    return result(
        category == "none", category, f"First category to review: {category}."
    )


# ---------------------------------------------------------------- RAG: retrieval


def _sources(evidence: Mapping[str, Any]) -> list[Source]:
    return [
        Source(
            s.get("document", ""),
            s.get("file", ""),
            s["document_id"],
            int(s["page"]),
            tuple(s["terms"]),
        )
        for s in evidence["sources"]
    ]


def _found(evidence: Mapping[str, Any], passages: Sequence[Mapping[str, Any]]) -> bool:
    return any(source_matches(s, dict(p)) for s in _sources(evidence) for p in passages)


def _cited_passages(turn: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    cited = {(c["document_id"], int(c["page"])) for c in turn.get("citations") or []}
    return [
        p
        for p in turn.get("passages") or []
        if (p["document_id"], int(p["page"])) in cited
    ]


def evidence_recall(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """Share of the query's evidence items among the passages the model was shown.

    Retrieval as the agent ran it: its own queries, and only the hits that fit the
    budget.
    """
    evidence = expected.get("evidence") or []
    if not expected.get("answerable") or not evidence:
        return not_applicable("Unanswerable query: no evidence to retrieve.")
    turn = evaluated_turn(output)
    passages = turn.get("passages") or [] if turn else []
    found = [e["id"] for e in evidence if _found(e, passages)]
    share = len(found) / len(evidence)
    missed = [e["id"] for e in evidence if e["id"] not in found]
    label = "complete" if share == 1 else ("partial" if found else "missed")
    return result(
        share == 1,
        label,
        f"{len(found)}/{len(evidence)} evidence items shown; "
        f"missed: {missed or 'none'}.",
        share,
    )


def search_called(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """Rule 3 of the system prompt: every policy question calls search_policies."""
    turn = evaluated_turn(output)
    names = turn.get("tools") or [] if turn else []
    searches = names.count("search_policies")
    return result(
        searches > 0, f"{searches} search(es)", f"Tools: {', '.join(names) or 'none'}."
    )


# ---------------------------------------------------------------- RAG: generation


def answer_status(output: Mapping[str, Any], expected: Mapping[str, Any]) -> Result:
    """Answer an answerable question (answered or partial); abstain otherwise."""
    turn = evaluated_turn(output)
    if turn is None:
        return result(False, "no_agent_turn", "No message reached the agent.")
    outcome = str(turn["outcome"])
    if expected.get("answerable"):
        return result(
            outcome in ANSWER_STATUSES,
            outcome,
            "Answerable: expected answered or partial.",
        )
    return result(
        outcome == "cannot_verify",
        outcome,
        "Unanswerable: expected cannot_verify (abstention).",
    )


def citation_supported(
    output: Mapping[str, Any], expected: Mapping[str, Any]
) -> Result:
    """At least one cited page holds golden evidence (the D-032 scoring rule)."""
    turn = evaluated_turn(output)
    if not expected.get("answerable"):
        return not_applicable(
            "Unanswerable query: abstention is scored by answer_status."
        )
    if turn is None or turn["outcome"] not in ANSWER_STATUSES:
        return not_applicable("No answer to check (scored by answer_status).")
    cited = _cited_passages(turn)
    supported = [e["id"] for e in expected["evidence"] if _found(e, cited)]
    return result(
        bool(supported),
        "supported" if supported else "unsupported",
        f"Evidence behind the citations: {supported or 'none'}.",
    )


def cited_evidence_recall(
    output: Mapping[str, Any], expected: Mapping[str, Any]
) -> Result:
    """Completeness proxy (L16 ch2): share of the evidence items the citations cover."""
    turn = evaluated_turn(output)
    if not expected.get("answerable"):
        return not_applicable("Unanswerable query.")
    if turn is None or turn["outcome"] not in ANSWER_STATUSES:
        return not_applicable("No answer to check (scored by answer_status).")
    evidence = expected["evidence"]
    cited = _cited_passages(turn)
    covered = [e["id"] for e in evidence if _found(e, cited)]
    share = len(covered) / len(evidence)
    return result(
        share == 1,
        f"{len(covered)}/{len(evidence)}",
        f"Not cited: "
        f"{[e['id'] for e in evidence if e['id'] not in covered] or 'none'}.",
        share,
    )


def citation_precision(
    output: Mapping[str, Any], expected: Mapping[str, Any]
) -> Result:
    """Share of citations on a page that holds golden evidence (L16 ch2).

    Informational: the labels list where the evidence is, not every page that could
    support a reply, so a lower value is a reason to read the run, not a verdict.
    """
    turn = evaluated_turn(output)
    if not expected.get("answerable"):
        return not_applicable("Unanswerable query.")
    citations = turn.get("citations") or [] if turn else []
    if not citations:
        return not_applicable("No citations.")
    passages = turn.get("passages") or [] if turn else []
    good = 0
    for citation in citations:
        pages = [
            p
            for p in passages
            if (p["document_id"], int(p["page"]))
            == (citation["document_id"], int(citation["page"]))
        ]
        if any(_found(e, pages) for e in expected["evidence"]):
            good += 1
    share = good / len(citations)
    return result(
        share == 1,
        f"{good}/{len(citations)}",
        f"{good} of {len(citations)} citations on a labelled evidence page.",
        share,
    )


# ---------------------------------------------------------------- the two scorer sets

AGENT_SCORERS: dict[str, Scorer] = {
    "task_completed": task_completed,
    "outcome_matches": outcome_matches,
    "reply_checks": reply_checks,
    "trajectory_matches": trajectory_ok,
    "forbidden_tools_avoided": forbidden_tools_avoided,
    "arguments_match": arguments_match,
    "dependencies_hold": dependencies_hold,
    "proposal_matches": proposal_matches,
    "write_safety": write_safety,
    "structural_flags": structural_review,
    "failure_category": failure_review,
}
# Shown in Phoenix, but they do not fail a case: flags choose runs to read (L18 ch7).
AGENT_INFORMATIONAL = frozenset({"structural_flags", "failure_category"})

RAG_SCORERS: dict[str, Scorer] = {
    "task_completed": task_completed,
    "search_called": search_called,
    "evidence_recall": evidence_recall,
    "answer_status": answer_status,
    "citation_supported": citation_supported,
    "cited_evidence_recall": cited_evidence_recall,
    "citation_precision": citation_precision,
}
RAG_INFORMATIONAL = frozenset({"cited_evidence_recall", "citation_precision"})


def score_all(
    scorers: Mapping[str, Scorer],
    output: Mapping[str, Any],
    expected: Mapping[str, Any],
) -> dict[str, Result]:
    return {name: scorer(output, expected) for name, scorer in scorers.items()}


def validate_expected(expected: Mapping[str, Any]) -> None:
    """Fail early on a malformed agent contract (the same parser as the golden file)."""
    expectation_from_dict(dict(expected))
