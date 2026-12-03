#!/usr/bin/env bash
# Start the local development stack with one command:
#
#   bash scripts/dev-up.sh
#
# - databases (Qdrant, PostgreSQL) in Docker, left running afterwards (`docker compose stop`);
# - the dummy case service on 127.0.0.1:8001, in the background (log: output/dev/dummy.log);
# - the app on http://127.0.0.1:8000, in the foreground. Ctrl+C stops the app and the dummy.
#
# Needs Docker and Ollama already running. The chat model defaults to the development one;
# another one: LLM_MODEL=<name> bash scripts/dev-up.sh
# On Windows, run it from a Git Bash terminal (in PowerShell, `bash` may start WSL instead).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p output/dev
export LLM_MODEL="${LLM_MODEL:-qwen3.6:35b-a3b}"

echo "Starting the databases..."
docker compose up -d qdrant postgres
for _ in $(seq 1 30); do
  curl -sf http://127.0.0.1:6333/readyz >/dev/null && break
  sleep 1
done

if ! curl -sf http://127.0.0.1:11434/api/version >/dev/null; then
  echo "Warning: Ollama is not answering on 127.0.0.1:11434. Start it, or the chat and uploads fail." >&2
fi

uv run python -m dummy_cases >output/dev/dummy.log 2>&1 &
dummy_pid=$!
trap 'kill "$dummy_pid" 2>/dev/null || true' EXIT INT TERM

echo "Dummy case service: http://127.0.0.1:8001 (log: output/dev/dummy.log)"
echo "App: http://127.0.0.1:8000, chat model ${LLM_MODEL}. Ctrl+C stops the app and the dummy."
uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000
