"""Task shared by the local and Phoenix evaluations.

Unlike the course version, which called the model directly, each case goes
through `ChatService.reply` on a fresh session: the same prompt, budget,
strict schema and contract validation as the chatbot, and the same
`chat.turn` trace. A contract violation is a failed case, not a crash; an API
failure (key, network, rate limit) is raised, because it says nothing about
the prompt.
"""

import uuid
from collections.abc import Mapping
from typing import Any

from municipal_assistant.chat.service import ChatError, ChatService
from municipal_assistant.llm.client import LLMResult


class EvaluationTask:
    def __init__(self, service: ChatService) -> None:
        self._service = service
        # Every model call made by the run, contract violations included, for
        # the run's token, cost and latency totals.
        self.calls: list[LLMResult] = []

    async def run_task(self, user_input: str) -> dict[str, Any]:
        """Answer one request as a single-turn conversation."""
        session_id = f"eval-{uuid.uuid4().hex}"
        try:
            reply = await self._service.reply(session_id, user_input)
        except ChatError as exc:
            if exc.kind != "invalid_output":
                raise
            if exc.llm is not None:
                self.calls.append(exc.llm)
            return {
                "raw_output": exc.raw_output,
                "contract_valid": False,
                "errors": exc.contract_errors,
            }
        finally:
            await self._service.store.delete(session_id)
        self.calls.append(reply.llm)
        return {
            "raw_output": reply.llm.text,
            "output": dict(reply.output),
            "contract_valid": True,
            "errors": [],
        }

    async def run_dataset_case(self, input: Mapping[str, Any]) -> dict[str, Any]:
        """Phoenix task: one dataset example in, structured output out."""
        text = input.get("text")
        if not isinstance(text, str) or not text.strip():
            return {
                "_contract_valid": False,
                "_errors": ["Dataset input must contain non-empty text."],
            }
        result = await self.run_task(text.strip())
        if not result["contract_valid"]:
            return {
                "_contract_valid": False,
                "_errors": result["errors"],
                "_raw_output": result["raw_output"],
            }
        return result["output"] | {
            "_contract_valid": True,
            "_raw_output": result["raw_output"],
        }
