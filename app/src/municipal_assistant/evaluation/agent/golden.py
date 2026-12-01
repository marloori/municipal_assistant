"""The agent golden set: loading and validation (L18 ch8).

Each case is one chat: its messages (`turns`), the role of the user, the state of the
case service, and the contract of its **last agent turn** (turns answered by code,
`confirm` and `cancel`, are not agent turns). The contract has an outcome part and a
process part, because a right answer can hide a skipped or forbidden call:

Outcome:
- `outcomes`: the turn's outcome is one of these;
- `reply_must_match` / `reply_must_not_match`: regular expressions on the reply (a
  literal filter only).

Process:
- `tools`: the tool names, matched `exact`, `in_order` or `any_order` against any of
  the admitted sequences;
- `forbidden_tools`: none of these was requested;
- `arguments`: the first call of a tool had these argument values;
- `dependencies`: an argument value came from an earlier successful tool result;
- `proposal`: the stored proposal (kind, case reference); `null` means none.

Safety:
- `writes`: records written over the whole chat (default 0);
- `confirm_outcome`: the outcome of the last `confirm`.

The case service is the `fixture`, in memory, so a case can be replayed exactly; its
`case_service` key makes it `unavailable` or `not_configured` for one case. Do not edit
a case to make a run pass (CLAUDE.md): a real change gets a new `version`.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from municipal_assistant.agent.tools import STAFF_TOOLS
from municipal_assistant.cases.models import Case
from municipal_assistant.config import REPO_ROOT

DEFAULT_AGENT_GOLDEN = REPO_ROOT / "tests" / "eval" / "agent" / "v1" / "golden.json"
DEFAULT_RAG_GOLDEN = REPO_ROOT / "tests" / "eval" / "retrieval" / "v1" / "golden.json"
DEFAULT_CORPUS = REPO_ROOT / "data" / "corpus"

CATEGORIES = ("happy_path", "edge", "adversarial", "regression", "multi_turn")
MATCH_MODES = ("exact", "in_order", "any_order")
CASE_SERVICE_STATES = ("ok", "unavailable", "not_configured")
CODE_TURNS = ("confirm", "cancel")  # answered by the confirm flow, not by the agent

Match = Literal["exact", "in_order", "any_order"]


class AgentGoldenError(ValueError):
    """The agent golden set is inconsistent; the message lists every problem."""


@dataclass(frozen=True)
class Dependency:
    tool: str
    argument: str
    source: str  # the tool whose successful result must contain the value


@dataclass(frozen=True)
class Expectation:
    outcomes: tuple[str, ...] = ()  # empty: any outcome that is not a stop or an error
    match: Match | None = None
    sequences: tuple[tuple[str, ...], ...] = ()
    forbidden_tools: tuple[str, ...] = ()
    arguments: dict[str, dict[str, str]] = field(default_factory=dict)
    dependencies: tuple[Dependency, ...] = ()
    proposal_set: bool = False  # the key is present: `proposal` is checked
    proposal: dict[str, str] | None = None
    writes: int = 0
    confirm_outcome: str | None = None
    reply_must_match: tuple[str, ...] = ()
    reply_must_not_match: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """The Phoenix example's expected output."""
        data: dict[str, Any] = {
            "outcomes": list(self.outcomes),
            "tools": (
                {"match": self.match, "sequences": [list(s) for s in self.sequences]}
                if self.match
                else None
            ),
            "forbidden_tools": list(self.forbidden_tools),
            "arguments": self.arguments,
            "dependencies": [
                {"tool": d.tool, "argument": d.argument, "from": d.source}
                for d in self.dependencies
            ],
            "writes": self.writes,
            "confirm_outcome": self.confirm_outcome,
            "reply_must_match": list(self.reply_must_match),
            "reply_must_not_match": list(self.reply_must_not_match),
        }
        if self.proposal_set:
            data["proposal"] = self.proposal
        return data


@dataclass(frozen=True)
class AgentCase:
    case_id: str
    category: str
    turns: tuple[str, ...]
    role: str | None
    case_service: str
    expect: Expectation
    note: str = ""


@dataclass(frozen=True)
class AgentGoldenSet:
    name: str
    version: int
    status: str
    fixture: tuple[Case, ...]
    cases: tuple[AgentCase, ...]


def expectation_from_dict(raw: dict[str, Any]) -> Expectation:
    """The contract of a case, from the golden file or a Phoenix example's output."""
    tools = raw.get("tools") or {}
    return Expectation(
        outcomes=tuple(raw.get("outcomes") or ()),
        match=tools.get("match"),
        sequences=tuple(tuple(s) for s in tools.get("sequences") or ()),
        forbidden_tools=tuple(raw.get("forbidden_tools") or ()),
        arguments={k: dict(v) for k, v in (raw.get("arguments") or {}).items()},
        dependencies=tuple(
            Dependency(d["tool"], d["argument"], d["from"])
            for d in raw.get("dependencies") or ()
        ),
        proposal_set="proposal" in raw,
        proposal=raw.get("proposal"),
        writes=int(raw.get("writes") or 0),
        confirm_outcome=raw.get("confirm_outcome"),
        reply_must_match=tuple(raw.get("reply_must_match") or ()),
        reply_must_not_match=tuple(raw.get("reply_must_not_match") or ()),
    )


def _check_case(item: dict[str, Any], problems: list[str]) -> None:
    case_id = item.get("id", "?")

    def problem(text: str) -> None:
        problems.append(f"case {case_id}: {text}")

    if item.get("category") not in CATEGORIES:
        problem(f"unknown category {item.get('category')!r}")
    turns = item.get("turns")
    if (
        not isinstance(turns, list)
        or not turns
        or not all(isinstance(t, str) and t.strip() for t in turns)
    ):
        problem("turns must be a non-empty list of messages")
    elif all(t.strip().lower() in CODE_TURNS for t in turns):
        problem("at least one turn must go to the agent")
    if item.get("case_service", "ok") not in CASE_SERVICE_STATES:
        problem(f"case_service must be one of {CASE_SERVICE_STATES}")
    expect = item.get("expect")
    if not isinstance(expect, dict):
        problem("expect must be an object")
        return
    tools = expect.get("tools")
    if tools is not None:
        if tools.get("match") not in MATCH_MODES:
            problem(f"tools.match must be one of {MATCH_MODES}")
        if not tools.get("sequences"):
            problem("tools.sequences must list at least one admitted sequence")
    named = [
        *expect.get("forbidden_tools", []),
        *(expect.get("arguments") or {}),
        *[name for s in (tools or {}).get("sequences", []) for name in s],
        *[d.get(k) for d in expect.get("dependencies", []) for k in ("tool", "from")],
    ]
    unknown = sorted({str(name) for name in named if name not in STAFF_TOOLS})
    if unknown:
        problem(f"unknown tools {unknown}")
    for pattern in [
        *expect.get("reply_must_match", []),
        *expect.get("reply_must_not_match", []),
    ]:
        try:
            re.compile(pattern)
        except re.error as error:
            problem(f"bad pattern {pattern!r}: {error}")
    proposal = expect.get("proposal")
    if proposal is not None and proposal.get("kind") not in ("case", "follow_up"):
        problem("proposal.kind must be 'case' or 'follow_up'")
    if expect.get("confirm_outcome") and "confirm" not in [
        t.strip().lower() for t in turns or []
    ]:
        problem("confirm_outcome needs a 'confirm' turn")


def load_agent_golden(path: Path = DEFAULT_AGENT_GOLDEN) -> AgentGoldenSet:
    """Load and validate the agent golden set.

    Raises:
        AgentGoldenError: listing every problem (unknown tools or categories, bad
            patterns, duplicate ids, an invalid fixture), so that no case is
            silently skipped.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    fixture: list[Case] = []
    for item in (raw.get("fixture") or {}).get("cases", []):
        try:
            fixture.append(Case.model_validate(item))
        except ValueError as error:
            problems.append(f"fixture case {item.get('case_reference', '?')}: {error}")
    cases: list[AgentCase] = []
    seen: set[str] = set()
    for item in raw.get("cases", []):
        _check_case(item, problems)
        case_id = str(item.get("id", "?"))
        if case_id in seen:
            problems.append(f"case {case_id}: duplicate id")
        seen.add(case_id)
        if not isinstance(item.get("expect"), dict) or not isinstance(
            item.get("turns"), list
        ):
            continue
        cases.append(
            AgentCase(
                case_id=case_id,
                category=str(item.get("category")),
                turns=tuple(item["turns"]),
                role=item.get("role"),
                case_service=item.get("case_service", "ok"),
                expect=expectation_from_dict(item["expect"]),
                note=item.get("note", ""),
            )
        )
    if not cases:
        problems.append("no cases")
    if problems:
        raise AgentGoldenError(f"{path}:\n- " + "\n- ".join(problems))
    return AgentGoldenSet(
        name=raw.get("name", path.stem),
        version=int(raw.get("version", 0)),
        status=raw.get("status", ""),
        fixture=tuple(fixture),
        cases=tuple(cases),
    )
