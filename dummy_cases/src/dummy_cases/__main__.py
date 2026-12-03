"""Run the dummy case service: `uv run python -m dummy_cases [--host H] [--port P]`."""

import argparse

import uvicorn

DEFAULT_HOST = "127.0.0.1"  # loopback only; the Docker image passes its own host
DEFAULT_PORT = 8001  # matches CASE_SERVICE_URL in .env.example


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="dummy_cases", description=__doc__)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    # The factory reads the settings at start-up, so a missing token stops the process at once.
    uvicorn.run("dummy_cases.app:create_app", factory=True, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
