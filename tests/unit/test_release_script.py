"""The release installer (scripts/release.py, D-047): its pure helpers, and its agreement
with docs/release-runbook.md, which stays the manual fallback."""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNBOOK = (REPO / "docs" / "release-runbook.md").read_text(encoding="utf-8")


def load_release():
    spec = importlib.util.spec_from_file_location("release", REPO / "scripts" / "release.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["release"] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


release = load_release()


# ---------------------------------------------------------------- env file


def test_parse_env_reads_comments_quotes_and_export_as_compose_does():
    text = (
        "# a comment\n"
        "\n"
        "SEED_ADMIN_PASSWORD=abc123  # a comment after the value\n"
        "export CASE_SERVICE_URL=http://127.0.0.1:8001\n"
        'CHAT_EXTRA_BODY=\'{"chat_template_kwargs": {"enable_thinking": false}}\'\n'
        'QUOTED="a # not a comment"\n'
        "EMPTY=\n"
    )
    assert release.parse_env(text) == {
        "SEED_ADMIN_PASSWORD": "abc123",
        "CASE_SERVICE_URL": "http://127.0.0.1:8001",
        "CHAT_EXTRA_BODY": '{"chat_template_kwargs": {"enable_thinking": false}}',
        "QUOTED": "a # not a comment",
        "EMPTY": "",
    }


def test_update_env_replaces_in_place_appends_and_keeps_the_rest():
    text = "# header\nLLM_MODEL=old\n# LLM_MODEL=commented out\nOTHER=1\n"
    updated = release.update_env_text(
        text, {"LLM_MODEL": "Qwen/Qwen3.5-9B", "CHAT_EXTRA_BODY": release.QWEN_EXTRA_BODY}
    )
    assert updated.splitlines()[:4] == [
        "# header",
        "LLM_MODEL=Qwen/Qwen3.5-9B",
        "# LLM_MODEL=commented out",
        "OTHER=1",
    ]
    # The JSON value is quoted so that compose and the parser read it back unchanged.
    assert release.parse_env(updated)["CHAT_EXTRA_BODY"] == release.QWEN_EXTRA_BODY
    assert updated.endswith("\n")


def test_secrets_are_found_by_key_name_and_redacted():
    env = {
        "CASE_SERVICE_TOKEN": "tok-123456",
        "POSTGRES_PASSWORD": "pw-abcdef",
        "SESSION_SECRET": "s" * 40,
        "LLM_API_KEY": "unused",
        "LLM_MODEL": "Qwen/Qwen3.5-9B",
        "SHORT_TOKEN": "abc",  # too short to redact safely
    }
    hidden = release.secret_values(env)
    assert set(hidden) == {"tok-123456", "pw-abcdef", "s" * 40, "unused"}
    assert release.redact("token tok-123456 and pw-abcdef", hidden) == "token *** and ***"


# ---------------------------------------------------------------- decisions


def test_parse_version_reads_only_a_line_that_is_a_version():
    # Real output of `vllm --version` in the 0.34 image: a torch warning comes after it.
    output = (
        "0.34.0\n"
        "W1202 21:09:26.567000 1 torch/_library/opaque_object.py:211] typ='value' is deprecated\n"
    )
    assert release.parse_version(output) == (0, 34, 0)
    assert release.parse_version("0.17\n") == (0, 17)
    assert release.parse_version("v0.20.1rc1") == (0, 20, 1)
    assert release.parse_version("RuntimeError: Failed to infer device type") is None


@pytest.mark.parametrize(
    ("free_gb", "requested", "expected"),
    [
        (60, "auto", "main"),
        (50, "auto", "main"),
        (49, "auto", "fallback1"),
        (30, "auto", "fallback1"),
        (29, "auto", None),
        (None, "auto", None),
        (None, "fallback2", "fallback2"),
        (10, "main", "main"),  # an explicit choice is never second-guessed
    ],
)
def test_choose_chat_model_follows_checklist_a2(free_gb, requested, expected):
    chosen, why = release.choose_chat_model(free_gb, requested)
    assert chosen == expected and why


HELP = (
    "  --tool-call-parser {apertus,gemma4,hermes,mistral,qwen3_coder,qwen3_xml} or name\n"
    "  --reasoning-parser REASONING_PARSER\n"
    "  --language-model-only, --no-language-model-only\n"
)


def test_tool_parsers_and_the_gemma_name_come_from_the_help():
    parsers = release.tool_parsers(HELP)
    assert {"qwen3_coder", "gemma4", "mistral"} <= parsers
    assert release.gemma_parser_name(parsers) == "gemma4"
    assert release.gemma_parser_name({"gemma3", "hermes"}) == "gemma3"
    assert release.gemma_parser_name({"hermes"}) is None
    assert release.tool_parsers("RuntimeError: no GPU") == set()


def test_serve_command_is_the_runbook_vllm_run():
    model = release.CHAT_MODELS["fallback1"]
    command = release.serve_command(
        name="vllm-chat",
        port=8200,
        network="latentia_default",
        hf_home=Path("/home/u/.cache/huggingface"),
        image="nvcr.io/nvidia/vllm:tag",
        repo=model.repo,
        revision=model.revision,
        share=model.share,
        flags=model.flags,
        extra=["--quantization", "fp8"],
    )
    joined = " ".join(command)
    assert command[:4] == ["docker", "run", "-d", "--name"]
    assert "--network latentia_default --gpus all --ipc=host" in joined
    assert "-v /home/u/.cache/huggingface/hub:/root/.cache/huggingface/hub" in joined
    assert "-e HF_HUB_OFFLINE=1 --entrypoint vllm -p 127.0.0.1:8200:8000" in joined
    assert f"nvcr.io/nvidia/vllm:tag serve Qwen/Qwen3.5-9B --revision {model.revision}" in joined
    assert joined.endswith("--gpu-memory-utilization 0.2 --quantization fp8")


def test_snapshot_dir_matches_the_runbook_b5_layout():
    path = release.snapshot_dir(Path("/hf"), "BAAI/bge-m3", "abc")
    assert path.as_posix() == "/hf/hub/models--BAAI--bge-m3/snapshots/abc"


# ---------------------------------------------------------------- agreement with the runbook


def runbook_exports() -> dict[str, str]:
    return dict(re.findall(r"export (\w+_REV)=([0-9a-f]{40})", RUNBOOK))


def test_revisions_are_the_runbook_ones():
    exports = runbook_exports()
    assert exports["EMBED_REV"] == release.EMBED_REVISION
    assert exports["QWEN_REV"] == release.CHAT_MODELS["main"].revision
    assert exports["QWEN9B_REV"] == release.CHAT_MODELS["fallback1"].revision
    assert exports["GEMMA_REV"] == release.CHAT_MODELS["fallback2"].revision


@pytest.mark.parametrize("key", ["main", "fallback1", "fallback2"])
def test_chat_models_use_the_runbook_commands(key):
    model = release.CHAT_MODELS[key]
    block = re.search(
        r"serve " + re.escape(model.repo) + r" --revision[^`]*?```", RUNBOOK, re.DOTALL
    )
    assert block, f"no serve command for {model.repo} in the runbook"
    text = block.group(0)
    assert f"--gpu-memory-utilization {model.share:g}" in text
    for flag in model.flags:
        if flag == release.GEMMA_PARSER:
            assert '"$GEMMA_PARSER"' in text
        else:
            assert flag in text, f"{flag} missing from the runbook command of {model.repo}"


def test_embedding_server_uses_the_runbook_command():
    block = re.search(r"serve BAAI/bge-m3 --revision[^`]*?```", RUNBOOK, re.DOTALL)
    assert block
    for flag in release.EMBED_FLAGS:
        assert flag in block.group(0)
    assert f"--gpu-memory-utilization {release.EMBED_SHARE:g}" in block.group(0)


def test_settings_survive_a_save_and_a_load(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "SETTINGS_FILE", tmp_path / "settings.json")
    settings = release.Settings(project="latentia-rehearsal", chat="fallback1", chat_share=0.78)
    settings.save()
    assert release.Settings.load() == settings
    (tmp_path / "settings.json").write_text('{"chat": "main", "unknown": 1}', encoding="utf-8")
    assert release.Settings.load().chat == "main"  # unknown keys are ignored


def test_saved_container_logs_are_masked_before_they_reach_the_disk(tmp_path, monkeypatch):
    """Found in the 3 Dec review (D-051): the probe output was masked, the saved app and
    vLLM logs were not; the secret check would report a leak, but the file kept it."""
    monkeypatch.setattr(release, "REPO", tmp_path)
    monkeypatch.setattr(release, "RELEASE_DIR", tmp_path / "release")
    env = tmp_path / ".env"
    env.write_text("CASE_SERVICE_TOKEN=team-token-value-123\n", encoding="utf-8")
    run = release.Release(release.Settings(env_file=str(env)))
    monkeypatch.setattr(
        run, "probe_ok", lambda *a, **k: (True, "GET /cases Bearer team-token-value-123")
    )
    run.save_container_logs("vllm-chat")
    [saved] = (tmp_path / "release").glob("*/vllm-chat-*.log")
    text = saved.read_text(encoding="utf-8")
    assert "team-token-value-123" not in text and "***" in text


@pytest.mark.parametrize(
    ("log", "expected"),
    [
        (
            "ValueError: Free memory on device (30.1/119.7 GiB) on startup is less than desired "
            "GPU memory utilization (0.33, 39.5 GiB).",
            "smaller --chat-share",
        ),
        (
            "ValueError: No available memory for the cache blocks. Try increasing "
            "`gpu_memory_utilization` when initializing the engine.",
            "larger --chat-share",
        ),
        (
            "4.00 GiB KV cache is needed, which is larger than the available KV cache memory "
            "(2.10 GiB).",
            "larger --chat-share",
        ),
        ("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate", "--enforce-eager"),
        ("RuntimeError: something else", "runbook 1, step 2"),
    ],
)
def test_memory_advice_follows_the_error_in_the_log(log, expected):
    """The two share errors need opposite remedies (D-051): the log's message decides."""
    assert expected in release.memory_advice(log)
