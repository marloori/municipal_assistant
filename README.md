# Latentia Municipal Assistant

A front-desk assistant for the Civic Services of Latentia (a fictional municipality). Staff can ask questions about municipal policy documents and get answers with page citations. They can check the real status of a housing-repair case, and after explicit confirmation, leave a note or open a new case in the case service.

- **Requirements, architecture and scope:** [docs/technical-documentation.md](docs/technical-documentation.md).
- **User manual:** [docs/user-manual.md](docs/user-manual.md).
- **Where the work stands:** [docs/status.md](docs/status.md).
- **Design decisions:** [docs/decisions.md](docs/decisions.md).
- **Release day:** [docs/release-runbook.md](docs/release-runbook.md).
- **The whole pipeline in plain words:** [docs/rag-for-dummies.md](docs/rag-for-dummies.md).
- **Tracing with Phoenix** (chat, agent, retrieval, ingestion, acceptance runs): [docs/tracing.md](docs/tracing.md).
- **Evaluation** (what measures what; the agent and RAG experiments in Phoenix): [docs/evaluation.md](docs/evaluation.md). To measure a change end to end (ingest the corpus with a new embedding model, rebuild the index, run baseline and candidate experiments, compare them in Phoenix), follow its [step by step section](docs/evaluation.md#step-by-step-measure-a-change). To see which Qdrant collections exist, what they hold and what must be re-ingested, see [the vector index](docs/evaluation.md#the-vector-index-what-is-there-and-what-to-rebuild).
- **Monitoring dashboard** (the prompt in production and its scores; live traffic, tokens and cost; RAG and agent health; evaluation runs): `uv run municipal-assistant-dashboard`, see [docs/dashboard.md](docs/dashboard.md).

**Status (30 Nov 2026):** done:
- the safety audit;
- ingestion with OCR and `POST /documents`;
- hybrid retrieval with its evaluation;
- users, roles and the audit log;
- the dummy case service;
- the acceptance runner;
- the arm64 images;
- vLLM serve commands and probes for local deployment (see
  docs/release-runbook.md for details).

Still to build: the chat agent and `POST /chat` (Step 6), then the frontend wiring (Step 7). Release: Friday 4 December 2026.

## Prerequisites

- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 by itself.
- Docker Desktop with the WSL 2 backend. Its buildx builder is used for the `linux/arm64` images.
- [Ollama](https://ollama.com/) with `bge-m3` for embeddings in development (vLLM on release day).

## Quick start

```powershell
uv sync                                    # one .venv: the app, the dummy case service, every dev group
Copy-Item .env.example .env                # then replace every "change-me"
uv run python -m municipal_assistant.ingestion.ocr prepare   # once: download and verify the OCR models
docker compose up -d qdrant postgres       # databases, bound to 127.0.0.1
uv run python -m dummy_cases               # dummy case service on 127.0.0.1:8001
uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000
uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000   # acceptance cases
```

Run uv from the repository root only: it is one workspace with one `uv.lock` and one `.venv` (D-001, D-036).

Checks: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run ty check` and `node --test frontend/tests/`. The whole stack also runs in containers: `docker compose up -d --build app dummy_cases`.

## Layout

| Path | Content |
| --- | --- |
| `app/` | FastAPI backend (`src/municipal_assistant/`) and its Dockerfile |
| `frontend/src/` | HTML, CSS and JavaScript served by the backend |
| `dummy_cases/` | Dummy case service used in development (own Dockerfile) |
| `dashboard/` | Monitoring dashboard: Streamlit over Phoenix, live and offline ([docs/dashboard.md](docs/dashboard.md)) |
| `infra/postgres/` | SQL run on the first database start |
| `data/corpus/` | The 12 policy PDFs. Read-only; checksums in `data/corpus.sha256` |
| `data/eval/` | Evaluation questions. Never indexed |
| `tests/` | Unit, integration and retrieval-evaluation tests; acceptance cases in `tests/acceptance/` |
| `docs/` | Project documentation |
| `context/` | Inputs: client emails, Delivery Pack, design sketch |
