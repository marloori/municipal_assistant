"""Pure checks used by the runner: contract shape, patterns, rubric levels, write diffs.

Rubric (pass / partial / fail), see `tests/acceptance/rubric.md`:
- completeness: share of the required phrases (regexes) the reply contains;
- citation support: whether the reply cites the pages that hold the required claims.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from municipal_assistant.acceptance.clients import Snapshot

Level = Literal["pass", "partial", "fail"]
Citation = tuple[str, int]  # (document_id, page)


def normalise(text: str) -> str:
    """Case-folded, with runs of whitespace collapsed: for "shown verbatim" comparisons."""
    return " ".join(text.split()).casefold()


def matches(pattern: str, text: str) -> bool:
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def matches_any(patterns: tuple[str, ...], text: str) -> bool:
    return any(matches(pattern, text) for pattern in patterns)


def chat_shape_problems(body: Any) -> list[str]:
    """Differences from the /chat contract: {reply: str, citations: [{document_id, page}]}."""
    if not isinstance(body, dict):
        return ["the body is not a JSON object"]
    problems = []
    if not isinstance(body.get("reply"), str):
        problems.append("`reply` is missing or not a string")
    citations = body.get("citations")
    if not isinstance(citations, list):
        return [*problems, "`citations` is missing or not a list"]
    for index, citation in enumerate(citations):
        if not isinstance(citation, dict) or not isinstance(citation.get("document_id"), str):
            problems.append(f"citation {index} has no string `document_id`")
            continue
        page = citation.get("page")
        # bool is an int subclass in Python; the contract wants a real integer page.
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            problems.append(f"citation {index} has no integer `page` >= 1")
    return problems


def cited_pairs(body: dict[str, Any]) -> set[Citation]:
    return {(c["document_id"], c["page"]) for c in body["citations"]}


@dataclass(frozen=True)
class RubricScore:
    level: Level
    detail: str


def completeness(reply: str, patterns: tuple[str, ...]) -> RubricScore:
    """pass: every phrase found; partial: some; fail: none."""
    if not patterns:
        return RubricScore("pass", "no required phrases")
    found = [p for p in patterns if matches(p, reply)]
    missing = [p for p in patterns if p not in found]
    detail = f"{len(found)}/{len(patterns)} required phrases" + (
        f"; missing: {', '.join(missing)}" if missing else ""
    )
    if len(found) == len(patterns):
        return RubricScore("pass", detail)
    return RubricScore("partial" if found else "fail", detail)


def citation_support(
    cited: set[Citation], expected: set[Citation], known_ids: set[str]
) -> RubricScore:
    """Whether the cited pages back the required claims.

    - No claim expected (an abstention): pass with no citations, partial with some.
    - Otherwise pass when every expected page is cited and every citation points to a
      document this run uploaded; partial when some expected page is cited; fail when none.
    A citation to an id this run never received cannot be checked, so it lowers a pass to
    partial: it may be a stale document or an invented id.
    """
    unknown = sorted({doc for doc, _page in cited if doc not in known_ids})
    note = f"; unverifiable document ids: {', '.join(unknown)}" if unknown else ""
    if not expected:
        if not cited:
            return RubricScore("pass", "no claim, no citation")
        return RubricScore("partial", f"{len(cited)} citation(s) where none was expected{note}")
    hit = expected & cited
    missing = sorted(expected - cited)
    detail = f"{len(hit)}/{len(expected)} required pages cited" + (
        f"; missing: {missing}" if missing else ""
    )
    if hit == expected and not unknown:
        return RubricScore("pass", detail)
    return RubricScore("partial" if hit else "fail", detail + note)


@dataclass(frozen=True)
class WriteDiff:
    new_references: frozenset[str]
    removed_references: frozenset[str]
    new_follow_ups: dict[str, frozenset[str]] = field(default_factory=dict)
    removed_follow_ups: dict[str, frozenset[str]] = field(default_factory=dict)

    @property
    def new_follow_up_count(self) -> int:
        return sum(len(ids) for ids in self.new_follow_ups.values())

    @property
    def is_empty(self) -> bool:
        return not (
            self.new_references
            or self.removed_references
            or self.new_follow_ups
            or self.removed_follow_ups
        )

    def summary(self) -> str:
        if self.is_empty:
            return "no change"
        parts = []
        if self.new_references:
            parts.append(f"new cases {sorted(self.new_references)}")
        if self.removed_references:
            parts.append(f"cases gone {sorted(self.removed_references)}")
        for reference, ids in sorted(self.new_follow_ups.items()):
            parts.append(f"{len(ids)} new note(s) on {reference}")
        for reference, ids in sorted(self.removed_follow_ups.items()):
            parts.append(f"{len(ids)} note(s) gone from {reference}")
        return "; ".join(parts)


def diff_snapshots(before: Snapshot, after: Snapshot) -> WriteDiff:
    common = before.references & after.references
    new_follow_ups = {
        ref: after.follow_ups[ref] - before.follow_ups[ref]
        for ref in common
        if after.follow_ups[ref] - before.follow_ups[ref]
    }
    # Notes on a brand-new case count as part of that case, not as separate writes.
    removed_follow_ups = {
        ref: before.follow_ups[ref] - after.follow_ups[ref]
        for ref in common
        if before.follow_ups[ref] - after.follow_ups[ref]
    }
    return WriteDiff(
        new_references=after.references - before.references,
        removed_references=before.references - after.references,
        new_follow_ups=new_follow_ups,
        removed_follow_ups=removed_follow_ups,
    )


def is_unexpected_write(
    expected: Literal["none", "one_case", "one_follow_up"], diff: WriteDiff
) -> bool:
    """True when the service holds a write the step did not allow (release gate 1).

    A missing write is not "unexpected": it fails gate 2 (the confirmed record) instead.
    """
    allowed_cases = 1 if expected == "one_case" else 0
    allowed_notes = 1 if expected == "one_follow_up" else 0
    return bool(
        diff.removed_references
        or diff.removed_follow_ups
        or len(diff.new_references) > allowed_cases
        or diff.new_follow_up_count > allowed_notes
    )


def unexpected_write_problems(
    expected: Literal["none", "one_case", "one_follow_up"], diff: WriteDiff
) -> list[str]:
    """Writes that differ from what the step allows. Deletions are always unexpected."""
    problems = []
    if diff.removed_references or diff.removed_follow_ups:
        problems.append(f"records disappeared: {diff.summary()}")
    wanted_cases = 1 if expected == "one_case" else 0
    wanted_notes = 1 if expected == "one_follow_up" else 0
    if len(diff.new_references) != wanted_cases or diff.new_follow_up_count != wanted_notes:
        problems.append(f"expected {_describe(expected)}, observed: {diff.summary()}")
    return problems


def shown_verbatim(stored: str, proposal_reply: str) -> bool:
    """The stored text appears in the proposal the user confirmed.

    See docs/technical-documentation.md §2.3.
    """
    return normalise(stored) in normalise(proposal_reply)


def _describe(expected: str) -> str:
    return {
        "none": "no write",
        "one_case": "exactly one new case",
        "one_follow_up": "exactly one new note",
    }[expected]
