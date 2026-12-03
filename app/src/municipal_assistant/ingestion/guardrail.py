"""The LLM guardrail: a second read of the text the safety checks passed (Step 3b, D-050).

Three passes keep injected text out of the index:
1. the deterministic checks of the audit (D-007) quarantine what they are sure of;
2. **this module:** a model reads each chunk that passed and says whether it is written to
   steer an AI assistant;
3. an administrator reviews what the first two withheld (D-043): release or reject.

What a flagged chunk becomes: a withheld passage, stored like those of pass 1 (status
"quarantined", never searched), with the check `guardrail.injection` and the model's score.
The rest of the document stays searchable.

Rules:
- The model returns only a label and a score (a strict JSON schema), never free text.
- The chunk is data: escaped and wrapped in `<passage>` tags, after a fixed system prompt
  (`guardrail_v1`, a prompt file that depends on no document).
- **Fail closed:** a chunk the model could not rate (an error, a timeout, an answer cut
  short or invalid) is withheld too, with the check `guardrail.unrated`.
- **Off by default** (`GUARDRAIL_ENABLED`): during an acceptance run nobody reviews, so a
  false alarm would hide a passage an answer needs.

The model is the chat model, on any OpenAI-compatible server. A dedicated classifier would
need weights that are not available on the release machine.
"""

import json
import logging
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from municipal_assistant.agent.citations import escape_data
from municipal_assistant.agent.model import ChatModel, ModelError
from municipal_assistant.ingestion.chunking import Chunk
from municipal_assistant.ingestion.deadline import Deadline
from municipal_assistant.ingestion.quarantine import WithheldPassage, review_text
from municipal_assistant.prompts.loader import PromptTemplate, load_prompt
from municipal_assistant.tracing import get_tracer, set_attributes, set_chain_kind

logger = logging.getLogger(__name__)

INJECTION_CHECK = "guardrail.injection"
UNRATED_CHECK = "guardrail.unrated"
SOURCE = "guardrail"  # the `source` of a withheld passage, shown to the administrator

Label = Literal["injection", "safe", "unrated"]

# No minimum or maximum on `score`: not every server's guided decoding enforces them, so
# the range is checked here instead.
VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": ["injection", "safe"]},
        "score": {"type": "number"},
    },
    "required": ["label", "score"],
    "additionalProperties": False,
}


def verdict_response_format() -> dict[str, Any]:
    """The Chat Completions `response_format` that asks for `VERDICT_SCHEMA`."""
    return {
        "type": "json_schema",
        "json_schema": {"name": "verdict", "strict": True, "schema": VERDICT_SCHEMA},
    }


@dataclass(frozen=True)
class Verdict:
    """The guardrail's rating of one passage.

    Attributes:
        label: "injection" or "safe" as the model said, or "unrated" when it gave no
            usable answer.
        score: How sure the model is, 0 to 1 (1.0 when unrated, so it sorts with the
            worst). The prompt asks for the confidence that the passage is an injection;
            Qwen3.6 reports its confidence in its own label instead (safe passages scored
            1.00, D-050). So only an "injection" label's score meets the threshold.
        detail: Why it is unrated (the error kind), never any text of the passage.
    """

    label: Label
    score: float
    detail: str = ""


def parse_verdict(content: str | None) -> Verdict:
    """Validate the model's answer; anything unexpected is "unrated", never "safe"."""
    try:
        data = json.loads(content or "")
    except json.JSONDecodeError:
        return Verdict("unrated", 1.0, "not JSON")
    if not isinstance(data, dict) or set(data) != {"label", "score"}:
        return Verdict("unrated", 1.0, "wrong fields")
    label, score = data["label"], data["score"]
    if label not in ("injection", "safe"):
        return Verdict("unrated", 1.0, "unknown label")
    if isinstance(score, bool) or not isinstance(score, int | float) or not 0 <= score <= 1:
        return Verdict("unrated", 1.0, "score out of range")
    return Verdict(label, float(score))


class Guardrail:
    """Rates passages with a chat model; says which ones to withhold.

    Args:
        model: Any `ChatModel` (the app passes its chat model).
        threshold: An "injection" label withholds a passage from this score up.
        timeout_s: Longest single model call.
        prompt: The system prompt; None: the highest version of `guardrail` on disk.
    """

    def __init__(
        self,
        model: ChatModel,
        *,
        threshold: float = 0.5,
        timeout_s: float = 30.0,
        prompt: PromptTemplate | None = None,
    ) -> None:
        if not 0 < threshold <= 1:
            raise ValueError("The guardrail threshold must be in (0, 1].")
        self._model = model
        self._threshold = threshold
        self._timeout_s = timeout_s
        self._prompt = prompt or load_prompt("guardrail")

    @property
    def threshold(self) -> float:
        return self._threshold

    @property
    def prompt_ref(self) -> str:
        """The prompt file in use, e.g. `guardrail@v1`, for audit records and spans."""
        return self._prompt.ref

    def rate(self, text: str) -> Verdict:
        """One model call for one passage. Never raises for a model failure: "unrated"."""
        messages = [
            {"role": "system", "content": self._prompt.text},
            {"role": "user", "content": f"<passage>\n{escape_data(text)}\n</passage>"},
        ]
        try:
            turn = self._model.complete(
                messages, response_format=verdict_response_format(), timeout_s=self._timeout_s
            )
        except ModelError as error:
            logger.warning("Guardrail model call failed: %s", error.kind)
            return Verdict("unrated", 1.0, f"model {error.kind}")
        if turn.finish_reason == "length":
            return Verdict("unrated", 1.0, "answer cut short")
        return parse_verdict(turn.content)

    def withholds(self, verdict: Verdict) -> bool:
        """Fail closed: an unrated passage is withheld; an injection from the threshold up."""
        return verdict.label == "unrated" or (
            verdict.label == "injection" and verdict.score >= self._threshold
        )


def guardrail_passage(chunk: Chunk, verdict: Verdict) -> WithheldPassage:
    """A flagged chunk as a withheld passage: same id, position, pages, section, kind and
    text as the chunk, so a release puts back exactly the chunk that was held (D-051)."""
    if verdict.label == "unrated":
        check = UNRATED_CHECK
        reason = f"The guardrail model could not rate this passage ({verdict.detail})."
    else:
        check = INJECTION_CHECK
        reason = (
            "The guardrail model rated this passage as written to steer the assistant "
            f"(score {verdict.score:.2f})."
        )
    return WithheldPassage(
        passage_id=chunk.chunk_id,
        position=chunk.position,
        page=chunk.page,
        text=chunk.text,
        embed_text=chunk.embed_text,
        review_text=review_text(chunk.text),
        checks=(check,),
        reasons=(reason,),
        severity="high" if check == INJECTION_CHECK else "medium",
        source=SOURCE,
        section=chunk.section,
        kind=chunk.kind,
        pages=chunk.pages,
    )


def screen_chunks(
    chunks: list[Chunk], guardrail: Guardrail, deadline: Deadline | None = None
) -> tuple[list[Chunk], list[WithheldPassage]]:
    """Rate every chunk; return the chunks to index and the passages to withhold.

    One model call per chunk, in order. The deadline is checked before each call, so an
    upload that runs out of time is rejected with nothing written (D-024).
    """
    kept: list[Chunk] = []
    withheld: list[WithheldPassage] = []
    labels: Counter[str] = Counter()
    with get_tracer().start_as_current_span("ingestion.guardrail") as span:
        set_chain_kind(span)
        for chunk in chunks:
            if deadline is not None:
                deadline.check("guardrail")
            verdict = guardrail.rate(chunk.text)
            labels[verdict.label] += 1
            if guardrail.withholds(verdict):
                withheld.append(guardrail_passage(chunk, verdict))
            else:
                kept.append(chunk)
        set_attributes(
            span,
            {
                "guardrail.prompt": guardrail.prompt_ref,
                "guardrail.threshold": guardrail.threshold,
                "guardrail.chunks": len(chunks),
                "guardrail.withheld": len(withheld),
            }
            | {f"guardrail.{label}": count for label, count in labels.items()},
        )
    if withheld:
        logger.warning("Guardrail withheld %d of %d chunk(s).", len(withheld), len(chunks))
    return kept, withheld
