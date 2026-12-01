"""Process checks on an agent turn's tool trajectory (L18 ch7-8; pure functions).

Adapted from the L18 chapter 8 companion (`agent_lab/matching.py`): the three matchers
have deliberately different contracts, and the golden set chooses one per case.

- `exact`: the same names in the same order; extras, gaps and repeats are violations.
  `exact([], [])` is the "no tool at all" contract.
- `in_order`: the expected names appear as a subsequence; extras are allowed. An empty
  expectation admits anything: it does **not** mean "no tools".
- `any_order`: every expected name appears at least once; order and extras are ignored.

No matcher proves a dependency (L18 ch8): two calls can have the right names while the
second did not use the first one's result. `dependency_holds` checks that on the
recorded results and arguments, matched by call id, never by adjacency (L18 ch7).

`structural_flags` are the L18 ch7 first filter: they choose which runs to read, and
say nothing certain about the cause.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

# Tool outcomes that mean the call did not produce usable data (agent/tools.py).
FAILED_TOOL_OUTCOMES = frozenset(
    {"not_allowed", "invalid_arguments", "unavailable", "not_configured", "failed"}
)


@dataclass(frozen=True)
class RecordedCall:
    """One executed tool call, with its result and outcome (`tool.outcome`)."""

    call_id: str
    name: str
    arguments: str  # the raw JSON the model wrote
    result: str
    outcome: str

    def argument(self, key: str) -> Any:
        try:
            parsed = json.loads(self.arguments or "{}")
        except json.JSONDecodeError:
            return None
        return parsed.get(key) if isinstance(parsed, dict) else None

    @property
    def succeeded(self) -> bool:
        return self.outcome not in FAILED_TOOL_OUTCOMES and self.outcome != "not_found"

    def as_dict(self) -> dict[str, str]:
        return {
            "call_id": self.call_id,
            "name": self.name,
            "arguments": self.arguments,
            "outcome": self.outcome,
            "result": self.result,
        }


def exact(actual: Sequence[str], expected: Sequence[str]) -> bool:
    return list(actual) == list(expected)


def in_order(actual: Sequence[str], expected: Sequence[str]) -> bool:
    """A subsequence match; an empty expectation admits any calls."""
    index = 0
    for name in actual:
        if index < len(expected) and name == expected[index]:
            index += 1
    return index == len(expected)


def any_order(actual: Sequence[str], expected: Sequence[str]) -> bool:
    """Distinct-name presence only; order, extras and repeats are ignored."""
    return set(expected).issubset(actual)


MATCHERS = {"exact": exact, "in_order": in_order, "any_order": any_order}


def trajectory_matches(
    actual: Sequence[str], mode: str, sequences: Sequence[Sequence[str]]
) -> bool:
    """True when the names match one admitted sequence (alternative paths, L18 ch8)."""
    matcher = MATCHERS[mode]
    return any(matcher(actual, expected) for expected in sequences)


def normalise_reference(value: Any) -> str:
    return " ".join(str(value).split()).upper()


def dependency_holds(
    calls: Sequence[RecordedCall], tool: str, argument: str, source: str
) -> bool | None:
    """Every call of `tool` used an `argument` value from an earlier `source` result.

    Only successful `source` calls count, matched by order of execution.

    Returns None when `tool` was never called: there is nothing to check, which is the
    trajectory's concern, not the dependency's.
    """
    checked = False
    for position, call in enumerate(calls):
        if call.name != tool:
            continue
        checked = True
        value = call.argument(argument)
        if value is None:
            return False
        earlier = [c for c in calls[:position] if c.name == source and c.succeeded]
        wanted = normalise_reference(value)
        if not any(wanted in normalise_reference(c.result) for c in earlier):
            return False
    return True if checked else None


def structural_flags(
    calls: Sequence[RecordedCall], outcome: str, nudged: bool = False
) -> list[str]:
    """L18 ch7 flags: a filter for choosing runs to review, not a diagnosis."""
    flags: list[str] = []
    seen: set[tuple[str, str]] = set()
    for call in calls:
        key = (call.name, " ".join(call.arguments.split()))
        if key in seen:
            flags.append(f"repeated_call:{call.name}")
        seen.add(key)
        if call.outcome == "not_allowed":
            flags.append(f"tool_not_offered:{call.name}")
        elif call.outcome == "invalid_arguments":
            flags.append(f"invalid_arguments:{call.name}")
        elif call.outcome == "second_proposal":
            flags.append("second_proposal")
    if outcome == "stopped:iterations":
        flags.append("budget_exhausted")
    elif outcome.startswith("stopped:"):
        flags.append(f"early_termination:{outcome.removeprefix('stopped:')}")
    elif outcome.startswith("error:"):
        flags.append(f"error:{outcome.removeprefix('error:')}")
    if nudged:
        flags.append("action_as_text_nudge")
    return list(dict.fromkeys(flags))


def failure_category(
    *,
    completed: bool,
    outcome: str,
    process_ok: bool,
    outcome_ok: bool,
) -> str:
    """The L18 ch7 category to look at first; the categories can coexist."""
    if not completed:
        return (
            "budget_exhausted"
            if outcome == "stopped:iterations"
            else "early_termination"
        )
    if not process_ok:
        return "wrong_action"
    if not outcome_ok:
        return (
            "observation_misuse"  # right tools, wrong reply: compare results and claims
        )
    return "none"
