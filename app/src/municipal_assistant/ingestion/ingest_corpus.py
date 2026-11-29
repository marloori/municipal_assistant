"""Upload every PDF of a folder through `POST /documents`, as the acceptance tests do.

Usage (with the API running):
    uv run python -m municipal_assistant.ingestion.ingest_corpus data/corpus --app-url http://127.0.0.1:8000
"""

import argparse
import sys
import time
from pathlib import Path

import httpx

UPLOAD_TIMEOUT_S = 600.0  # POST /documents is synchronous: OCR of a scanned PDF takes time


def _upload(client: httpx.Client, path: Path) -> httpx.Response:
    """POST one PDF; a dropped connection is retried once.

    Retrying is safe here because uploads are idempotent: the same bytes get the
    same document_id and are never indexed twice. (A chat "confirm" is never retried.)
    """
    for attempt in (1, 2):
        try:
            with path.open("rb") as stream:
                return client.post(
                    "/documents", files={"file": (path.name, stream, "application/pdf")}
                )
        except (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError):
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Upload a folder of PDFs to the running API.")
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--app-url", default="http://127.0.0.1:8000")
    args = parser.parse_args(argv)

    failures = 0
    total = time.perf_counter()
    with httpx.Client(base_url=args.app_url, timeout=UPLOAD_TIMEOUT_S) as client:
        health = client.get("/health")
        if health.status_code != 200:
            print(f"API not ready: {health.status_code} {health.text}", file=sys.stderr)
            return 2
        for path in sorted(args.corpus.glob("*.pdf")):
            started = time.perf_counter()
            try:
                response = _upload(client, path)
            except httpx.HTTPError as error:
                failures += 1
                print(f"--- FAILED   connection error ({type(error).__name__})  {path.name}")
                continue
            seconds = time.perf_counter() - started
            body = response.json()
            if response.status_code == 201 and body.get("status") == "ready":
                note = "duplicate" if body.get("duplicate") else f"{body.get('chunks')} chunks"
                print(
                    f"{response.status_code} ready    {seconds:6.1f}s  {body['document_id']}  {note:<10}  {path.name}"
                )
            else:
                failures += 1
                print(
                    f"{response.status_code} FAILED   {seconds:6.1f}s  {body.get('detail', body)}  {path.name}"
                )
    print(f"Done in {time.perf_counter() - total:.1f}s; failures: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
