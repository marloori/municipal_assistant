"""The long-lived objects the API needs, built once at start-up and replaceable in tests."""

import logging
import os
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from psycopg_pool import ConnectionPool
from qdrant_client import QdrantClient

from municipal_assistant.agent.budget import TurnBudget
from municipal_assistant.agent.chat_state import ChatSessions
from municipal_assistant.agent.confirm import ConfirmFlow
from municipal_assistant.agent.letter import LetterPrompts
from municipal_assistant.agent.loop import Agent
from municipal_assistant.agent.model import ChatModel
from municipal_assistant.agent.openai_model import UnavailableModel, build_chat_model
from municipal_assistant.agent.policy_search import PolicySearch
from municipal_assistant.agent.prompt import AgentPrompts
from municipal_assistant.agent.proposals import ProposalStore
from municipal_assistant.agent.tools import Toolbox
from municipal_assistant.cases.client import CaseClient
from municipal_assistant.config import Settings
from municipal_assistant.db.audit import AuditLog, AuditStore
from municipal_assistant.db.connection import PoolCheck, create_pool
from municipal_assistant.db.notices import NoticeRepository, NoticeStore
from municipal_assistant.db.users import UserRepository, UserStore
from municipal_assistant.ingestion.embeddings import DenseEmbedder, OpenAICompatibleEmbedder
from municipal_assistant.ingestion.guardrail import Guardrail
from municipal_assistant.ingestion.index import ChunkIndex, collection_name
from municipal_assistant.ingestion.ocr import OcrEngine, RapidOcrEngine
from municipal_assistant.ingestion.pdf_checks import UploadLimits
from municipal_assistant.prompts.loader import load_prompt
from municipal_assistant.retrieval.search import RetrievalConfig, Retriever

logger = logging.getLogger(__name__)


class Checkable(Protocol):
    def check(self) -> None: ...


@dataclass
class Services:
    ocr: OcrEngine | None
    embedder: DenseEmbedder
    index: ChunkIndex
    storage_dir: Path
    limits: UploadLimits = field(default_factory=UploadLimits)
    max_tokens: int = 350
    overlap_share: float = 0.12
    # Longest processing of one upload, counted once it holds the ingest lock (D-024).
    ingest_max_s: float = 180.0
    # Uploads are processed one at a time: OCR is CPU-bound, and serialising keeps
    # two uploads of the same file from being indexed twice.
    ingest_lock: threading.Lock = field(default_factory=threading.Lock)
    # Users, roles and the audit log (Step 4). None means "not available": sign-in
    # answers 503, protected endpoints 401, and the contract endpoints still work.
    users: UserStore | None = None
    audit: AuditStore | None = None
    # Acknowledgements of the information notice (D-023). None: the UI-only
    # endpoints answer 503; the contract endpoints do not need it.
    notices: NoticeStore | None = None
    database: Checkable | None = None
    pool: ConnectionPool | None = None
    # The external case service (Step 6). None: not configured; case endpoints answer 503.
    # Not part of readiness: its outage is a state the chat reports ("unavailable"), D-025.
    cases: CaseClient | None = None
    # Chat (Step 6, D-029): the agent, the pending write proposals and the chat state.
    # None: no chat configured; /chat answers 503.
    agent: Agent | None = None
    # The LLM guardrail at ingestion (D-050). None: off (the default).
    guardrail: Guardrail | None = None
    proposals: ProposalStore = field(default_factory=ProposalStore)
    chat_sessions: ChatSessions = field(default_factory=ChatSessions)

    def confirm_flow(self) -> ConfirmFlow:
        """The deterministic confirm flow over this app's proposals and case service (D-026)."""
        return ConfirmFlow(self.proposals, self.cases)

    # Models and settings in effect, written into audit records.
    model_config: dict = field(default_factory=dict)

    def readiness_problems(self) -> list[str]:
        """Empty when the app can serve requests; otherwise what is wrong, safe to show."""
        problems = []
        checks: list[tuple[str, object]] = [
            ("vector index", self.index),
            ("embedding service", self.embedder),
            ("database", self.database),
        ]
        for name, component in checks:
            check = getattr(component, "check", None)
            if check is None:
                continue
            try:
                check()
            except Exception:  # any failure means "not ready"; the cause goes to the log only
                logger.warning("Readiness check failed: %s", name, exc_info=True)
                problems.append(f"{name} unavailable")
        if self.ocr is None:
            problems.append("OCR engine not loaded")
        return problems

    def close(self) -> None:
        if self.pool is not None:
            self.pool.close()
        if self.cases is not None:
            self.cases.close()

    def pdf_path(self, document_id: str) -> Path:
        """Where the original PDF is kept; the id is validated by the caller, never a client name."""
        return self.storage_dir / f"{document_id}.pdf"

    def store_pdf(self, document_id: str, data: bytes) -> None:
        """Keep the original PDF for provenance ("open the cited page"), written atomically."""
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        target = self.pdf_path(document_id)
        if target.exists():
            return
        handle, temporary = tempfile.mkstemp(dir=self.storage_dir, suffix=".part")
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        Path(temporary).replace(target)


def build_services(settings: Settings) -> Services:
    """Real services from the settings (Ollama or vLLM, Qdrant, RapidOCR)."""
    embedder = OpenAICompatibleEmbedder(
        settings.embedding_base_url,
        settings.embedding_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_batch_size,
        settings.embedding_timeout_s,
        query_instruction=settings.embedding_query_instruction,
    )
    index = ChunkIndex(
        QdrantClient(url=settings.qdrant_url), collection_name(settings.embedding_model)
    )
    # wait=False: the app starts even if PostgreSQL is not up yet; /health reports it.
    pool = create_pool(settings, wait=False)
    token = settings.case_service_token.get_secret_value()
    cases = None
    if token:
        cases = CaseClient(
            settings.case_service_url, token, timeout_s=settings.case_service_timeout_s
        )
    else:
        logger.warning("CASE_SERVICE_TOKEN is not set: case lookups and writes are unavailable.")
    retrieval = RetrievalConfig.from_settings(settings)
    search = PolicySearch(Retriever(index, embedder, retrieval), index.exists, k=retrieval.k)
    # The prompt files named in the environment (D-038): a missing file stops the start-up.
    prompts = AgentPrompts.from_settings(settings)
    logger.info("Agent prompts: %s", ", ".join(p.ref for p in prompts.all()))
    chat_model = build_chat_model(settings)
    guardrail = build_guardrail(settings, chat_model)
    agent = Agent(
        chat_model,
        Toolbox(search, cases),
        max_iterations=settings.chat_max_iterations,
        deadline_s=settings.chat_deadline_s,
        model_timeout_s=settings.chat_model_timeout_s,
        # fails at start-up if it cannot fit (D-031)
        budget=TurnBudget.from_settings(settings, prompts),
        prompts=prompts,
        letter_prompts=LetterPrompts.load(),  # read now: a missing file stops the start-up
        phase2_history=settings.chat_phase2_history,
    )
    return Services(
        ocr=RapidOcrEngine(settings.ocr_model_dir),
        embedder=embedder,
        index=index,
        storage_dir=settings.document_storage_dir,
        max_tokens=settings.chunk_max_tokens,
        overlap_share=settings.chunk_overlap_share,
        ingest_max_s=settings.ingest_max_s,
        users=UserRepository(pool),
        audit=AuditLog(pool),
        notices=NoticeRepository(pool),
        database=PoolCheck(pool),
        pool=pool,
        cases=cases,
        agent=agent,
        guardrail=guardrail,
        model_config=model_config(settings, prompts),
    )


def build_guardrail(settings: Settings, chat_model: ChatModel) -> Guardrail | None:
    """The LLM guardrail at ingestion (D-050), or None when `GUARDRAIL_ENABLED` is off.

    Raises:
        ValueError: The guardrail is on but no chat model is configured. Failing closed
            would then withhold every chunk of every upload, so the app refuses to start.
    """
    if not settings.guardrail_enabled:
        return None
    if isinstance(chat_model, UnavailableModel):
        raise ValueError("GUARDRAIL_ENABLED needs a chat model: set LLM_MODEL.")
    guardrail = Guardrail(
        chat_model,
        threshold=settings.guardrail_threshold,
        timeout_s=settings.chat_model_timeout_s,
    )
    logger.info("Guardrail on: %s, threshold %.2f", guardrail.prompt_ref, guardrail.threshold)
    return guardrail


def model_config(settings: Settings, prompts: AgentPrompts | None = None) -> dict:
    """The models, prompts and retrieval settings in effect, for audit records (never secrets)."""
    prompts = prompts or AgentPrompts.from_settings(settings)
    return {
        "embedding_model": settings.embedding_model,
        "llm_model": settings.llm_model,
        "chunk_max_tokens": settings.chunk_max_tokens,
        "ingest_max_s": settings.ingest_max_s,
        "chat_prompts": prompts.refs(),  # the prompt file versions in use (D-038)
        "chat_phase2_history": settings.chat_phase2_history,  # D-049
        "guardrail": (  # D-050
            {"threshold": settings.guardrail_threshold, "prompt": load_prompt("guardrail").ref}
            if settings.guardrail_enabled
            else None
        ),
        "retrieval": asdict(RetrievalConfig.from_settings(settings)),
    }
