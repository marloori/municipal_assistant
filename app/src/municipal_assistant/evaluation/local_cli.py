"""Local golden-set evaluation: prints the full result as JSON.

    uv run municipal-assistant-eval > evaluation-results/run.json

Exit code: 0 all cases passed, 1 some failed, 2 configuration or API error.
"""

import asyncio
import json
import sys

from pydantic import ValidationError

from municipal_assistant.chat.service import ChatError, ChatService
from municipal_assistant.config import get_settings
from municipal_assistant.evaluation.provenance import collect_provenance
from municipal_assistant.evaluation.runner import run_evaluation
from municipal_assistant.evaluation.scorers import (
    extraction_fields_match,
    urgency_level_matches,
)
from municipal_assistant.evaluation.task import EvaluationTask
from municipal_assistant.llm.client import LLMConfigurationError
from municipal_assistant.prompts.loader import load_prompt

EVALUATORS = {
    "information_extraction": {"fields_match": extraction_fields_match},
    "urgency_assessment": {"level_match": urgency_level_matches},
}


async def _run() -> dict:
    settings = get_settings()
    service = ChatService.from_settings(settings)
    try:
        return await run_evaluation(
            task=EvaluationTask(service).run_task,
            evaluators=EVALUATORS,
            provenance=collect_provenance(settings, load_prompt("chat_system")),
        )
    finally:
        await service.aclose()


def main() -> int:
    try:
        result = asyncio.run(_run())
    except (ValidationError, LLMConfigurationError) as exc:
        print(f"Error [configuration]: {exc}", file=sys.stderr)
        return 2
    except ChatError as exc:
        cause = f" ({exc.__cause__})" if exc.__cause__ else ""
        print(f"Error [{exc.kind}]: {exc.user_message}{cause}", file=sys.stderr)
        return 2

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
