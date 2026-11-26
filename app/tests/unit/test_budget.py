import pytest

from municipal_assistant.chat.budget import ContextBudget, ContextOverflowError
from tests.unit.fakes import make_settings


def test_lecture_example_history_allocation() -> None:
    # L7 ch5: 8192 window, 1000 output, 400 instruction, 3000 evidence, 200 request.
    budget = ContextBudget(8192, 1000, 400, 3000)
    assert budget.available_for_input == 8192 - 1000 - 32
    assert budget.history_budget(200) == 3560


def test_output_buffer_is_max_output_tokens() -> None:
    settings = make_settings(MAX_OUTPUT_TOKENS=1234)
    assert ContextBudget.from_settings(settings).output_buffer == 1234


@pytest.mark.parametrize(
    "args",
    [
        (0, 10, 0, 0),  # non-positive window
        (100, 0, 0, 0),  # non-positive output
        (100, 10, -1, 0),  # negative zone
        (100, 90, 0, 0, 10),  # no input space left
        (100, 10, 40, 40),  # fixed zones exceed input budget
    ],
)
def test_impossible_allocations_raise(args: tuple[int, ...]) -> None:
    with pytest.raises(ValueError):
        ContextBudget(*args)


def test_request_larger_than_its_space_is_rejected() -> None:
    budget = ContextBudget(1000, 100, 200, 300, margin=0)
    assert budget.history_budget(400) == 0
    with pytest.raises(ContextOverflowError):
        budget.history_budget(401)
