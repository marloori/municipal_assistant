# syntax=docker/dockerfile:1
# Monitoring dashboard image (D-039): Streamlit over Phoenix, read-only. Build from the
# repository root, where the uv workspace and its lock file live:
#   docker buildx build --platform linux/arm64 -f dashboard/Dockerfile -t latentia-dashboard .
# It reads Phoenix at PHOENIX_BASE_URL and holds no secret: it needs no database, no model and
# no case-service token. In compose it runs with Phoenix (`--profile observability`).

FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM python:3.12-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
# Use the image's Python, compile bytecode at build time, copy instead of hardlinking.
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /srv
# Workspace metadata first: the dependency layer is rebuilt only when the lock changes.
# Every member's pyproject.toml is needed for uv to read the workspace.
COPY pyproject.toml uv.lock ./
COPY app/pyproject.toml app/pyproject.toml
COPY dummy_cases/pyproject.toml dummy_cases/pyproject.toml
COPY dashboard/pyproject.toml dashboard/pyproject.toml
RUN uv sync --frozen --no-default-groups --package municipal-dashboard --no-install-workspace
# The dashboard imports the app's settings and prompt files (the prompts tab), so the app
# package is installed too; its OCR models and frontend are not needed.
COPY app/ app/
COPY dashboard/ dashboard/
RUN uv sync --frozen --no-default-groups --package municipal-dashboard --no-editable

FROM python:3.12-slim-bookworm
# Streamlit keeps a small state folder in the home directory, so the user gets one.
RUN useradd --system --uid 10001 --create-home --home-dir /home/dashboard dashboard
WORKDIR /srv
# Same path as in the build stage, because the virtualenv's scripts point to it.
COPY --from=build /srv/.venv /srv/.venv
ENV PATH=/srv/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none
USER dashboard
EXPOSE 8501
# Streamlit's own probe; the slim image has no curl.
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"]
# 0.0.0.0 inside the container; compose publishes the port on 127.0.0.1 only, because the
# dashboard has no sign-in.
CMD ["municipal-assistant-dashboard", "--address", "0.0.0.0", "--port", "8501"]
