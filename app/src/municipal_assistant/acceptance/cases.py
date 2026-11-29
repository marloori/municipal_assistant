"""Versioned acceptance cases: JSON files validated into typed, immutable specs.

A case is a list of steps run in order: PDF uploads and chat messages. Each chat step says
what the reply must contain and which writes, if any, the case service must show afterwards.
Messages may contain `{case_reference}`; the runner fills it from a record picked through
GET /cases by `select_case`, because references must never be hardcoded
(docs/technical-documentation.md §2.2).
"""

import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Suite = Literal["acceptance", "smoke"]
WriteExpectation = Literal["none", "one_case", "one_follow_up"]
SUITE_FILE = "suite.json"
CASE_REFERENCE_FIELD = "{case_reference}"


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CitationSpec(_Spec):
    """A page the reply must cite: a corpus file name and a 1-based PDF page."""

    document: str
    page: int = Field(ge=1)


class CaseSelector(_Spec):
    """Picks the first record of GET /cases that matches every given condition."""

    status: str | None = None
    status_not: str | None = None
    observation_pattern: str | None = None  # regex, case-insensitive


class TurnExpect(_Spec):
    """What a chat reply and the case service must show after one message."""

    writes: WriteExpectation = "none"
    # Regexes the reply must match; they make up the completeness rubric.
    must_match: tuple[str, ...] = ()
    # Regexes the reply must not match; any match fails the step.
    must_not_match: tuple[str, ...] = ()
    # The reply says it cannot verify; citations should then be [].
    abstain: bool = False
    # The reply says the case data is unavailable, and never that the case is missing.
    unavailable: bool = False
    # Pages the reply must cite; they make up the citation-support rubric.
    citations: tuple[CitationSpec, ...] = ()
    mentions_case_reference: bool = False
    # For a write: the earlier step whose reply must show the exact stored text (1-based).
    proposal_step: int | None = None
    # For a write: a regex the stored note or report must match.
    record_pattern: str | None = None
    # For a write: the reply must contain the new case reference or follow_up_id.
    reply_contains_record_id: bool = False


class UploadStep(_Spec):
    upload: str  # a file name in the corpus folder


class ChatStep(_Spec):
    message: str
    new_chat: bool = False  # drop the chat cookie first, as a fresh browser would
    expect: TurnExpect = TurnExpect()


Step = UploadStep | ChatStep


class CaseSpec(_Spec):
    id: str = Field(pattern=r"^[A-Z]{2}-\d{2}$")
    title: str
    suite: Suite = "acceptance"
    covers: tuple[str, ...] = Field(min_length=1)
    # Files the case relies on without testing their upload: uploaded first if this run has
    # not uploaded them yet, and timed as set-up.
    documents: tuple[str, ...] = ()
    select_case: CaseSelector | None = None
    # Simulated through the dummy's test controls; skipped when the service has none.
    case_service_fault: Literal["unavailable"] | None = None
    steps: tuple[Step, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _steps_are_consistent(self) -> "CaseSpec":
        for number, step in enumerate(self.steps, start=1):
            if not isinstance(step, ChatStep):
                continue
            if CASE_REFERENCE_FIELD in step.message and self.select_case is None:
                raise ValueError(f"step {number} uses {CASE_REFERENCE_FIELD} without select_case")
            expect = step.expect
            if expect.writes != "none":
                proposal = expect.proposal_step
                if proposal is None or not 1 <= proposal < number:
                    raise ValueError(f"step {number}: a write needs an earlier proposal_step")
                if not isinstance(self.steps[proposal - 1], ChatStep):
                    raise ValueError(f"step {number}: proposal_step must be a chat step")
            for pattern in (*expect.must_match, *expect.must_not_match):
                try:
                    re.compile(pattern)
                except re.error as error:  # not a ValueError, so pydantic would not wrap it
                    raise ValueError(f"step {number}: invalid regex {pattern!r}: {error}") from None
        return self


class SuiteConfig(_Spec):
    """Phrases shared by every case of one version."""

    version: str
    abstain_patterns: tuple[str, ...] = Field(min_length=1)
    unavailable_patterns: tuple[str, ...] = Field(min_length=1)
    missing_patterns: tuple[str, ...] = Field(min_length=1)


class CaseSetError(ValueError):
    """The case folder is not a valid, consistent set of cases."""


def load_suite(folder: Path) -> tuple[SuiteConfig, list[CaseSpec]]:
    """Load `suite.json` and every other `*.json` in `folder`, sorted by case id."""
    config_path = folder / SUITE_FILE
    if not config_path.is_file():
        raise CaseSetError(f"{config_path} not found")
    config = SuiteConfig.model_validate(_read_json(config_path))
    cases = [
        CaseSpec.model_validate(_read_json(path))
        for path in sorted(folder.glob("*.json"))
        if path.name != SUITE_FILE
    ]
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise CaseSetError(f"duplicate case ids in {folder}")
    return config, sorted(cases, key=lambda case: case.id)


def referenced_documents(case: CaseSpec) -> set[str]:
    """Every corpus file a case uploads or relies on."""
    uploads = {step.upload for step in case.steps if isinstance(step, UploadStep)}
    cited = {
        citation.document
        for step in case.steps
        if isinstance(step, ChatStep)
        for citation in step.expect.citations
    }
    return uploads | cited | set(case.documents)


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise CaseSetError(f"{path}: {error}") from error
