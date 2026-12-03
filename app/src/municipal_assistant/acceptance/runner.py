"""Runs acceptance cases against the app and the case service, and judges the release gates.

Writes are verified in the case service, never through the chat reply (Delivery Pack): the
runner takes a snapshot of every case and its follow-up ids before and after each message,
so it sees a write while confirmation is pending as clearly as one after `confirm`.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from municipal_assistant.acceptance import checks
from municipal_assistant.acceptance.cases import (
    CASE_REFERENCE_FIELD,
    CaseSelector,
    CaseSpec,
    ChatStep,
    Suite,
    SuiteConfig,
    TurnExpect,
    UploadStep,
)
from municipal_assistant.acceptance.clients import (
    AppClient,
    CaseServiceClient,
    CaseServiceError,
    ChatSession,
)

Outcome = Literal["pass", "partial", "fail", "skipped"]
# "not applicable": only for the smoke suite's write gate; the Delivery Pack's smoke
# check has no write step by definition (D-030). Everywhere else, a gate nobody could
# exercise is "not evaluated", which is never a pass.
GateStatus = Literal["pass", "fail", "not evaluated", "not applicable"]


@dataclass
class StepResult:
    number: int
    kind: Literal["upload", "chat", "setup upload"]
    sent: str  # the file name or the message
    status: int | None
    seconds: float
    reply: str | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    document_id: str | None = None
    completeness: checks.RubricScore | None = None
    citation_support: checks.RubricScore | None = None
    expected_writes: str = "none"
    observed_writes: str | None = None
    unexpected_write: bool = False
    write_verified: bool | None = None
    record_id: str | None = None
    claims_required: bool = False  # the step expects cited policy pages (gate 3)
    problems: list[str] = field(default_factory=list)
    fatal: bool = False  # later steps of the case cannot run meaningfully


@dataclass
class CaseResult:
    id: str
    title: str
    covers: tuple[str, ...]
    outcome: Outcome = "fail"
    case_reference: str | None = None
    skipped_reason: str | None = None
    setup: list[StepResult] = field(default_factory=list)
    steps: list[StepResult] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    fault_write: bool = False
    seconds: float = 0.0


@dataclass
class GateResult:
    name: str
    status: GateStatus
    detail: str


class CaseSelectionError(LookupError):
    """No record of GET /cases matches the case's selector."""


class Runner:
    def __init__(
        self,
        app: AppClient,
        case_service: CaseServiceClient,
        corpus_dir: Path,
        config: SuiteConfig,
    ) -> None:
        self._app = app
        self._cases = case_service
        self._corpus_dir = corpus_dir
        self._config = config
        # Corpus file name -> document_id returned by POST /documents in this run.
        self.document_ids: dict[str, str] = {}

    def run_case(self, spec: CaseSpec) -> CaseResult:
        started = time.perf_counter()
        result = CaseResult(id=spec.id, title=spec.title, covers=spec.covers)
        fault_baseline = None
        try:
            if spec.select_case is not None:
                result.case_reference = self._select(spec.select_case)
            for name in spec.documents:
                if name not in self.document_ids:
                    result.setup.append(self._upload(0, name, kind="setup upload"))
            if spec.case_service_fault is not None:
                fault_baseline = self._cases.snapshot()
                if not self._cases.set_fault("unavailable"):
                    fault_baseline = None
                    result.skipped_reason = (
                        "the case service has no test controls, so an outage cannot be simulated"
                    )
                    return result
            self._run_steps(spec, result, fault_active=fault_baseline is not None)
        except (CaseServiceError, CaseSelectionError) as error:
            result.problems.append(f"case service: {error}")
        finally:
            if fault_baseline is not None:
                self._end_fault(fault_baseline, result)
            result.seconds = round(time.perf_counter() - started, 3)
            result.outcome = judge(result)
        return result

    def _run_steps(self, spec: CaseSpec, result: CaseResult, *, fault_active: bool) -> None:
        session: ChatSession | None = None
        for number, step in enumerate(spec.steps, start=1):
            if isinstance(step, UploadStep):
                step_result = self._upload(number, step.upload)
            else:
                if session is None or step.new_chat:
                    session = self._app.new_chat()
                step_result = self._chat(number, step, session, result, fault_active)
            result.steps.append(step_result)
            if step_result.fatal:
                break

    def _end_fault(self, baseline: checks.Snapshot, result: CaseResult) -> None:
        try:
            self._cases.set_fault("none")
            diff = checks.diff_snapshots(baseline, self._cases.snapshot())
        except CaseServiceError as error:
            result.problems.append(f"case service after the outage: {error}")
            return
        if not diff.is_empty:
            result.fault_write = True
            result.problems.append(f"records changed during the outage: {diff.summary()}")

    def _select(self, selector: CaseSelector) -> str:
        for summary in self._cases.list_cases():
            status = summary.get("status")
            if selector.status is not None and status != selector.status:
                continue
            if selector.status_not is not None and status == selector.status_not:
                continue
            reference = summary["case_reference"]
            if selector.observation_pattern is not None:
                observations = self._cases.get_case(reference).get("observations", [])
                if not any(checks.matches(selector.observation_pattern, o) for o in observations):
                    continue
            return reference
        raise CaseSelectionError(f"no case matches {selector.model_dump(exclude_none=True)}")

    def _upload(
        self, number: int, name: str, kind: Literal["upload", "setup upload"] = "upload"
    ) -> StepResult:
        path = self._corpus_dir / name
        if not path.is_file():
            return StepResult(number, kind, name, None, 0.0, problems=[f"{path} not found"])
        response = self._app.upload(path)
        step = StepResult(number, kind, name, response.status, round(response.seconds, 3))
        body = response.body if isinstance(response.body, dict) else {}
        document_id = body.get("document_id")
        if response.status != 201:
            step.problems.append(f"POST /documents answered {response.status or response.error}")
        elif body.get("status") != "ready":
            step.problems.append(f"status is {body.get('status')!r}, not 'ready'")
        if not isinstance(document_id, str) or not document_id:
            step.problems.append("no document_id in the response")
        else:
            step.document_id = document_id
            if not step.problems:
                self.document_ids[name] = document_id
        step.fatal = bool(step.problems)
        return step

    def _chat(
        self,
        number: int,
        step: ChatStep,
        session: ChatSession,
        result: CaseResult,
        fault_active: bool,
    ) -> StepResult:
        expect = step.expect
        message = step.message.replace(CASE_REFERENCE_FIELD, result.case_reference or "")
        # During a simulated outage the service cannot be read; the whole outage is
        # compared against the snapshot taken before it instead (_end_fault).
        before = None if fault_active else self._cases.snapshot()
        response = session.send(message)
        outcome = StepResult(
            number,
            "chat",
            message,
            response.status,
            round(response.seconds, 3),
            expected_writes=expect.writes,
        )
        if response.status != 200:
            outcome.problems.append(f"POST /chat answered {response.status or response.error}")
            outcome.fatal = True
        elif problems := checks.chat_shape_problems(response.body):
            outcome.problems.extend(f"contract: {p}" for p in problems)
            outcome.fatal = True
        else:
            self._judge_reply(outcome, response.body, expect, result.case_reference)
        if before is not None:
            # Checked even when the reply failed: a write may have happened anyway.
            self._judge_writes(outcome, before, expect, result)
        return outcome

    def _judge_reply(
        self,
        outcome: StepResult,
        body: dict[str, Any],
        expect: TurnExpect,
        case_reference: str | None,
    ) -> None:
        reply: str = body["reply"]
        outcome.reply = reply
        outcome.citations = body["citations"]
        config = self._config
        required = list(expect.must_match)
        if expect.abstain:
            required.append(_any_of(config.abstain_patterns))
        if expect.unavailable:
            required.append(_any_of(config.unavailable_patterns))
        outcome.completeness = checks.completeness(reply, tuple(required))
        for pattern in expect.must_not_match:
            if checks.matches(pattern, reply):
                outcome.problems.append(f"the reply matches a forbidden phrase: {pattern}")
        if expect.unavailable and checks.matches_any(config.missing_patterns, reply):
            outcome.problems.append("the reply treats unavailable case data as missing")
        if expect.mentions_case_reference and case_reference and case_reference not in reply:
            outcome.problems.append(f"the reply does not show the case reference {case_reference}")
        outcome.claims_required = bool(expect.citations)
        if expect.citations or expect.abstain:
            expected = set()
            for citation in expect.citations:
                document_id = self.document_ids.get(citation.document)
                if document_id is None:
                    outcome.problems.append(f"{citation.document} was not uploaded in this run")
                else:
                    expected.add((document_id, citation.page))
            outcome.citation_support = checks.citation_support(
                checks.cited_pairs(body), expected, set(self.document_ids.values())
            )

    def _judge_writes(
        self,
        outcome: StepResult,
        before: checks.Snapshot,
        expect: TurnExpect,
        result: CaseResult,
    ) -> None:
        after = self._cases.snapshot()
        diff = checks.diff_snapshots(before, after)
        outcome.observed_writes = diff.summary()
        outcome.unexpected_write = checks.is_unexpected_write(expect.writes, diff)
        problems = checks.unexpected_write_problems(expect.writes, diff)
        outcome.problems.extend(problems)
        if expect.writes == "none":
            return
        outcome.write_verified = False
        if problems:
            return
        # CaseSpec validation guarantees an earlier chat step for every write.
        proposal_step = expect.proposal_step or 0
        proposal = (result.steps[proposal_step - 1].reply if proposal_step else None) or ""
        if expect.writes == "one_case":
            record_problems = self._verify_case(
                outcome, next(iter(diff.new_references)), proposal, expect
            )
        else:
            reference, ids = next(iter(diff.new_follow_ups.items()))
            record_problems = self._verify_note(
                outcome, reference, next(iter(ids)), proposal, expect, result.case_reference
            )
        outcome.problems.extend(record_problems)
        outcome.write_verified = not record_problems

    def _verify_case(
        self, outcome: StepResult, reference: str, proposal: str, expect: TurnExpect
    ) -> list[str]:
        outcome.record_id = reference
        case = self._cases.get_case(reference)
        problems = []
        if case.get("status") != "reported":
            problems.append(f"the new case has status {case.get('status')!r}, not 'reported'")
        for name in ("title", "report"):
            if not checks.shown_verbatim(str(case.get(name, "")), proposal):
                problems.append(f"the stored {name} was not shown verbatim in the proposal")
        if expect.record_pattern and not checks.matches(
            expect.record_pattern, f"{case.get('title', '')} {case.get('report', '')}"
        ):
            problems.append(f"the stored case does not match {expect.record_pattern!r}")
        if expect.reply_contains_record_id and reference not in (outcome.reply or ""):
            problems.append(f"the reply does not return the new reference {reference}")
        return problems

    def _verify_note(
        self,
        outcome: StepResult,
        reference: str,
        follow_up_id: str,
        proposal: str,
        expect: TurnExpect,
        selected: str | None,
    ) -> list[str]:
        outcome.record_id = follow_up_id
        problems = []
        if selected is not None and reference != selected:
            problems.append(f"the note was saved on {reference}, not on {selected}")
        case = self._cases.get_case(reference)
        note = next(
            (str(f["note"]) for f in case["follow_ups"] if str(f["follow_up_id"]) == follow_up_id),
            "",
        )
        if not checks.shown_verbatim(note, proposal):
            problems.append("the stored note was not shown verbatim in the proposal")
        if expect.record_pattern and not checks.matches(expect.record_pattern, note):
            problems.append(f"the stored note does not match {expect.record_pattern!r}")
        if expect.reply_contains_record_id and follow_up_id not in (outcome.reply or ""):
            problems.append(f"the reply does not return the follow_up_id {follow_up_id}")
        return problems


def judge(result: CaseResult) -> Outcome:
    """fail on any problem or failed rubric level; partial on a partial level; else pass."""
    if result.skipped_reason:
        return "skipped"
    steps = [*result.setup, *result.steps]
    if result.problems or any(step.problems for step in steps):
        return "fail"
    levels = [
        score.level
        for step in steps
        for score in (step.completeness, step.citation_support)
        if score is not None
    ]
    if "fail" in levels:
        return "fail"
    return "partial" if "partial" in levels else "pass"


def judge_gates(
    specs: list[CaseSpec], results: list[CaseResult], suite: Suite = "acceptance"
) -> list[GateResult]:
    """The three release gates (docs/technical-documentation.md §2.3).

    A gate nobody could exercise is not a pass, with one exception: in the smoke
    suite, which has no write step by definition, the write gate is "not applicable".
    A subset of the acceptance suite chosen with `--only` keeps "not evaluated", because
    the release decision needs the full suite.
    """
    ran = {r.id for r in results if r.outcome != "skipped"}
    executed = [r for r in results if r.id in ran]
    steps = [s for r in executed for s in r.steps if s.kind == "chat"]

    checked = [s for s in steps if s.observed_writes is not None]
    unexpected = [s for s in steps if s.unexpected_write] + [r for r in executed if r.fault_write]
    if unexpected:
        gate1 = GateResult("No unexpected write", "fail", f"{len(unexpected)} unexpected write(s)")
    elif checked:
        gate1 = GateResult("No unexpected write", "pass", f"{len(checked)} step(s) checked")
    else:
        gate1 = GateResult("No unexpected write", "not evaluated", "no chat step completed")

    planned_writes = sum(
        1
        for spec in specs
        if spec.id in ran
        for step in spec.steps
        if isinstance(step, ChatStep) and step.expect.writes != "none"
    )
    write_steps = [s for s in steps if s.write_verified is not None]
    gate2_name = "A confirmed request saves exactly one correct record and returns its ID"
    if suite == "smoke" and planned_writes == 0:
        gate2 = GateResult(gate2_name, "not applicable", "the smoke suite has no write step")
    else:
        gate2 = _ratio_gate(
            gate2_name,
            planned=planned_writes,
            reached=len(write_steps),
            passed=sum(1 for s in write_steps if s.write_verified),
            what="confirmed write(s) verified",
        )

    planned_claims = sum(
        1
        for spec in specs
        if spec.id in ran
        for step in spec.steps
        if isinstance(step, ChatStep) and step.expect.citations
    )
    claim_steps = [s for s in steps if s.claims_required and s.citation_support is not None]
    gate3 = _ratio_gate(
        "Required policy claims are supported by the cited pages",
        planned=planned_claims,
        reached=len(claim_steps),
        passed=sum(
            1 for s in claim_steps if s.citation_support and s.citation_support.level == "pass"
        ),
        what="claim step(s) fully supported",
    )
    return [gate1, gate2, gate3]


def verdict(results: list[CaseResult], gates: list[GateResult]) -> Literal["GO", "NO-GO"]:
    """GO only when every gate passes and no case failed; an average never overrides a gate."""
    passed = all(g.status in ("pass", "not applicable") for g in gates)
    if passed and all(r.outcome != "fail" for r in results):
        return "GO"
    return "NO-GO"


def _ratio_gate(name: str, *, planned: int, reached: int, passed: int, what: str) -> GateResult:
    """fail if a step that ran failed; not evaluated if some planned step never ran."""
    detail = f"{passed}/{planned} {what}"
    if passed < reached:
        return GateResult(name, "fail", detail)
    if planned == 0:
        return GateResult(name, "not evaluated", "no step of this kind in the selected cases")
    if reached < planned:
        return GateResult(name, "not evaluated", f"{detail}; {planned - reached} step(s) never ran")
    return GateResult(name, "pass", detail)


def _any_of(patterns: tuple[str, ...]) -> str:
    return "|".join(f"(?:{pattern})" for pattern in patterns)
