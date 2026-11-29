# Latentia Municipal Assistant

A front-desk assistant for the Civic Services of Latentia (a fictional municipality). Staff can ask questions about municipal policy documents and get answers with page citations. They can check the real status of a housing-repair case, and after explicit confirmation, leave a note or open a new case in the case service.

Project brief, requirements and step plan: [CLAUDE.md](CLAUDE.md). Design decisions: [docs/decisions.md](docs/decisions.md).

**Status:** Step 0 (repository skeleton) is done.

## Prerequisites

- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 by itself.
- Docker Desktop with the WSL 2 backend. Its buildx builder is used for the `linux/arm64` images.

## Quick start

```powershell
uv sync                                  # create .venv with the app and the dev tools
Copy-Item .env.example .env              # then replace every "change-me"
docker compose up -d qdrant postgres     # databases, bound to 127.0.0.1
uv run pytest                            # tests (model-calling tests excluded)
uv run ruff check . ; uv run ruff format --check . ; uv run ty check
```

`docker compose ps` should show both services as `healthy`.

## Layout

| Path | Content |
| --- | --- |
| `app/` | FastAPI backend (`src/municipal_assistant/`) |
| `frontend/src/` | HTML, CSS and JavaScript served by the backend |
| `dummy_cases/` | Dummy case service used in development |
| `dashboard/` | Observability dashboard (later) |
| `infra/postgres/` | SQL run on the first database start |
| `data/corpus/` | The 12 policy PDFs. Read-only; checksums in `data/corpus.sha256` |
| `data/eval/` | Evaluation questions. Never indexed |
| `tests/` | Unit and acceptance tests |
| `docs/` | Project documentation |
| `context/` | Inputs: client emails, Delivery Pack, design sketch |
