# syntax=docker/dockerfile:1
# App image: FastAPI backend, the static frontend and the OCR models. The models are baked in
# because the release machine may be offline (docs/technical-documentation.md §13).
#
# Build from the repository root, where the uv workspace and its lock file live:
#   uv run python -m municipal_assistant.ingestion.ocr prepare   # once: download + verify models
#   docker buildx build --platform linux/arm64 -f app/Dockerfile -t latentia-app .
# Configuration and secrets come from the environment at run time, never from the image.

FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM python:3.12-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
# Use the image's Python, compile bytecode at build time, copy instead of hardlinking.
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /srv
# Workspace metadata first: the dependency layer is rebuilt only when the lock changes.
# The other members' pyproject.toml files are needed for uv to read the workspace; they are
# not installed.
COPY pyproject.toml uv.lock ./
COPY app/pyproject.toml app/pyproject.toml
COPY dummy_cases/pyproject.toml dummy_cases/pyproject.toml
COPY dashboard/pyproject.toml dashboard/pyproject.toml
RUN uv sync --frozen --no-default-groups --package municipal-assistant --no-install-workspace
COPY app/ app/
RUN uv sync --frozen --no-default-groups --package municipal-assistant --no-editable

FROM python:3.12-slim-bookworm
# opencv-python, pulled in by rapidocr, loads these shared libraries even without a display.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --home-dir /srv --no-create-home app
WORKDIR /srv
# Same path as in the build stage, because the virtualenv's scripts point to it.
COPY --from=build /srv/.venv /srv/.venv
COPY frontend/src frontend/src
COPY models/ocr models/ocr
ENV PATH=/srv/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    OCR_MODEL_DIR=/srv/models/ocr \
    DOCUMENT_STORAGE_DIR=/srv/storage/documents \
    FRONTEND_DIR=/srv/frontend/src
# Fail the build if a model is missing or altered: the SHA-256 digests are pinned in ocr.py.
RUN python -m municipal_assistant.ingestion.ocr verify \
    && mkdir -p /srv/storage/documents \
    && chown -R app /srv/storage
USER app
# Uploaded policy PDFs, kept for provenance (docs/technical-documentation.md §3).
VOLUME /srv/storage
EXPOSE 8000
# /health is 200 only when Qdrant, PostgreSQL and the embedding model answer.
HEALTHCHECK --interval=15s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=8)"]
# 0.0.0.0 inside the container; publish the port on 127.0.0.1 on the host.
CMD ["uvicorn", "--factory", "municipal_assistant.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
