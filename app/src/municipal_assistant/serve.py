"""Start the API with uvicorn, optionally traced: `municipal-assistant-serve [--trace]`.

    uv run municipal-assistant-serve --trace                 # 127.0.0.1:8000, spans to Phoenix
    uv run municipal-assistant-serve --host 0.0.0.0 --port 8000

The same as `uvicorn --factory municipal_assistant.api.app:create_app`, plus `--trace`,
which sets TRACE_ENABLED=true for this process. The app reads it at start-up
(api/app.py), so in containers the variable is enough and this launcher is optional.
"""

import argparse
import os

import uvicorn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="municipal-assistant-serve", description="Run the municipal assistant API."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--trace",
        action="store_true",
        help="export spans to the Phoenix collector at PHOENIX_COLLECTOR_ENDPOINT "
        "(start it first, e.g. `uv run --project app phoenix serve`)",
    )
    parser.add_argument("--reload", action="store_true", help="restart on code changes")
    args = parser.parse_args(argv)
    if args.trace:
        os.environ["TRACE_ENABLED"] = "true"  # read by get_settings() inside create_app
    uvicorn.run(
        "municipal_assistant.api.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
