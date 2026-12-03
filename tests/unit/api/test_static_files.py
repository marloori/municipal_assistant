"""The browser revalidates the frontend's files before each use, so no page runs an old script."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from municipal_assistant.api.app import create_app
from municipal_assistant.config import Settings
from pydantic import SecretStr


def client() -> TestClient:
    settings = Settings(
        _env_file=None, frontend_dir=Path("frontend/src"), session_secret=SecretStr("s" * 40)
    )
    return TestClient(create_app(settings=settings))


@pytest.mark.parametrize(
    "path", ["/", "/login.html", "/js/login.js", "/css/styles.css", "/images/favicon-32.png"]
)
def test_frontend_files_must_be_revalidated(path):
    response = client().get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert "etag" in response.headers  # what the browser revalidates with


def test_an_unchanged_file_answers_304_and_stays_revalidated():
    browser = client()
    etag = browser.get("/js/login.js").headers["etag"]
    again = browser.get("/js/login.js", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.headers["cache-control"] == "no-cache"
