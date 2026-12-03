#!/usr/bin/env python3
"""Release installer: the steps of docs/release-runbook.md behind a terminal menu.

Run it from the repository root on the release machine (the DGX Spark):

    python3 scripts/release.py                                    # the menu
    python3 scripts/release.py --vllm-image nvcr.io/nvidia/vllm:<tag> --app-tag <tag>
    python3 scripts/release.py all                                # every step, stops at a failure
    python3 scripts/release.py check|configure|models|app|smoke|accept|logs|stop
    python3 scripts/release.py --dry-run all                      # print the commands only

Design:
- **It runs the runbook's commands, nothing else.** Each command is printed before it runs,
  each step ends with PASS or FAIL, and a step stops at its first failure. The runbook stays
  the manual fallback: anything this script does can be typed by hand from it.
- **Standard library only,** so it runs with the machine's `python3` (3.10+): no uv, no venv.
- **Secrets never reach the screen or the files.** They live only in the env file (mode 600).
  The transcript of every run (`output/release/<date>/installer-<time>.log`) is redacted.
- **The order follows the runbook:** the model servers, the app, the smoke check on the
  EMPTY index, then the acceptance runs, which upload the corpus themselves (the Delivery
  Pack's ingestion from empty). Nothing here uploads documents.
- **Smoke and acceptance run in a one-off container of the app image** on the compose
  network, so the machine needs neither uv nor a laptop.
- Settings (no secrets) are remembered in `output/release/settings.json`, so the menu can
  rerun a step without retyping them.

Rehearsal on a development PC (D-047): `--project latentia-rehearsal` keeps its own volumes,
`--with-dummy` starts the dummy case service, and `--chat`, `--chat-share`, `--embed-share`
and `--chat-extra` fit the models to a small GPU.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RELEASE_DIR = REPO / "output" / "release"
SETTINGS_FILE = RELEASE_DIR / "settings.json"

# ------------------------------------------------------------------ models (runbook 0 and 1)
# tests/unit/test_release_script.py checks these values against docs/release-runbook.md.

EMBED_REPO = "BAAI/bge-m3"
EMBED_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
EMBED_SHARE = 0.05
EMBED_FLAGS = ("--runner", "pooling", "--max-model-len", "8192")

QWEN_FLAGS = (
    "--max-model-len", "16384", "--max-num-seqs", "8",
    "--enable-auto-tool-choice", "--tool-call-parser", "qwen3_coder",
    "--reasoning-parser", "qwen3", "--language-model-only",
)  # fmt: skip
QWEN_EXTRA_BODY = '{"chat_template_kwargs": {"enable_thinking": false}}'
GEMMA_PARSER = "{gemma_parser}"  # replaced by the name found in the image (checklist B4)


@dataclass(frozen=True)
class ChatModel:
    """One chat model of the runbook, section 1."""

    key: str
    label: str
    repo: str
    revision: str
    share: float  # --gpu-memory-utilization, a share of the Spark's 128 GB
    min_free_gb: float  # free memory needed to pick it automatically (checklist A2)
    flags: tuple[str, ...]
    chat_extra_body: str


CHAT_MODELS: dict[str, ChatModel] = {
    "main": ChatModel(
        "main", "main model", "Qwen/Qwen3.6-35B-A3B-FP8",
        "c653bba46dfa06e9658dcc0b0dc87fe4685f14a2", 0.33, 50, QWEN_FLAGS, QWEN_EXTRA_BODY,
    ),
    "fallback1": ChatModel(
        "fallback1", "fallback 1", "Qwen/Qwen3.5-9B",
        "c202236235762e1c871ad0ccb60c8ee5ba337b9a", 0.20, 30, QWEN_FLAGS, QWEN_EXTRA_BODY,
    ),
    "fallback2": ChatModel(
        "fallback2", "fallback 2", "RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic",
        "24225d6fc3613bb4367d1b48953d2c35722c9135", 0.30, 40,
        ("--max-model-len", "16384", "--max-num-seqs", "8",
         "--enable-auto-tool-choice", "--tool-call-parser", GEMMA_PARSER),
        "{}",
    ),
}  # fmt: skip

MIN_VLLM = (0, 17)
VLLM_PORTS = {"vllm-embed": 8100, "vllm-chat": 8200}
PORTS = (8000, 8100, 8200, 5432, 6333, 6334)
SECRET_KEY = re.compile(r"(PASSWORD|SECRET|TOKEN|API_KEY)")

# Variables that compose would take from the shell before the env file: removed from the
# environment of every compose call, so the env file is the only source (APP_TAG and
# DUMMY_TAG are set from the settings).
_COMPOSE_KEYS = re.compile(
    r"^(LLM_|EMBEDDING_|CONTAINER_|CHAT_|CASE_SERVICE_|POSTGRES_|SESSION_|APP_|DUMMY_|"
    r"TRACE_|PHOENIX_|INGEST_|CONTEXT_|MAX_OUTPUT|RETRIEVED_)"
)

REQUIRED_ENV = (
    "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "SESSION_SECRET",
    "CASE_SERVICE_URL", "CASE_SERVICE_TOKEN", "CONTAINER_CASE_SERVICE_URL",
    "CONTAINER_LLM_BASE_URL", "CONTAINER_EMBEDDING_BASE_URL", "EMBEDDING_MODEL",
    "LLM_MODEL", "CHAT_EXTRA_BODY",
)  # fmt: skip


# ------------------------------------------------------------------ pure helpers (tested)


def parse_env(text: str) -> dict[str, str]:
    """Read KEY=VALUE lines as compose and python-dotenv do, comments included.

    A ` #` after an unquoted value starts a comment (the development .env has them); a
    quoted value keeps everything between its quotes.
    """
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if value[:1] in ("'", '"') and value.count(value[0]) >= 2:
            value = value[1 : value.index(value[0], 1)]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[key] = value
    return values


def env_line(key: str, value: str) -> str:
    """One env-file line; values with spaces, quotes or # are single-quoted."""
    if re.search(r"[\s#'\"]", value):
        return f"{key}='{value}'"
    return f"{key}={value}"


def update_env_text(text: str, updates: dict[str, str]) -> str:
    """Replace the given keys in place and append the missing ones; other lines stay."""
    pending = dict(updates)
    lines = []
    for raw in text.splitlines():
        key = raw.split("=", 1)[0].removeprefix("export ").strip() if "=" in raw else ""
        if key in pending and not raw.lstrip().startswith("#"):
            lines.append(env_line(key, pending.pop(key)))
        else:
            lines.append(raw)
    lines.extend(env_line(key, value) for key, value in pending.items())
    return "\n".join(lines).rstrip("\n") + "\n"


def secret_values(env: dict[str, str]) -> list[str]:
    """The values to hide everywhere: those of keys that name a password, secret or token."""
    return sorted(
        {v for k, v in env.items() if SECRET_KEY.search(k) and len(v) >= 6}, key=len, reverse=True
    )


def redact(text: str, hidden: Iterable[str]) -> str:
    for value in hidden:
        text = text.replace(value, "***")
    return text


def parse_version(text: str) -> tuple[int, ...] | None:
    """The version in a `vllm --version` output, as a tuple; None if there is none.

    Only a line that holds nothing but a version counts: the output also carries log and
    warning lines with times in them ("W1202 21:09:26.567000 ...").
    """
    for line in reversed(text.splitlines()):
        found = re.fullmatch(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?\S*\s*", line)
        if found:
            return tuple(int(part) for part in found.groups() if part is not None)
    return None


def choose_chat_model(free_gb: float | None, requested: str) -> tuple[str | None, str]:
    """The chat model to start, and why (checklist A2). None when nothing fits."""
    if requested != "auto":
        return requested, f"chosen with --chat {requested}"
    if free_gb is None:
        return None, "free memory unknown on this system: give --chat main|fallback1|fallback2"
    for key in ("main", "fallback1"):
        if free_gb >= CHAT_MODELS[key].min_free_gb:
            return (
                key,
                f"{free_gb:.0f} GB available, at least {CHAT_MODELS[key].min_free_gb:.0f} GB",
            )
    return None, f"only {free_gb:.0f} GB available: not enough for any model; tell the organisers"


def memory_advice(logs: str) -> str:
    """What to try after vLLM stopped at start-up, from the error in its log (runbook 1, step 2).

    The two share errors need opposite remedies, so the message decides (found in the 3 Dec
    review, D-051): "less than desired" means the share asks for more than is free, so it
    must go down; "cache blocks" or "KV cache memory" means the weights fit but the cache
    does not, so the share may go up.
    """
    if re.search(r"less than desired GPU memory utilization", logs, re.IGNORECASE):
        return (
            "the share asks for more memory than is free: a smaller --chat-share, or free "
            "memory; below the weights plus a small KV cache, the next fallback"
        )
    if re.search(r"No available memory for the cache blocks|KV cache memory", logs, re.IGNORECASE):
        return (
            'the KV cache does not fit: --chat-extra "--kv-cache-dtype fp8", then a larger '
            "--chat-share (+0.02) if memory is free, or the next fallback"
        )
    if re.search(r"out of memory", logs, re.IGNORECASE):
        return (
            'out of memory while starting (often the CUDA graphs): --chat-extra "--enforce-eager", '
            "then --kv-cache-dtype fp8, or the next fallback"
        )
    return "read the lines above; memory errors: runbook 1, step 2; otherwise the next fallback"


def tool_parsers(help_text: str) -> set[str]:
    """The tool-call parser names listed in `vllm serve --help=all`."""
    found = re.search(r"--tool-call-parser \{([^}]*)\}", help_text)
    return set(found.group(1).split(",")) if found else set()


def gemma_parser_name(parsers: set[str]) -> str | None:
    """The Gemma 4 tool parser of this vLLM build (`gemma4` in 0.34)."""
    for name in ("gemma4", "gemma"):
        if name in parsers:
            return name
    candidates = sorted(name for name in parsers if name.startswith("gemma"))
    return candidates[-1] if candidates else None


def snapshot_dir(hf_home: Path, repo: str, revision: str) -> Path:
    return hf_home / "hub" / f"models--{repo.replace('/', '--')}" / "snapshots" / revision


def serve_command(
    *,
    name: str,
    port: int,
    network: str,
    hf_home: Path,
    image: str,
    repo: str,
    revision: str,
    share: float,
    flags: Iterable[str],
    extra: Iterable[str] = (),
) -> list[str]:
    """`docker run` for one vLLM server, as `VLLM_RUN` in runbook section 1."""
    return [
        "docker", "run", "-d", "--name", name, "--network", network,
        "--gpus", "all", "--ipc=host", "--ulimit", "memlock=-1", "--ulimit", "stack=67108864",
        "-v", f"{hf_home.as_posix()}/hub:/root/.cache/huggingface/hub",
        "-e", "HF_HUB_OFFLINE=1", "--entrypoint", "vllm",
        "-p", f"127.0.0.1:{port}:8000", image,
        "serve", repo, "--revision", revision, *flags,
        "--gpu-memory-utilization", f"{share:g}", *extra,
    ]  # fmt: skip


def free_memory_gb() -> float | None:
    """Available memory in GB (MemAvailable), the Spark's unified memory; None elsewhere."""
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return None
    found = re.search(r"^MemAvailable:\s+(\d+) kB", text, re.MULTILINE)
    return int(found.group(1)) / 1024 / 1024 if found else None


# ------------------------------------------------------------------ settings


@dataclass
class Settings:
    """Everything the steps need, except secrets (those stay in the env file)."""

    project: str = "latentia"
    env_file: str = ".env"
    vllm_image: str = ""
    app_tag: str = ""
    dummy_tag: str = "dev"
    with_dummy: bool = False
    hf_home: str = "~/.cache/huggingface"
    chat: str = "auto"
    chat_share: float | None = None
    embed_share: float | None = None
    chat_extra: str = ""
    app_url: str = "http://127.0.0.1:8000"
    runs: int = 1
    start_timeout_s: int = 1800

    @property
    def env_path(self) -> Path:
        path = Path(self.env_file)
        return path if path.is_absolute() else REPO / path

    @property
    def hf_path(self) -> Path:
        return Path(os.path.expanduser(self.hf_home))

    @property
    def network(self) -> str:
        return f"{self.project}_default"

    def save(self) -> None:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls) -> Settings:
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


# ------------------------------------------------------------------ output


class Out:
    """Terminal output plus a redacted transcript file."""

    COLOURS = {"PASS": "32", "FAIL": "31", "WARN": "33", "INFO": "36", "STEP": "1"}

    def __init__(self, transcript: Path, hidden: list[str]) -> None:
        self.transcript = transcript
        self.hidden = hidden
        # Colours on a terminal; on Windows only where the console understands them.
        self.colour = (
            sys.stdout.isatty()
            and os.environ.get("NO_COLOR") is None
            and (os.name != "nt" or "WT_SESSION" in os.environ or "TERM" in os.environ)
        )
        transcript.parent.mkdir(parents=True, exist_ok=True)

    def write(self, text: str = "", tag: str = "") -> None:
        text = redact(text, self.hidden)
        shown = f"[{tag}] {text}" if tag and tag != "STEP" else text
        if tag and self.colour:
            print(f"\033[{self.COLOURS[tag]}m{shown}\033[0m", flush=True)
        else:
            print(shown, flush=True)
        stamp = datetime.now(UTC).strftime("%H:%M:%S")
        with self.transcript.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {shown}\n")

    def step(self, title: str) -> None:
        self.write()
        self.write(f"== {title} ==", "STEP")


class StepFailed(Exception):
    """A step cannot go on; the message says why and what to do."""


# ------------------------------------------------------------------ the release


@dataclass
class Release:
    settings: Settings
    dry_run: bool = False
    out: Out = field(init=False)
    evidence: Path = field(init=False)
    env: dict[str, str] = field(init=False, default_factory=dict)
    gemma_parser: str | None = field(init=False, default=None)  # found by check (B4)

    def __post_init__(self) -> None:
        now = datetime.now(UTC)
        self.evidence = RELEASE_DIR / now.strftime("%Y%m%d")
        self.reload_env()
        self.out = Out(self.evidence / f"installer-{now:%H%M%S}.log", secret_values(self.env))

    # -------------------------------------------------------------- plumbing

    def reload_env(self) -> None:
        path = self.settings.env_path
        self.env = parse_env(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if hasattr(self, "out"):
            self.out.hidden = secret_values(self.env)

    def compose_env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not _COMPOSE_KEYS.match(k)}
        env["APP_TAG"] = self.settings.app_tag or "dev"
        env["DUMMY_TAG"] = self.settings.dummy_tag
        return env

    def compose(self, *args: str) -> list[str]:
        return [
            "docker", "compose", "-p", self.settings.project,
            "--env-file", str(self.settings.env_path), *args,
        ]  # fmt: skip

    def run(
        self,
        command: list[str],
        *,
        check: bool = True,
        capture: bool = False,
        stream: bool = False,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        quiet: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Run one command, printed first; `stream` shows and logs its output line by line."""
        if not quiet:
            self.out.write(f"$ {shlex.join(command)}")
        if self.dry_run:
            return subprocess.CompletedProcess(command, 0, "", "")
        # The commands are fixed argument lists built here (docker, git, nvidia-smi), never a
        # shell and never user text: S603/S607 are the point of this tool, not a risk in it.
        if stream:
            lines: list[str] = []
            with subprocess.Popen(  # noqa: S603
                command, cwd=REPO, env=env, text=True, encoding="utf-8", errors="replace",
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            ) as process:  # fmt: skip
                if process.stdout is None:
                    raise StepFailed(f"no output pipe for {shlex.join(command)}")
                for line in process.stdout:
                    line = line.rstrip("\n")
                    lines.append(line)
                    self.out.write(f"  {line}")
                code = process.wait()
            result = subprocess.CompletedProcess(command, code, "\n".join(lines), "")
        else:
            try:
                result = subprocess.run(  # noqa: S603 (fixed argument list, see above)
                    command, cwd=REPO, env=env, text=True, encoding="utf-8", errors="replace",
                    capture_output=capture, timeout=timeout,
                )  # fmt: skip
            except subprocess.TimeoutExpired as error:
                raise StepFailed(f"timed out after {timeout:g} s: {shlex.join(command)}") from error
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()[-3:]
            raise StepFailed(
                f"exit {result.returncode}: {shlex.join(command)} {' | '.join(detail)}"
            )
        return result

    def probe_ok(self, command: list[str], timeout: float = 120) -> tuple[bool, str]:
        """Run a read-only command (inspect, logs, ps, --version, a `--rm` container);
        (succeeded, combined output). It runs in a dry run too: it changes nothing."""
        try:
            result = subprocess.run(  # noqa: S603 (fixed argument list, see run)
                command, cwd=REPO, text=True, encoding="utf-8", errors="replace",
                capture_output=True, timeout=timeout,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, str(error)
        return result.returncode == 0, (result.stdout or "") + (result.stderr or "")

    def result(self, ok: bool | None, name: str, detail: str = "") -> bool:
        tag = "PASS" if ok else "WARN" if ok is None else "FAIL"
        self.out.write(f"{name}{': ' + detail if detail else ''}", tag)
        return ok is not False

    def require_settings(self, *names: str) -> None:
        missing = [n for n in names if not getattr(self.settings, n)]
        if missing:
            flags = " ".join(f"--{n.replace('_', '-')} <value>" for n in missing)
            raise StepFailed(f"missing settings: {', '.join(missing)}. Run once with {flags}")

    @staticmethod
    def http_get(url: str, timeout: float = 5) -> tuple[int, str]:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 (fixed local URLs)
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError):
            return 0, ""

    def save_container_logs(self, *names: str) -> None:
        """Runbook 3b: a removed container's log is gone, so keep it first."""
        stamp = datetime.now(UTC).strftime("%H%M%S")
        for name in names:
            ok, output = self.probe_ok(["docker", "logs", "-t", name], timeout=60)
            if ok and not self.dry_run:
                path = self.evidence / f"{name}-{stamp}.log"
                # Masked before it reaches the disk, like the transcript and the probe output.
                path.write_text(redact(output, self.out.hidden), encoding="utf-8")
                self.out.write(f"saved the log of {name}: {path.relative_to(REPO)}", "INFO")

    # -------------------------------------------------------------- 1. check

    def check(self) -> bool:
        """Checklist A and B of runbook section 0b, plus C1. FAIL stops `all`; WARN does not."""
        self.out.step("1. Check the machine (runbook 0b, A-C)")
        self.require_settings("vllm_image")
        s, ok = self.settings, True
        machine = platform.machine().lower()
        ok &= self.result(
            True if machine in ("aarch64", "arm64") else None,
            "A1 architecture", f"{machine} ({'the Spark' if 'aarch64' in machine else 'not arm64: a rehearsal'})",
        )  # fmt: skip
        gpu_ok, gpu_out = self.probe_ok(["nvidia-smi", "-L"])
        ok &= self.result(
            gpu_ok,
            "A1 GPU on the host",
            gpu_out.strip().splitlines()[0] if gpu_out.strip() else "nvidia-smi failed",
        )
        free = free_memory_gb()
        pick, why = choose_chat_model(free, s.chat)
        ok &= self.result(
            None if free is None else free >= CHAT_MODELS["fallback1"].min_free_gb,
            "A2 free memory", f"{'unknown' if free is None else f'{free:.0f} GB'}; chat model: {pick or 'none'} ({why})",
        )  # fmt: skip
        compose_ok, compose_out = self.probe_ok(["docker", "compose", "version"])
        ok &= self.result(
            compose_ok,
            "A3 docker compose",
            compose_out.strip()
            or "missing (Docker without the compose plugin, or no permission: add the user to the docker group)",
        )
        if not compose_ok:
            return False
        image_ok, _ = self.probe_ok(["docker", "image", "inspect", s.vllm_image])
        ok &= self.result(
            image_ok,
            "A3 vLLM image present",
            s.vllm_image
            if image_ok
            else f"{s.vllm_image} missing: docker pull it, or docker load the tar",
        )
        if image_ok:
            smi_ok, smi_out = self.probe_ok(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--gpus",
                    "all",
                    "--entrypoint",
                    "nvidia-smi",
                    s.vllm_image,
                    "-L",
                ],
                timeout=180,
            )
            ok &= self.result(
                smi_ok,
                "A3 GPU inside a container",
                smi_out.strip().splitlines()[0]
                if smi_ok and smi_out.strip()
                else smi_out.strip()[-200:],
            )
        disk = shutil.disk_usage(s.hf_path if s.hf_path.exists() else REPO)
        ok &= self.result(
            None if disk.free < 20e9 else True,
            "A4 disk",
            f"{disk.free / 1e9:.0f} GB free at {s.hf_path}",
        )
        ok &= self.check_ports()
        described, git_out = self.probe_ok(["git", "describe", "--tags", "--always", "--dirty"])
        ok &= self.result(
            None if "dirty" in git_out or not described else True,
            "B1 release commit", f"{git_out.strip()} (a tag, and no -dirty, on release day)",
        )  # fmt: skip
        ok &= self.check_images()
        if image_ok:
            ok &= self.check_vllm()
        ok &= self.check_weights(pick)
        ok &= self.check_env()
        return ok

    def check_ports(self) -> bool:
        _, listing = self.probe_ok(["docker", "ps", "--format", "{{.Names}}\t{{.Ports}}"])
        ours = [
            line
            for line in listing.splitlines()
            if line.startswith((self.settings.project + "-", "vllm-"))
        ]
        clashes = []
        for port in PORTS:
            with socket.socket() as sock:
                sock.settimeout(0.3)
                in_use = sock.connect_ex(("127.0.0.1", port)) == 0
            if in_use and not any(f":{port}->" in line for line in ours):
                clashes.append(str(port))
        return self.result(
            None if clashes else True,
            "A5 ports", f"in use by something else: {', '.join(clashes)} (stop it, or the app cannot start)" if clashes else "free, or held by this project",
        )  # fmt: skip

    def check_images(self) -> bool:
        tags = [f"latentia-app:{self.settings.app_tag or 'dev'}"]
        if self.settings.with_dummy:
            tags.append(f"latentia-dummy-cases:{self.settings.dummy_tag}")
        ok = True
        for tag in tags:
            found, arch = self.probe_ok(
                ["docker", "image", "inspect", "--format", "{{.Architecture}}", tag]
            )
            ok &= self.result(
                found,
                f"B2 image {tag}",
                arch.strip() if found else "missing: docker load -i latentia-<tag>.tar (runbook 0)",
            )
        return ok

    def check_vllm(self) -> bool:
        image = self.settings.vllm_image
        found, version_out = self.probe_ok(
            ["docker", "run", "--rm", "--gpus", "all", "--entrypoint", "vllm", image, "--version"],
            timeout=300,
        )
        version = parse_version(version_out)
        ok = self.result(
            found and version is not None and version[:2] >= MIN_VLLM,
            "B3 vLLM version", f"{'.'.join(map(str, version)) if version else version_out.strip()[-160:]} (needs >= {'.'.join(map(str, MIN_VLLM))})",
        )  # fmt: skip
        found, help_text = self.probe_ok(
            [
                "docker",
                "run",
                "--rm",
                "--gpus",
                "all",
                "--entrypoint",
                "vllm",
                image,
                "serve",
                "--help=all",
            ],
            timeout=300,
        )
        parsers = tool_parsers(help_text)
        self.gemma_parser = gemma_parser_name(parsers)
        ok &= self.result(
            "qwen3_coder" in parsers,
            "B4 tool parser qwen3_coder",
            "listed" if parsers else "the help failed: " + help_text.strip()[-160:],
        )
        ok &= self.result(
            True if self.gemma_parser else None,
            "B4 Gemma tool parser",
            self.gemma_parser or "none listed: fallback 2 is unavailable",
        )
        ok &= self.result(
            "--language-model-only" in help_text,
            "B4 --language-model-only",
            "available"
            if "--language-model-only" in help_text
            else "missing: edit the Qwen flags to --limit-mm-per-prompt (runbook 1, step 4)",
        )
        code = "from vllm.reasoning import ReasoningParserManager as M; f = getattr(M, 'list_registered', None); print(sorted(f() if f else M.reasoning_parsers))"
        found, reasoning = self.probe_ok(
            [
                "docker",
                "run",
                "--rm",
                "--gpus",
                "all",
                "--entrypoint",
                "python3",
                image,
                "-c",
                code,
            ],
            timeout=300,
        )
        ok &= self.result(
            "'qwen3'" in reasoning,
            "B4 reasoning parser qwen3",
            "registered" if "'qwen3'" in reasoning else reasoning.strip()[-160:],
        )
        return ok

    def check_weights(self, pick: str | None) -> bool:
        ok = True
        needed = {"embeddings": (EMBED_REPO, EMBED_REVISION)}
        needed |= {key: (m.repo, m.revision) for key, m in CHAT_MODELS.items()}
        for key, (repo, revision) in needed.items():
            present = snapshot_dir(self.settings.hf_path, repo, revision).is_dir()
            required = key in ("embeddings", pick)
            ok &= self.result(
                True if present else (False if required else None),
                f"B5 weights {repo}@{revision[:7]}", "present" if present else ("MISSING (needed now)" if required else "missing (not the model chosen now)"),
            )  # fmt: skip
        return ok

    def check_env(self) -> bool:
        missing = [key for key in REQUIRED_ENV if not self.env.get(key)]
        if self.dry_run and missing:
            return self.result(None, "C1 env file", "not checked in a dry run (nothing is written)")
        if not self.settings.env_path.is_file():
            return self.result(
                False, "C1 env file", f"{self.settings.env_file} does not exist: run 'configure'"
            )
        if missing:
            return self.result(
                False,
                "C1 env file",
                f"missing values: {', '.join(missing)}: run 'configure' (and 'models' sets LLM_MODEL)",
            )
        ok, output = self.probe_ok(self.compose("config", "-q"))
        return self.result(ok, "C1 env file", "complete" if ok else output.strip()[-200:])

    # -------------------------------------------------------------- 2. configure

    def configure(self, interactive: bool = True) -> bool:
        """Write the env file of runbook section 2. Existing values are kept unless empty."""
        self.out.step("2. Configure the env file (runbook 2)")
        path = self.settings.env_path
        current = dict(self.env)
        dummy = self.settings.with_dummy
        updates = {
            "CONTAINER_LLM_BASE_URL": "http://vllm-chat:8000/v1",
            "CONTAINER_EMBEDDING_BASE_URL": "http://vllm-embed:8000/v1",
            "EMBEDDING_MODEL": EMBED_REPO,
            "LLM_API_KEY": "unused",
            "EMBEDDING_API_KEY": "unused",
        }
        generated = {
            "POSTGRES_USER": "latentia",
            "POSTGRES_DB": "latentia",
            "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
            "SESSION_SECRET": secrets.token_urlsafe(32),
            "APP_BIND": "127.0.0.1",
        }
        for key, value in generated.items():
            if not current.get(key):
                updates[key] = value
        if dummy:
            updates["CASE_SERVICE_URL"] = "http://127.0.0.1:8001"
            updates["CONTAINER_CASE_SERVICE_URL"] = "http://dummy_cases:8001"
            if not current.get("CASE_SERVICE_TOKEN"):
                updates["CASE_SERVICE_TOKEN"] = secrets.token_urlsafe(20)
        else:
            if not current.get("CASE_SERVICE_URL") or not current.get("CASE_SERVICE_TOKEN"):
                if not interactive:
                    raise StepFailed(
                        "the case service URL and token are missing: run 'configure' in the menu"
                    )
                url = input("Hosted case service URL (sent privately on the day): ").strip()
                import getpass  # only here: it needs a terminal

                token = getpass.getpass("Team token (hidden, not echoed): ").strip()
                if not url or not token:
                    raise StepFailed("the case service URL and token are both needed")
                updates |= {
                    "CASE_SERVICE_URL": url,
                    "CONTAINER_CASE_SERVICE_URL": url,
                    "CASE_SERVICE_TOKEN": token,
                }
        if not current.get("LLM_MODEL"):
            updates["LLM_MODEL"] = CHAT_MODELS["main"].repo  # 'models' sets the one it starts
            updates["CHAT_EXTRA_BODY"] = CHAT_MODELS["main"].chat_extra_body
        if self.dry_run:
            self.out.write(f"would write {sorted(updates)} to {path} (values not shown)", "INFO")
            return True
        text = (
            path.read_text(encoding="utf-8")
            if path.is_file()
            else "# Release settings written by scripts/release.py (runbook section 2).\n"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(update_env_text(text, updates), encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        self.reload_env()
        self.out.write(
            f"{path}: set {', '.join(sorted(updates))} (values not shown); kept {len(current)} existing",
            "INFO",
        )
        return self.check_env()

    # -------------------------------------------------------------- 3. models

    def models(self) -> bool:
        """Runbook section 1 and checklist D: both servers, served names, the probe."""
        self.out.step("3. Start the model servers (runbook 1, checklist D)")
        self.require_settings("vllm_image")
        s = self.settings
        key, why = choose_chat_model(free_memory_gb(), s.chat)
        if key is None:
            raise StepFailed(why)
        model = CHAT_MODELS[key]
        self.out.write(f"chat model: {model.repo} ({model.label}; {why})", "INFO")
        if not self.dry_run and not snapshot_dir(s.hf_path, model.repo, model.revision).is_dir():
            raise StepFailed(
                f"the weights of {model.repo}@{model.revision[:7]} are not in {s.hf_path}/hub (checklist B5)"
            )
        self.run(self.compose("up", "-d", "--wait", "qdrant", "postgres"), env=self.compose_env())
        existing = [n for n in VLLM_PORTS if self.probe_ok(["docker", "inspect", n])[0]]
        if existing:
            self.save_container_logs(*existing)
            self.run(["docker", "rm", "-f", *existing])
        embed_share = s.embed_share if s.embed_share is not None else EMBED_SHARE
        self.run(serve_command(
            name="vllm-embed", port=VLLM_PORTS["vllm-embed"], network=s.network, hf_home=s.hf_path,
            image=s.vllm_image, repo=EMBED_REPO, revision=EMBED_REVISION, share=embed_share, flags=EMBED_FLAGS,
        ))  # fmt: skip
        self.wait_ready("vllm-embed")
        parser = self.gemma_parser or "gemma4"
        flags = [parser if flag == GEMMA_PARSER else flag for flag in model.flags]
        self.run(serve_command(
            name="vllm-chat", port=VLLM_PORTS["vllm-chat"], network=s.network, hf_home=s.hf_path,
            image=s.vllm_image, repo=model.repo, revision=model.revision,
            share=s.chat_share if s.chat_share is not None else model.share,
            flags=flags, extra=shlex.split(s.chat_extra),
        ))  # fmt: skip
        self.wait_ready("vllm-chat")
        ok = self.check_served(model.repo)
        if not self.dry_run:
            path = s.env_path
            path.write_text(
                update_env_text(path.read_text(encoding="utf-8"), {"LLM_MODEL": model.repo, "CHAT_EXTRA_BODY": model.chat_extra_body}),
                encoding="utf-8",
            )  # fmt: skip
            self.reload_env()
            self.out.write(
                f"env file: LLM_MODEL={model.repo}, CHAT_EXTRA_BODY for {model.label}", "INFO"
            )
        return ok and self.probe()

    def wait_ready(self, name: str) -> None:
        """Wait for /health; stop at once if the container exits, quoting the root cause."""
        port, timeout = VLLM_PORTS[name], self.settings.start_timeout_s
        self.out.write(
            f"waiting for {name} on 127.0.0.1:{port} (up to {timeout // 60} min; loading takes minutes)"
        )
        if self.dry_run:
            return
        started, last_note = time.monotonic(), 0.0
        while time.monotonic() - started < timeout:
            if self.http_get(f"http://127.0.0.1:{port}/health")[0] == 200:
                self.result(True, f"{name} ready", f"after {time.monotonic() - started:.0f} s")
                return
            state = self.probe_ok(["docker", "inspect", "-f", "{{.State.Status}}", name])[1].strip()
            if state != "running":
                self.save_container_logs(name)
                _, logs = self.probe_ok(["docker", "logs", "--tail", "400", name])
                causes = [
                    line
                    for line in logs.splitlines()
                    if re.search(
                        r"Error|error:|out of memory|No available memory|KV cache memory", line
                    )
                ]
                for line in causes[-6:]:
                    self.out.write(f"  {line[-240:]}")
                raise StepFailed(f"{name} stopped ({state or 'gone'}): {memory_advice(logs)}")
            if time.monotonic() - last_note > 60:
                tail = (
                    self.probe_ok(["docker", "logs", "--tail", "1", name])[1].strip().splitlines()
                )
                self.out.write(f"  ... {tail[-1][-160:] if tail else 'starting'}")
                last_note = time.monotonic()
            time.sleep(5)
        self.save_container_logs(name)
        raise StepFailed(f"{name} not ready after {timeout} s; its log is saved in {self.evidence}")

    def check_served(self, chat_repo: str) -> bool:
        ok = True
        for name, expected in (("vllm-embed", EMBED_REPO), ("vllm-chat", chat_repo)):
            if self.dry_run:
                continue
            status, body = self.http_get(f"http://127.0.0.1:{VLLM_PORTS[name]}/v1/models")
            try:
                ids = (
                    [m.get("id") for m in json.loads(body).get("data", [])] if status == 200 else []
                )
            except (ValueError, AttributeError):
                ids = []
            ok &= self.result(
                ids == [expected],
                f"D2 served name of {name}",
                ", ".join(map(str, ids)) or f"HTTP {status}",
            )
        return ok

    def probe(self) -> bool:
        """Checklist D3: the probe in a one-off app container, on the compose network."""
        mount = f"{(REPO / 'infra' / 'vllm').as_posix()}:/srv/infra/vllm:ro"
        result = self.run(
            self.compose("run", "--rm", "--no-deps", "-v", mount, "app", "python", "/srv/infra/vllm/probe_models.py"),
            env=self.compose_env(), stream=True, check=False,
        )  # fmt: skip
        if not self.dry_run:
            path = self.evidence / f"probe-{datetime.now(UTC):%H%M%S}.log"
            path.write_text(redact(result.stdout, self.out.hidden), encoding="utf-8")
        passed = self.dry_run or "All model checks passed." in result.stdout
        return self.result(
            passed,
            "D3 model probe",
            "all model checks passed"
            if passed
            else "see the FAIL lines above and the table in checklist D3",
        )

    # -------------------------------------------------------------- 4. app

    def app(self) -> bool:
        """Runbook section 3 (and the dummy case service in a rehearsal)."""
        self.out.step("4. Start the app (runbook 3)")
        self.require_settings("app_tag")
        services = ["app"] + (["dummy_cases"] if self.settings.with_dummy else [])
        self.run(self.compose("up", "-d", "--no-build", *services), env=self.compose_env())
        if self.dry_run:
            return True
        url = self.settings.app_url.rstrip("/") + "/health"
        started = time.monotonic()
        status, body = 0, ""
        while time.monotonic() - started < 300:
            status, body = self.http_get(url)
            if status == 200:
                return self.result(
                    True, "E1 app /health", f"200 after {time.monotonic() - started:.0f} s"
                )
            time.sleep(3)
        return self.result(
            False,
            "E1 app /health",
            f"HTTP {status} {body[:200]} (docker compose logs app has the detail)",
        )

    # -------------------------------------------------------------- 5-6. smoke and acceptance

    def runner(self, suite: str) -> bool:
        """The acceptance runner in a one-off container of the app image (runbook 4 and 5)."""
        results = REPO / "tests" / "acceptance" / "results"
        results.mkdir(parents=True, exist_ok=True)
        args = ["run", "--rm", "--no-deps", "-e", "HOME=/tmp",
                "-v", f"{(REPO / 'tests' / 'acceptance').as_posix()}:/srv/tests/acceptance",
                "-v", f"{(REPO / 'data' / 'corpus').as_posix()}:/srv/data/corpus:ro"]  # fmt: skip
        if hasattr(os, "getuid"):  # Linux: the results belong to the user, not the image's
            args[3:3] = ["--user", f"{os.getuid()}:{os.getgid()}"]
        model = self.env.get("LLM_MODEL", "?")
        config = f"chat: {model}; embeddings: {EMBED_REPO}; vLLM image {self.settings.vllm_image}; {platform.machine()}; scripts/release.py"
        command = self.compose(*args, "app", "python", "-m", "municipal_assistant.acceptance",
                               "--suite", suite, "--app-url", "http://app:8000", "--model-config", config)  # fmt: skip
        result = self.run(command, env=self.compose_env(), stream=True, check=False)
        verdict = re.findall(r"^\s*(GO|NO-GO)\. Report: (\S+)", result.stdout, re.MULTILINE)
        if self.dry_run:
            return True
        if not verdict:
            return self.result(
                False, f"{suite} run", "the runner did not finish: read the output above"
            )
        go, report = verdict[-1]
        return self.result(go == "GO", f"{suite} run", f"{go}, report {report}")

    def smoke(self) -> bool:
        self.out.step("5. Smoke check on the empty index (runbook 4)")
        return self.runner("smoke")

    def accept(self) -> bool:
        self.out.step(f"6. Acceptance runs x{self.settings.runs} (runbook 5)")
        outcomes = [self.runner("acceptance") for _ in range(max(1, self.settings.runs))]
        self.out.write(
            "A failed gate is a NO-GO; other runs explain it, but never override it (runbook 5).",
            "INFO",
        )
        return all(outcomes)

    # -------------------------------------------------------------- 7. logs

    def logs(self) -> bool:
        """Runbook 3b: app and server logs, the audit log as CSV, and the secret check."""
        self.out.step("7. Keep the logs (runbook 3b)")
        stamp = datetime.now(UTC).strftime("%H%M%S")
        ok, app_log = self.probe_ok(self.compose("logs", "-t", "--no-color", "app"))
        if ok and not self.dry_run:
            log = redact(app_log, self.out.hidden)  # the app redacts too; this is a second net
            (self.evidence / f"app-{stamp}.log").write_text(log, encoding="utf-8")
        self.save_container_logs(*VLLM_PORTS)
        query = (
            "COPY (SELECT ts, request_id, actor, role, action, target, outcome, latency_ms, model_config "
            "FROM audit_log WHERE ts > now() - make_interval(hours => 6) ORDER BY ts, id) TO STDOUT WITH (FORMAT csv, HEADER)"
        )
        psql = f'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "{query}"'
        ok, csv = self.probe_ok(self.compose("exec", "-T", "postgres", "sh", "-c", psql))
        if ok and not self.dry_run:
            (self.evidence / f"audit-{stamp}.csv").write_text(csv, encoding="utf-8")
        self.result(ok, "audit log exported", f"audit-{stamp}.csv" if ok else csv.strip()[-160:])
        return self.secret_check()

    def secret_check(self) -> bool:
        """Release criterion H9: no secret value in the evidence or the results (names only)."""
        folders = [self.evidence, REPO / "tests" / "acceptance" / "results"]
        clean = True
        for key in ("CASE_SERVICE_TOKEN", "SESSION_SECRET", "POSTGRES_PASSWORD"):
            value = self.env.get(key, "")
            if not value:
                self.result(None, f"secret check {key}", "empty, not checked")
                continue
            found = [
                str(path.relative_to(REPO))
                for folder in folders if folder.is_dir()
                for path in folder.rglob("*") if path.is_file() and value in path.read_text(encoding="utf-8", errors="ignore")
            ]  # fmt: skip
            clean &= self.result(
                not found,
                f"secret check {key}",
                f"FOUND in {', '.join(found[:5])}: do not share them" if found else "not found",
            )
        return clean

    # -------------------------------------------------------------- 9. stop

    def stop(self) -> bool:
        """Runbook 9: logs first, then compose down (volumes kept) and the servers removed."""
        self.out.step("9. Stop (runbook 9)")
        self.logs()
        self.run(self.compose("down"), env=self.compose_env(), check=False)
        self.run(["docker", "rm", "-f", *VLLM_PORTS], check=False)
        return self.result(
            True,
            "stopped",
            "volumes kept; 'docker compose down -v' would delete the index and the database (runbook 8)",
        )

    # -------------------------------------------------------------- all

    def all(self) -> bool:
        steps = []
        if any(not self.env.get(k) for k in REQUIRED_ENV):
            # First: the check reads the env file, and fails while it is incomplete.
            steps.append(lambda: self.configure(interactive=sys.stdin.isatty()))
        steps += [self.check, self.models, self.app, self.smoke, self.accept, self.logs]
        for step in steps:
            if not step():
                self.out.write(
                    "Stopped at the first failure. Fix it, then rerun this step from the menu.",
                    "FAIL",
                )
                return False
        self.out.write(
            "All steps passed. Read report.md of each run for the go/no-go (runbook 7).", "PASS"
        )
        return True


# ------------------------------------------------------------------ menu and CLI

MENU = [
    ("1", "check", "Check the machine (GPU, Docker, vLLM, weights, ports, env)"),
    ("2", "configure", "Configure the env file (asks only for the case-service URL and token)"),
    ("3", "models", "Start the model servers and run the probe"),
    ("4", "app", "Start the app"),
    ("5", "smoke", "Smoke check (on the empty index)"),
    ("6", "accept", "Acceptance runs"),
    ("7", "logs", "Keep the logs and run the secret check"),
    ("9", "stop", "Stop everything (logs first; volumes kept)"),
    ("a", "all", "Run every step, stopping at the first failure"),
    ("q", "quit", "Quit"),
]


def run_step(release: Release, name: str) -> bool:
    try:
        return getattr(release, name)()
    except StepFailed as error:
        release.out.write(str(error), "FAIL")
        return False
    except KeyboardInterrupt:
        release.out.write("interrupted", "FAIL")
        return False


def menu(release: Release) -> int:
    s = release.settings
    while True:
        release.out.write()
        release.out.write("Latentia release installer (docs/release-runbook.md)", "STEP")
        release.out.write(
            f"  project {s.project} | env {s.env_file} | app {s.app_tag or '?'} | vLLM {s.vllm_image or '?'}"
        )
        release.out.write(
            f"  chat {s.chat} | dummy {'yes' if s.with_dummy else 'no'} | evidence {release.evidence.relative_to(REPO)}"
        )
        for key, _, text in MENU:
            print(f"  {key}) {text}")
        choice = input("Choose: ").strip().lower()
        names = {key: name for key, name, _ in MENU}
        if choice in ("q", ""):
            return 0
        if choice not in names:
            continue
        name = names[choice]
        if name == "stop" and input("Stop everything? Type yes: ").strip().lower() != "yes":
            continue
        run_step(release, name)
        input("Press Enter for the menu...")


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, Settings]:
    saved = Settings.load()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", nargs="?", choices=[name for _, name, _ in MENU if name != "quit"])
    parser.add_argument(
        "--dry-run", action="store_true", help="print the commands without running them"
    )
    for f in fields(Settings):
        flag = "--" + f.name.replace("_", "-")
        if isinstance(getattr(saved, f.name), bool):
            parser.add_argument(flag, action=argparse.BooleanOptionalAction, default=None)
        else:
            kind = {"int": int, "float": float, "float | None": float}.get(str(f.type), str)
            parser.add_argument(flag, type=kind, default=None, metavar=f.name.upper())
    args = parser.parse_args(argv)
    for f in fields(Settings):
        value = getattr(args, f.name)
        if value is not None:
            setattr(saved, f.name, value)
    if saved.chat not in ("auto", *CHAT_MODELS):
        parser.error(f"--chat must be auto, {', '.join(CHAT_MODELS)}")
    return args, saved


def main(argv: list[str] | None = None) -> int:
    args, settings = parse_args(sys.argv[1:] if argv is None else argv)
    if not args.dry_run:
        settings.save()
    release = Release(settings, dry_run=args.dry_run)
    release.out.write(f"transcript: {release.out.transcript.relative_to(REPO)}", "INFO")
    if args.step:
        return 0 if run_step(release, args.step) else 1
    return menu(release)


if __name__ == "__main__":
    sys.exit(main())
