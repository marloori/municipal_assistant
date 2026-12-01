"""`uv run municipal-assistant-dashboard [--port 8501]`: start the dashboard (D-039).

Runs `streamlit run` on `app.py` with the dashboard's theme, bound to 127.0.0.1 only: the
dashboard shows operational data and has no sign-in, so keep it off shared networks.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from municipal_dashboard.theme import STREAMLIT_THEME

APP = Path(__file__).with_name("app.py")


def streamlit_args(port: int, address: str) -> list[str]:
    flags = {
        **STREAMLIT_THEME,
        "server.address": address,
        "server.port": str(port),
        "server.headless": "true",
        "browser.gatherUsageStats": "false",  # no telemetry to Streamlit's servers
        "client.toolbarMode": "minimal",
    }
    return ["streamlit", "run", str(APP), *(f"--{key}={value}" for key, value in flags.items())]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="municipal-assistant-dashboard", description=__doc__)
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--address", default="127.0.0.1")
    args = parser.parse_args(argv)
    from streamlit.web import cli

    sys.argv = streamlit_args(args.port, args.address)
    print(f"Dashboard: http://{args.address}:{args.port}")
    return int(cli.main() or 0)


if __name__ == "__main__":
    raise SystemExit(main())
