"""The model boundary, through the application's own client (L2 ch6).

API errors are raised, not turned into empty strings, so pytest shows the
cause: authentication (key), connection (network), bad request (model name).
"""

import pytest

from municipal_assistant.llm.client import LLMClient

pytestmark = pytest.mark.integration


async def test_model_connection(llm_client: LLMClient) -> None:
    result = await llm_client.generate(
        instructions="Respond with one short word.",
        input=[{"role": "user", "content": "Confirm that the connection works."}],
        max_output_tokens=300,  # reasoning tokens count against this limit
    )
    assert result.text != ""
    assert result.status == "completed", result.incomplete_reason
    # L2 ch2: the served model must be the one requested.
    assert result.model.startswith(result.requested_model), result.model
    assert result.input_tokens and result.output_tokens
