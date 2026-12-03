# syntax=docker/dockerfile:1
# Dummy case service image. Build from the repository root, where the uv workspace and its
# lock file live:
#   docker buildx build --platform linux/arm64 -f dummy_cases/Dockerfile -t latentia-dummy-cases .
# Run with the token from the environment (never baked into the image):
#   docker run --rm -p 127.0.0.1:8001:8001 -e CASE_SERVICE_TOKEN latentia-dummy-cases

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
RUN uv sync --frozen --no-default-groups --package dummy-cases --no-install-workspace
COPY dummy_cases/ dummy_cases/
RUN uv sync --frozen --no-default-groups --package dummy-cases --no-editable

FROM python:3.12-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home dummy
# Same path as in the build stage, because the virtualenv's scripts point to it.
COPY --from=build /srv/.venv /srv/.venv
ENV PATH=/srv/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER dummy
EXPOSE 8001
# The slim image has no curl; Python's standard library is enough for the probe.
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=2)"]
# 0.0.0.0 inside the container; publish the port on 127.0.0.1 on the host.
CMD ["python", "-m", "dummy_cases", "--host", "0.0.0.0", "--port", "8001"]
