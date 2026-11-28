"""Evaluation pipeline without network: fake model over the mocked transport,
fake Phoenix client. Live Phoenix runs are checked by hand (see README)."""

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2 as httpx  # the transport openai>=3 is built on (as in L19)
import pytest

from municipal_assistant.assistant_output import (
    ALLOWED_URGENCY_LEVELS,
    ASSISTANT_OUTPUT_SCHEMA,
    EXTRACTION_FIELDS,
    REQUIRED_OUTPUT_FIELDS,
)
from municipal_assistant.chat.service import ChatError, ChatService
from municipal_assistant.evaluation import phoenix_registry
from municipal_assistant.evaluation.dataset import (
    dataset_examples,
    dimension_for_case,
    load_dataset,
)
from municipal_assistant.evaluation.local_cli import EVALUATORS
from municipal_assistant.evaluation.provenance import collect_provenance
from municipal_assistant.evaluation.runner import run_evaluation
from municipal_assistant.evaluation.scorers import (
    extraction_fields_match,
    phoenix_extraction_fields_match,
    urgency_level_matches,
)
from municipal_assistant.evaluation.task import EvaluationTask
from municipal_assistant.prompts.loader import load_prompt
from tests.unit.fakes import FakeOpenRouter, make_settings, response_json

MakeService = Callable[..., ChatService]
DATASET = load_dataset()
EXPECTED = {c["input"]["text"]: c["output"] for c in DATASET["cases"]}


# -- contract and dataset -------------------------------------------------------


def test_enforced_schema_matches_the_validated_contract() -> None:
    schema = ASSISTANT_OUTPUT_SCHEMA
    assert set(schema["properties"]) == REQUIRED_OUTPUT_FIELDS
    assert set(schema["required"]) == REQUIRED_OUTPUT_FIELDS
    fields = schema["properties"]["fields"]
    assert tuple(fields["properties"]) == EXTRACTION_FIELDS
    assert set(fields["required"]) == set(EXTRACTION_FIELDS)
    assert set(schema["properties"]["urgency_level"]["enum"]) == ALLOWED_URGENCY_LEVELS
    # Strict mode: no extra keys anywhere.
    assert schema["additionalProperties"] is False
    assert fields["additionalProperties"] is False


def test_golden_set_is_the_fixed_ten_case_snapshot() -> None:
    assert DATASET["dataset_id"] == "workshop-2-golden-v1"
    ids = [c["metadata"]["case_id"] for c in DATASET["cases"]]
    assert len(ids) == len(set(ids)) == 10
    dimensions = [dimension_for_case(i) for i in ids]
    assert dimensions.count("information_extraction") == 5
    assert dimensions.count("urgency_assessment") == 5
    for case in DATASET["cases"]:
        assert set(case["output"]["fields"]) == set(EXTRACTION_FIELDS)
        assert case["output"]["urgency_level"] in ALLOWED_URGENCY_LEVELS


def test_phoenix_examples_have_stable_ids_and_dimension() -> None:
    examples = dataset_examples(DATASET)
    assert [e["id"] for e in examples] == [
        c["metadata"]["case_id"] for c in DATASET["cases"]
    ]
    first = examples[0]
    assert set(first) == {"id", "input", "output", "metadata"}
    assert first["metadata"]["dimension"] == "information_extraction"
    assert first["input"] == {"text": DATASET["cases"][0]["input"]["text"]}


def test_duplicate_or_unknown_case_ids_are_rejected() -> None:
    case = DATASET["cases"][0]
    with pytest.raises(ValueError, match="Duplicate"):
        dataset_examples({"cases": [case, case]})
    bad = json.loads(json.dumps(case))
    bad["metadata"]["case_id"] = "other-001"
    with pytest.raises(ValueError, match="extract- or urgency-"):
        dataset_examples({"cases": [bad]})


# -- scorers (course logic, unchanged) ---------------------------------------------


def fields(**values: Any) -> dict[str, Any]:
    return {"fields": dict.fromkeys(EXTRACTION_FIELDS) | values}


def test_extraction_normalises_only_presentation() -> None:
    expected = fields(person_name="Claire Dubois", amount=42.5, date="3 April")
    actual = fields(person_name="  claire   DUBOIS ", amount=42.50, date="3 april")
    assert extraction_fields_match(actual, expected)
    assert not extraction_fields_match(fields(person_name="Claire Dubois"), expected)
    # A guessed value where the reference is null is a failure.
    assert not extraction_fields_match(fields(reference_number="X"), fields())


def test_urgency_requires_an_allowed_matching_level() -> None:
    assert urgency_level_matches(
        {"urgency_level": "urgent"}, {"urgency_level": "urgent"}
    )
    assert not urgency_level_matches(
        {"urgency_level": "routine"}, {"urgency_level": "urgent"}
    )


def test_phoenix_evaluators_skip_other_dimensions() -> None:
    evaluator: Any = phoenix_extraction_fields_match
    result = evaluator.evaluate(
        output=fields(),
        expected=fields(),
        metadata={"dimension": "urgency_assessment"},
    )
    assert result["label"] == "not_applicable"


# -- task and local runner ------------------------------------------------------


def golden_responder(wrong: set[str], broken: set[str]) -> Callable:
    """Answer each case with its reference, except `wrong` (bad urgency and
    fields) and `broken` (contract violation) case texts."""

    def respond(body: dict[str, Any]) -> httpx.Response:
        text = body["input"][-1]["content"]
        expected = EXPECTED[text]
        if text in broken:
            raw = "Sorry, plain text."
        else:
            out = {
                "answer": "Grazie, ecco le informazioni richieste.",
                "fields": expected["fields"],
                "urgency_level": expected["urgency_level"],
                "urgency_rationale": expected["urgency_rationale"],
            }
            if text in wrong:
                out["urgency_level"] = (
                    "urgent" if out["urgency_level"] != "urgent" else "routine"
                )
                out["fields"] = dict.fromkeys(EXTRACTION_FIELDS) | {"person_name": "X"}
            raw = json.dumps(out)
        return httpx.Response(200, json=response_json(raw, body["model"]))

    return respond


def case_text(case_id: str) -> str:
    return next(
        c["input"]["text"]
        for c in DATASET["cases"]
        if c["metadata"]["case_id"] == case_id
    )


async def test_local_run_scores_the_real_chat_path(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    wrong = {case_text("extract-002"), case_text("urgency-003")}
    broken = {case_text("urgency-005")}
    fake_api.responder = golden_responder(wrong, broken)
    settings = make_settings()
    service = make_service()

    result = await run_evaluation(
        task=EvaluationTask(service).run_task,
        evaluators=EVALUATORS,
        provenance=collect_provenance(settings, load_prompt("chat_system")),
    )

    # One structured call per case, through the chat service.
    assert len(fake_api.chat_requests) == 10
    assert all(r["text"]["format"]["strict"] for r in fake_api.chat_requests)
    extraction = result["aggregates"]["information_extraction"]
    urgency = result["aggregates"]["urgency_assessment"]
    assert (extraction["total"], extraction["passed"]) == (5, 4)
    assert (urgency["total"], urgency["passed"], urgency["contract_failures"]) == (
        5,
        3,
        1,
    )
    assert not result["passed"]
    failed = {c["case_id"]: c for c in result["cases"] if not c["passed"]}
    assert set(failed) == {"extract-002", "urgency-003", "urgency-005"}
    assert failed["urgency-005"]["contract_valid"] is False
    assert failed["urgency-005"]["errors"]
    # Versioned and timed.
    prompt = load_prompt("chat_system")
    assert result["prompt_version"] == f"chat_system@{prompt.version}"
    assert result["dataset_version"] == 1
    assert result["provenance"]["model"] == settings.model_name
    assert result["duration_seconds"] >= 0
    assert all("latency_seconds" in c for c in result["cases"])


async def test_each_case_is_a_fresh_conversation(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    fake_api.responder = golden_responder(set(), set())
    task = EvaluationTask(make_service())
    await task.run_task(case_text("extract-001"))
    await task.run_task(case_text("extract-002"))
    assert len(fake_api.chat_requests[1]["input"]) == 1  # no history carried over


async def test_api_errors_stop_the_task(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    fake_api.responder = lambda body: httpx.Response(
        401, json={"error": {"message": "x"}}
    )
    with pytest.raises(ChatError) as info:
        await EvaluationTask(make_service()).run_task("hello")
    assert info.value.kind == "authentication"


async def test_phoenix_task_marks_contract_failures(
    make_service: MakeService, fake_api: FakeOpenRouter
) -> None:
    fake_api.responder = golden_responder(set(), {case_text("urgency-001")})
    task = EvaluationTask(make_service())
    ok = await task.run_dataset_case({"text": case_text("extract-001")})
    bad = await task.run_dataset_case({"text": case_text("urgency-001")})
    assert (
        ok["_contract_valid"] is True and ok["fields"]["reference_number"] == "CS-4827"
    )
    assert bad["_contract_valid"] is False and bad["_errors"]


def test_provenance_records_versions_and_time() -> None:
    settings = make_settings(MODEL_NAME="openai/gpt-5-mini")
    provenance = collect_provenance(settings, load_prompt("chat_system"))
    meta = provenance.as_metadata()
    assert meta["prompt_version"] == load_prompt("chat_system").version
    assert meta["model"] == "openai/gpt-5-mini"
    assert str(meta["started_at"]).endswith("+00:00")
    assert meta["git_commit"] is None or len(str(meta["git_commit"])) == 40


# -- Phoenix registry (fake client) ------------------------------------------------


class FakePrompts:
    def __init__(self, latest: Any = None) -> None:
        self.latest = latest
        self.created: list[dict[str, Any]] = []

    async def get(self, *, prompt_identifier: str) -> Any:
        if self.latest is None:
            raise RuntimeError("404 prompt not found")
        return self.latest

    async def create(self, **kwargs: Any) -> Any:
        self.created.append(kwargs)
        self.latest = SimpleNamespace(
            id=f"pv-{len(self.created)}", metadata=kwargs["version"].metadata
        )
        return self.latest


class FakeDatasets:
    def __init__(self) -> None:
        self.versions: list[str] = []
        self.uploads: list[dict[str, Any]] = []
        self.content: Any = None

    async def get_dataset_versions(self, *, dataset: str, limit: int) -> list[dict]:
        if not self.versions:
            raise RuntimeError("404 dataset not found")
        return [{"version_id": self.versions[-1]}]

    async def create_dataset(self, **kwargs: Any) -> Any:
        self.uploads.append(kwargs)
        if kwargs["examples"] != self.content:  # server-side diff, simplified
            self.content = kwargs["examples"]
            self.versions.append(f"dv-{len(self.versions) + 1}")
        return SimpleNamespace(id="ds-1", version_id=self.versions[-1])


def fake_client(**resources: Any) -> Any:
    return SimpleNamespace(**resources)


async def test_prompt_version_is_created_once_per_content() -> None:
    prompts = FakePrompts()
    client = fake_client(prompts=prompts)
    prompt, settings = load_prompt("chat_system"), make_settings()

    first = await phoenix_registry.sync_prompt(client, prompt, settings)
    again = await phoenix_registry.sync_prompt(client, prompt, settings)
    assert first.created_version and not again.created_version
    assert first.version_id == again.version_id == "pv-1"
    assert len(prompts.created) == 1
    version = prompts.created[0]["version"]
    assert version.metadata["content_hash"] == prompt.version

    edited = prompt.__class__(name=prompt.name, text=prompt.text + "\nExtra rule.")
    changed = await phoenix_registry.sync_prompt(client, edited, settings)
    assert changed.created_version and changed.version_id == "pv-2"


async def test_dry_run_never_creates_a_prompt_version() -> None:
    prompts = FakePrompts()
    sync = await phoenix_registry.sync_prompt(
        fake_client(prompts=prompts),
        load_prompt("chat_system"),
        make_settings(),
        create=False,
    )
    assert sync.version_id is None and prompts.created == []


async def test_dataset_upload_versions_only_real_changes(tmp_path: Path) -> None:
    datasets = FakeDatasets()
    client = fake_client(datasets=datasets)

    first = await phoenix_registry.upload_dataset(client, "golden")
    again = await phoenix_registry.upload_dataset(client, "golden")
    assert first.created_version and not again.created_version
    assert first.version_id == again.version_id == "dv-1"
    assert [e["id"] for e in datasets.uploads[0]["examples"]][:2] == [
        "extract-001",
        "extract-002",
    ]

    edited = json.loads(json.dumps(DATASET))
    edited["cases"][0]["output"]["urgency_level"] = "time_sensitive"
    edited["version"] = 2
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(edited), encoding="utf-8")
    changed = await phoenix_registry.upload_dataset(client, "golden", path)
    assert changed.created_version and changed.version_id == "dv-2"
    assert "local version 2" in datasets.uploads[-1]["dataset_description"]
