"""Guards on the container build files: secrets and bulky inputs never reach an image."""

import re
import tomllib
from fnmatch import fnmatch
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOCKERFILES = [
    REPO / "app" / "Dockerfile",
    REPO / "dummy_cases" / "Dockerfile",
    REPO / "dashboard" / "Dockerfile",
]


def dockerignore_lines() -> list[str]:
    text = (REPO / ".dockerignore").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def test_dockerignore_keeps_secrets_and_bulky_inputs_out() -> None:
    lines = dockerignore_lines()

    for required in [".env", ".env.*", ".git", "fusion_code", "context", "data", "models"]:
        assert required in lines, required
    # The only exceptions: the placeholder env file and the OCR models the app needs.
    assert sorted(line for line in lines if line.startswith("!")) == [
        "!.env.example",
        "!models/ocr",
    ]


def test_dockerfiles_never_copy_env_files_or_the_whole_context() -> None:
    for dockerfile in DOCKERFILES:
        copies = [
            line
            for line in dockerfile.read_text(encoding="utf-8").splitlines()
            if line.startswith("COPY")
        ]
        for line in copies:
            assert ".env" not in line, (dockerfile.name, line)
            assert not re.fullmatch(r"COPY\s+\.\s+\S+", line), (dockerfile.name, line)


def test_dockerfiles_run_as_a_non_root_user_with_a_healthcheck() -> None:
    for dockerfile in DOCKERFILES:
        text = dockerfile.read_text(encoding="utf-8")
        users = re.findall(r"^USER\s+(\S+)", text, flags=re.MULTILINE)
        assert users and users[-1] != "root", dockerfile
        assert "HEALTHCHECK" in text, dockerfile


def test_dockerfiles_copy_every_workspace_member_before_uv_sync() -> None:
    """uv reads the whole workspace: a member without its pyproject.toml fails the build."""
    workspace = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    members = workspace["tool"]["uv"]["workspace"]["members"]
    for dockerfile in DOCKERFILES:
        text = dockerfile.read_text(encoding="utf-8")
        first_sync = text.index("RUN uv sync")
        for member in members:
            copy = f"COPY {member}/pyproject.toml {member}/pyproject.toml"
            assert copy in text[:first_sync], (dockerfile.parent.name, member)


def test_the_app_image_gets_the_notice_texts() -> None:
    """Without the notice files the app refuses to start (D-023), so the image must contain them."""
    dockerfile = (REPO / "app" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY frontend/src frontend/src" in dockerfile
    notice_files = sorted((REPO / "frontend" / "src" / "legal").glob("ai-notice-v*.md"))
    assert len(notice_files) >= 2
    for path in notice_files:
        relative = path.relative_to(REPO).as_posix()
        for pattern in dockerignore_lines():
            excluded = fnmatch(relative, pattern) or relative.startswith(pattern.rstrip("/") + "/")
            assert not excluded, (relative, pattern)


def service_environment(service: str) -> set[str]:
    """Names of the variables compose passes to a service (listed one by one)."""
    text = (REPO / "compose.yaml").read_text(encoding="utf-8")
    block = re.search(rf"^  {service}:\n(.*?)(?=^  \S|^\S)", text, re.MULTILINE | re.DOTALL)
    assert block, f"no {service} service in compose.yaml"
    environment = re.search(
        r"^    environment:\n((?:^      .*\n|^\s*\n)+)", block.group(1), re.MULTILINE
    )
    assert environment, f"the {service} service has no environment block"
    return set(re.findall(r"^      ([A-Z][A-Z0-9_]*):", environment.group(1), re.MULTILINE))


def app_service_environment() -> set[str]:
    return service_environment("app")


def test_the_dashboard_container_reads_phoenix_and_gets_no_secret() -> None:
    """The dashboard only reads Phoenix (D-039): no database, model or case-service access."""
    names = service_environment("dashboard")
    assert {"PHOENIX_BASE_URL", "PHOENIX_PROJECT_NAME"} <= names
    secret_prefixes = ("POSTGRES_", "CASE_SERVICE_", "SEED_", "SESSION_", "LLM_", "EMBEDDING_")
    forbidden = [name for name in names if name.startswith(secret_prefixes)]
    assert not forbidden, f"the dashboard must not receive: {forbidden}"


def test_release_settings_reach_the_app_container() -> None:
    """compose lists the app's variables one by one, so a new setting must be added there too."""
    names = app_service_environment()
    expected = {
        "CASE_SERVICE_URL",
        "CASE_SERVICE_TOKEN",
        "CASE_SERVICE_TIMEOUT_S",
        "SESSION_SECRET",
        "INGEST_MAX_S",
        "LLM_MODEL",
        "CHAT_EXTRA_BODY",
        "CHAT_DEADLINE_S",
        "CHAT_MODEL_TIMEOUT_S",
    }
    assert expected <= names, f"missing in compose.yaml: {sorted(expected - names)}"
    seed = {name for name in names if name.startswith("SEED_")}
    assert not seed, "seed passwords must never reach the app container"
