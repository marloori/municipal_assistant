"""The fixed golden set and its mapping to Phoenix examples.

`dataset.json` is the reference snapshot (`workshop-2-golden-v1`). Do not edit
a case silently: change the file, bump its `version`, and upload it again.
Phoenix diffs the upload against the latest version by example id (the
`case_id`) and records one new dataset version only if something changed.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

DEFAULT_DATASET_PATH = Path(__file__).with_name("dataset.json")
DATASET_NAME = "municipal-assistant-golden"

Dimension = Literal["information_extraction", "urgency_assessment"]


def load_dataset(path: Path = DEFAULT_DATASET_PATH) -> Mapping[str, Any]:
    dataset = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(dataset, Mapping) or not isinstance(dataset.get("cases"), list):
        raise TypeError("The evaluation dataset must contain a 'cases' list.")
    return dataset


def dimension_for_case(case_id: str) -> Dimension:
    if case_id.startswith("extract-"):
        return "information_extraction"
    if case_id.startswith("urgency-"):
        return "urgency_assessment"
    raise ValueError(
        f"Cannot select an evaluation dimension for case '{case_id}'. "
        "Use an extract- or urgency- case ID."
    )


def dataset_examples(dataset: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Map each case to a Phoenix example with a stable id (its `case_id`)."""
    examples: list[dict[str, Any]] = []
    seen: set[str] = set()
    for case in dataset["cases"]:
        if not isinstance(case, Mapping):
            raise TypeError("Every evaluation case must be an object.")
        input_data, expected = case.get("input"), case.get("output")
        metadata = case.get("metadata")
        if not isinstance(input_data, Mapping) or not isinstance(expected, Mapping):
            raise TypeError("Every case must contain input and output objects.")
        if not isinstance(metadata, Mapping):
            raise TypeError("Every case must contain a metadata object.")
        text, case_id = input_data.get("text"), metadata.get("case_id")
        if not isinstance(text, str) or not text:
            raise ValueError("Every case must contain non-empty input.text.")
        if not isinstance(case_id, str) or not case_id:
            raise ValueError("Every case must contain metadata.case_id.")
        if case_id in seen:
            raise ValueError(f"Duplicate case_id: {case_id}")
        seen.add(case_id)
        examples.append(
            {
                # Stable id: lets Phoenix patch an edited case instead of
                # deleting it and adding a new one.
                "id": case_id,
                "input": {"text": text},
                "output": dict(expected),
                "metadata": dict(metadata) | {"dimension": dimension_for_case(case_id)},
            }
        )
    return examples
