# Release runbook — Friday 4 December 2026

How to deploy the Latentia assistant on the shared DGX Spark, check it and decide go or no-go. Written for whoever runs the release (Lorenzo, the frontend and databases owner, or a Claude session helping them).

- **Sequence:** 5-minute presentation, then deploy, then rerun the tests against the hosted services.
- **The order of work on the day, on one page:** [release-day-steps.md](release-day-steps.md).
- **Markers:** **TO DECIDE** marks a choice still open; **TO VERIFY** marks a fact to check on the day, because it changes between releases.
- **Rehearsed on 28 Nov, and with the chat on 1 Dec (D-041):** the steps marked *(rehearsed)*, in compose on the development PC (amd64) with Ollama in place of vLLM. On 1 Dec: the model probe (checklist D3) passed in the app container, the smoke check (section 4) was GO on the empty index, the acceptance run (section 5) GO 8/8, and the logs were saved as in section 3b. The images themselves are built and checked for arm64.
- **Rehearsed with vLLM on 2 Dec (D-045, D-047):** the vLLM commands of section 1 ran in Docker on the development GPU (vLLM 0.34, Qwen3.5-4B and 9B, bge-m3), with the probe, the smoke check and the acceptance runs. Then the installer ran every step from an empty rehearsal project; the second run passed all of them (SM-01 GO, acceptance GO 8/8). What it taught is folded into sections 0b and 1: `--entrypoint`, `--gpus all` for the checks, `--language-model-only`, and a warm-up before the smoke check.

## The installer: the same steps behind a menu (D-047)

`scripts/release.py` runs the commands of this runbook in order, from the repository root, with the machine's `python3` (standard library only: no uv, no venv). Each command is printed before it runs. Each step ends with PASS or FAIL, and `all` stops at the first failure. **This runbook stays the manual fallback:** everything the installer does can be typed by hand from the sections below.

```bash
python3 scripts/release.py --vllm-image nvcr.io/nvidia/vllm:$VLLM_TAG --app-tag $TAG \
  --hf-home "$HF_HOME" --runs 3        # once: the settings are remembered (no secrets)
python3 scripts/release.py             # then the menu
```

| Menu | Step | Runbook |
| --- | --- | --- |
| 1 | Check the machine | checklist A, B and C1 |
| 2 | Configure the env file: random secrets; asks only for the case-service URL and token (hidden) | section 2 |
| 3 | Start the model servers: picks the main model or fallback 1 from the free memory; served names; probe | section 1, checklist D |
| 4 | Start the app | section 3 |
| 5 | Smoke check on the empty index | section 4 |
| 6 | Acceptance runs (`--runs`) | section 5 |
| 7 | Keep the logs, export the audit log, run the secret check | section 3b |
| 9 | Stop (logs first; volumes kept) | section 9 |
| a | All of 1–7, stopping at the first failure (2 first, when the env file is incomplete) | |

- **Smoke and acceptance run in a one-off container of the app image** on the compose network (`--app-url http://app:8000`), with `tests/acceptance` and `data/corpus` mounted, so the Spark needs neither uv nor a laptop. The results land in `tests/acceptance/results/` as usual.
- **Evidence:** every run writes a transcript, `output/release/<date>/installer-<time>.log`, with secrets masked. The server logs are saved before any container is removed, and the probe output is kept too.
- **Choices it does not make for you:** go or no-go (read each `report.md`, section 7); a fallback after a failure (rerun menu 3 with `--chat fallback1` or `fallback2`); the memory remedies of section 1, step 2 (`--chat-extra "--enforce-eager"`, or a share with `--chat-share`).
- `--dry-run` prints the commands that change something without running them. Read-only checks still run.
- `APP_BIND` is written as `127.0.0.1`. If a laptop must reach the UI, set the Spark's LAN address in the env file before menu 4.
- **Rehearsal on a development PC:** `--project latentia-rehearsal` (own volumes), `--with-dummy` (the dummy instead of the hosted case service), and `--chat`, `--chat-share`, `--embed-share`, `--chat-extra` to fit a small GPU.

## 0. The day before (checklist)

- [ ] **Code:** the release commit is merged and tagged; every test passes (`uv run pytest`, ruff, ty, `node --test frontend/tests/`).
- [ ] **OCR models:** present and verified (`uv run python -m municipal_assistant.ingestion.ocr prepare`). They are baked into the image, because the Spark may be offline.
- [ ] **Images built for arm64** and tagged with the release candidate:

  ```bash
  TAG=rc-20261203-$(git rev-parse --short HEAD)
  docker buildx build --platform linux/arm64 -f app/Dockerfile -t latentia-app:$TAG --load .
  docker buildx build --platform linux/arm64 -f dummy_cases/Dockerfile -t latentia-dummy-cases:$TAG --load .
  docker save latentia-app:$TAG latentia-dummy-cases:$TAG -o latentia-$TAG.tar
  ```

  Keep the previous good tag's tar too: it is the rollback.

  **On the development PC,** Avast's HTTPS scanning re-signs every TLS connection with its own root, which the build containers do not trust, so `uv sync` in the Dockerfiles fails with "client error (Connect)" (D-041). Either pause Avast's HTTPS scanning for the build, or build from local copies of the Dockerfiles that trust the Avast root as a build secret, as on 1 Dec (D-041 gives the commands). Nothing of it reaches the image, and the Spark needs neither. Built that way on 1 Dec: both arm64 images report `aarch64`.
- [ ] **On the Spark:** the repository is cloned at the release commit. The tar is copied over (scp or USB) and loaded with `docker load -i latentia-$TAG.tar`.
  - Building on the Spark instead also works when it has network: `docker compose build`, native arm64.
- [ ] **vLLM container:** pick the newest `nvcr.io/nvidia/vllm` tag from the [NGC catalog](https://catalog.ngc.nvidia.com/orgs/nvidia/containers/vllm) and write it down here: `VLLM_TAG=__________` (**TO VERIFY**). NVIDIA's [Spark playbook](https://build.nvidia.com/spark/vllm/instructions) uses this container; some tags need NGC credentials (`docker login nvcr.io`). It must be vLLM ≥ 0.17 (Qwen3.6 recipe, D-022); ideally close to **0.34**, the version tested on 2 Dec (D-045: `--language-model-only`, `qwen3_coder`, `--runner pooling`). **Plan B image:** `vllm/vllm-openai:v0.34.0`, the exact image tested; it is published for arm64 too, but untested on the GB10 (checklist A3 and B3 tell).
- [ ] **Pin the four model revisions** and write them down here. On any machine with network:

  ```bash
  for repo in BAAI/bge-m3 Qwen/Qwen3.6-35B-A3B-FP8 RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic \
              Qwen/Qwen3.5-9B; do
    uv run --no-project --with huggingface_hub python -c \
      "from huggingface_hub import HfApi; import sys; print(sys.argv[1], HfApi().model_info(sys.argv[1]).sha)" "$repo"
  done
  ```

  Revisions read on 30 Nov and checked again on 2 Dec. That day Gemma's moved to `24225d6`: tokenizer metadata and a final newline in the chat template, same weights, so the pin follows it (D-046). All four repositories are public; none is gated. Rerun the loop the day before; if a revision changed, decide whether to keep the pinned one.

  ```bash
  export EMBED_REV=5617a9f61b028005a4858fdac845db406aefb181
  export QWEN_REV=c653bba46dfa06e9658dcc0b0dc87fe4685f14a2
  export QWEN9B_REV=c202236235762e1c871ad0ccb60c8ee5ba337b9a
  export GEMMA_REV=24225d6fc3613bb4367d1b48953d2c35722c9135
  ```

  | Model | Role | Repository size |
  | --- | --- | --- |
  | `BAAI/bge-m3` | embeddings | 4.6 GB (weights about 2.3 GB, plus other formats) |
  | `Qwen/Qwen3.6-35B-A3B-FP8` | chat, main (D-022) | 37.5 GB |
  | `Qwen/Qwen3.5-9B` | chat, fallback 1 (D-046): the only model tested end to end on vLLM, GO 8/8 twice (D-045) | 19.3 GB |
  | `RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic` | chat, fallback 2: another family, if the Qwen family itself fails | 28.7 GB |

- [ ] **Weights and the vLLM image reach the Spark without the slot's network.** The Spark is available only on Friday morning (D-022), and about 90 GB of weights plus the image would take long on an unknown link. Prepare **plan B on an external SSD (≥ 150 GB)**:

  ```bash
  export HF_HOME=/media/ssd/hf      # the SSD: becomes the Spark's cache, copied or mounted as is
  for spec in "BAAI/bge-m3 $EMBED_REV" "Qwen/Qwen3.6-35B-A3B-FP8 $QWEN_REV" \
              "Qwen/Qwen3.5-9B $QWEN9B_REV" \
              "RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic $GEMMA_REV"; do
    set -- $spec; uvx --from huggingface_hub hf download "$1" --revision "$2"
  done
  docker pull --platform linux/arm64 nvcr.io/nvidia/vllm:$VLLM_TAG
  docker save nvcr.io/nvidia/vllm:$VLLM_TAG -o /media/ssd/vllm-$VLLM_TAG.tar
  ```

  On the Spark, if its network is fast, download the same way, **bge-m3 and Qwen first** (the slot needs only those); start the fallbacks in the background.

  **Decided on 1 Dec:** the organisers download the weights on the Spark. They receive the four repositories with the pinned revisions above, and the NGC vLLM container (≥ 0.17). **Changed on 2 Dec (D-046):** Qwen3.5-9B replaces Ministral, and Gemma's pin moved to `24225d6`; the updated request is in `docs/organisers-models-request.md`. On Friday, checklist B5 confirms the revisions are there; if one is missing, download it as above, bge-m3 and Qwen first. The SSD stays a fallback only.
- [ ] **A `.env` written on the Spark** (section 2), with fresh random secrets. It is never copied into an image or a chat.
- [ ] **Free memory:** the Spark is shared. Check how much of the 128 GB unified memory is free (checklist A) and size `--gpu-memory-utilization` in section 1.

## 0b. On the Spark: checklist for the first 45 minutes

The Spark is seen for the first time on Friday morning (D-022), so nothing about it is rehearsed. Work down this list in order; every item has a command, what to expect, and what to do if it fails. Paste the shared settings of section 1, step 1, first. Tick each box in a copy of this file and keep it with the evidence.

**A. The machine (5 min)**

- [ ] **A1 Architecture and GPU:** `uname -m` prints `aarch64`; `nvidia-smi` shows the GB10 GPU and a driver version. The memory columns may read "Not Supported" on unified memory (**TO VERIFY**): use A2 for memory.
- [ ] **A2 Free memory and other users:** `free -g` (column *available*) and `docker ps --format '{{.Names}}  {{.Image}}'`.
  - ≥ 50 GB available: the main model (section 1, step 4).
  - 30–50 GB: fallback 1, Qwen3.5-9B (step 5).
  - Gemma (step 6) only if the Qwen family itself fails (parser, template), with about 40 GB available.
  - Less than 30 GB: tell the organisers.
- [ ] **A3 Docker, Compose and GPUs in containers:** `docker compose version` prints v2 (the plugin is a separate package on some systems), then `docker run --rm --gpus all --entrypoint nvidia-smi "$VLLM_IMAGE" -L` lists the GPU. If the image is missing: `docker load -i vllm-$VLLM_TAG.tar` from the SSD. **Always give `--entrypoint`** (here and below): the upstream image `vllm/vllm-openai` already starts `vllm serve`, so without it a command such as `nvidia-smi -L` becomes `vllm serve nvidia-smi -L` (found in the local test, D-045). With `--entrypoint`, every command works with the NGC image and with the upstream one.
- [ ] **A4 Disk:** `df -h "$HF_HOME" /var/lib/docker`: about 120 GB free if the weights still have to be downloaded or copied.
- [ ] **A5 Ports free:** `ss -ltn | grep -E ':(8000|8100|8200|5432|6333|6334)\b'` prints nothing. The app reaches the databases and vLLM over the compose network, so only these host ports can clash. If 5432 is taken, set `POSTGRES_PORT` in `.env`; for any other, agree a change with whoever holds it.

**B. Software (10 min)**

- [ ] **B1 Release commit:** `git describe --tags --exact-match` prints the release tag; `git status --short` prints nothing.
- [ ] **B2 Our images are arm64:** `docker image inspect --format '{{.Architecture}}' latentia-app:$TAG latentia-dummy-cases:$TAG` prints `arm64` twice. If missing: `docker load -i latentia-$TAG.tar`.
- [ ] **B3 vLLM version:** `docker run --rm --gpus all --entrypoint vllm "$VLLM_IMAGE" --version` is 0.17 or newer (the Qwen3.6 recipe). Older: look for a newer NGC tag before going on. `--gpus all` is needed even for `--version`: without a GPU, vLLM stops with "Failed to infer device type".
- [ ] **B4 Parser names in this vLLM:**

  ```bash
  docker run --rm --gpus all --entrypoint vllm "$VLLM_IMAGE" serve --help=all > /tmp/vllm-help.txt 2>&1
  grep -A3 -E -- '--tool-call-parser' /tmp/vllm-help.txt || tail -5 /tmp/vllm-help.txt
  docker run --rm --gpus all --entrypoint python3 "$VLLM_IMAGE" -c "from vllm.reasoning import ReasoningParserManager as M; f = getattr(M, 'list_registered', None); print(sorted(f() if f else M.reasoning_parsers))" 2>/dev/null | tail -1
  ```

  - The tool-parser list must contain `qwen3_coder` (main model and fallback 1). Write down the Gemma 4 tool parser for fallback 2 as `GEMMA_PARSER=________` (vLLM 0.34 lists `gemma4`). If `qwen3_coder` is missing, try `hermes` for Qwen, and let the probe decide.
  - The reasoning-parser list (last command) must contain `qwen3`. Since vLLM 0.3x, `--reasoning-parser` is a free text field and its help lists no names, so a `grep` of the help alone would wrongly suggest that it is missing.
  - If the first `grep` prints only error lines, the help itself failed: read `/tmp/vllm-help.txt`.
  - `grep -c -- '--language-model-only' /tmp/vllm-help.txt` prints 1 or more: the flag of section 1, step 4, exists. If it prints 0, use the `--limit-mm-per-prompt` form given there.
- [ ] **B5 Weights at the pinned revisions** (the servers run offline):

  ```bash
  for pair in "BAAI/bge-m3 $EMBED_REV" "Qwen/Qwen3.6-35B-A3B-FP8 $QWEN_REV" \
              "Qwen/Qwen3.5-9B $QWEN9B_REV" \
              "RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic $GEMMA_REV"; do
    set -- $pair; d="$HF_HOME/hub/models--${1//\//--}/snapshots/$2"
    [ -d "$d" ] && echo "ok       $1" || echo "MISSING  $1"
  done
  ```

  bge-m3 and Qwen3.6 must be `ok` before going on; the fallbacks (Qwen3.5-9B first) can finish downloading in the background (section 0).

**C. Configuration (5 min)**

- [ ] **C1 `.env` complete:** `docker compose config -q && echo complete` names any missing required variable. Never run `docker compose config` **without** a filter where others can see the screen: it prints the resolved secrets.
- [ ] **C2 The app points at the servers:**

  ```bash
  docker compose config | grep -E '^\s+(LLM_BASE_URL|LLM_MODEL|EMBEDDING_BASE_URL|EMBEDDING_MODEL|CHAT_EXTRA_BODY):'
  ```

  Expected: `http://vllm-chat:8000/v1`, `http://vllm-embed:8000/v1`, the served ids of section 1, and the `CHAT_EXTRA_BODY` that matches the chat model (section 2).

**D. The model servers (15 min)**

- [ ] **D1 Start them:** section 1, steps 3 and 4 (or the fallback), then wait for step 7's `ready`. Watch `docker logs -f vllm-chat` for errors; the out-of-memory remedies are in section 1, step 2.
- [ ] **D2 Served names:** `curl -s 127.0.0.1:8100/v1/models` and `curl -s 127.0.0.1:8200/v1/models` list exactly `BAAI/bge-m3` and the chat id.
- [ ] **D3 Model probe**, through the app's own code, with the app's environment, on the compose network:

  ```bash
  APP_TAG=$TAG docker compose run --rm --no-deps \
    -v "$PWD/infra/vllm:/srv/infra/vllm:ro" app python /srv/infra/vllm/probe_models.py \
    2>&1 | tee "$EVIDENCE/probe-$(date -u +%H%M%S).log"
  ```

  The `tee` keeps the output (section 3b): the container is removed when the probe ends. It must end with `All model checks passed.` (a `WARN` on latency is allowed; note it). On a `FAIL`:

  | Check | Likely cause | Action |
  | --- | --- | --- |
  | `config` | `LLM_MODEL` or `CHAT_EXTRA_BODY` in `.env` | fix `.env` (C2) |
  | `embed` | wrong model or server down | D2; `docker logs vllm-embed` |
  | `answer` | structured output refused, or `length` | the server log names the problem; `length` usually means thinking is on |
  | `thinking` | the reasoning switch has no effect | check `CHAT_EXTRA_BODY` against the model card's chat-template option |
  | `read_tool` / `write_tool` "written as text" | wrong or missing tool parser | try the other candidate parser (B4); if none works, the next fallback model |

**E. The app (5 min)**

- [ ] **E1 Start it:** section 3; `/health` must answer 200.
- [ ] **E2 Smoke check:** section 4, on the empty index.

**F. Decision at about minute 45**

- Main model: probe and smoke passed → continue with section 5.
- Otherwise fallback 1, then fallback 2, repeating D and E with each. A fallback is a model change: write it into the `--model-config` of every run.
- None passes: no-go, explained with the template of section 7, quoting the probe's output.

## 1. Start the model servers (vLLM)

Both servers run in the NVIDIA vLLM container on the compose network, so the app reaches them by name (`vllm-embed`, `vllm-chat`). The loopback ports are only for the checks. **Only one chat model runs at a time** next to bge-m3: a fallback means stopping the main model first.

1. **Shared settings** for every command below (paste once per shell):

   ```bash
   cd ~/latentia                               # the repository, at the release commit
   export COMPOSE_PROJECT_NAME=latentia        # compose.yaml also says name: latentia
   export VLLM_IMAGE=nvcr.io/nvidia/vllm:$VLLM_TAG
   export HF_HOME=$HOME/.cache/huggingface     # or the plan-B SSD path
   export EMBED_REV=... QWEN_REV=... QWEN9B_REV=... GEMMA_REV=...   # section 0
   export EVIDENCE="$PWD/output/release/$(date -u +%Y%m%d)"   # logs to keep (section 3b)
   mkdir -p "$EVIDENCE"
   VLLM_RUN=(docker run -d --network ${COMPOSE_PROJECT_NAME}_default
     --gpus all --ipc=host --ulimit memlock=-1 --ulimit stack=67108864
     -v "$HF_HOME/hub":/root/.cache/huggingface/hub -e HF_HUB_OFFLINE=1
     --entrypoint vllm)
   ```

   - `HF_HUB_OFFLINE=1`: a missing or wrong revision fails at once, instead of starting a 37 GB download in the slot.
   - `--entrypoint vllm`: the commands below say `"$VLLM_IMAGE" serve <model>`, which works with the NGC image and with the upstream `vllm/vllm-openai` (whose own entrypoint is already `vllm serve`).
   - Only `hub/` is mounted: a Hugging Face token stored in `$HF_HOME` (`token`, `stored_tokens`) stays out of the containers. The servers need none: the weights are public and already on disk.
   - Start the databases first: `docker compose up -d qdrant postgres` creates the network.

2. **Memory.** `--gpu-memory-utilization` is a share of the **whole** 128 GB, and each server reserves its share at start-up. About 50–60 GB are expected to be free (D-022).

   | Server | Weights | Share | Reserved | Left for KV cache and graphs |
   | --- | --- | --- | --- | --- |
   | bge-m3 | ~2.3 GB | 0.05 | 6.4 GB | plenty |
   | Qwen3.6-35B-A3B-FP8 | 37.5 GB | 0.33 | 42 GB | ~4.5 GB: enough for 16k tokens × a few sequences |
   | Qwen3.5-9B (bf16, `--language-model-only`) | ~18 GB | 0.20 | 25.6 GB | ~5 GB: the hybrid attention keeps the KV cache small (31,905 tokens fitted in 1.87 GiB, D-045) |
   | Gemma 4 26B-A4B FP8 | 28.7 GB | 0.30 | 38 GB | ~9 GB |

   If the chat server stops at start-up, read the error in its log: the installer prints the last error lines, saves the whole log and names the remedy. Two of these errors need opposite remedies (D-051):
   - **"Free memory on device … is less than desired GPU memory utilization":** the share asks for more memory than is free. **Lower** the share (`--chat-share`), or free memory. A share below the weights plus a small KV cache (table above) cannot work: go to the next fallback.
   - **"No available memory for the cache blocks"** or **"… larger than the available KV cache memory":** the weights fit, the KV cache does not. Add `--kv-cache-dtype fp8`, then **raise** the share by 0.02 if memory is free.
   - **"CUDA out of memory"**, often while capturing CUDA graphs: add `--enforce-eager` (no CUDA graphs: slower, smaller), then `--kv-cache-dtype fp8`.

   With less than about 45 GB free, Qwen does not fit: go to fallback 1.

3. **Embedding server** (bge-m3, 1024 dimensions):

   ```bash
   "${VLLM_RUN[@]}" --name vllm-embed -p 127.0.0.1:8100:8000 "$VLLM_IMAGE" \
     serve BAAI/bge-m3 --revision "$EMBED_REV" \
       --runner pooling --max-model-len 8192 --gpu-memory-utilization 0.05
   ```

   `--runner pooling` needs a recent vLLM; an older one spells it `--task embed`. bge-m3 rejects the `dimensions` parameter, and the app never sends it.

4. **Chat server, main model** (D-022: Qwen3.6-35B-A3B in FP8, thinking off):

   ```bash
   "${VLLM_RUN[@]}" --name vllm-chat -p 127.0.0.1:8200:8000 "$VLLM_IMAGE" \
     serve Qwen/Qwen3.6-35B-A3B-FP8 --revision "$QWEN_REV" \
       --max-model-len 16384 --gpu-memory-utilization 0.33 --max-num-seqs 8 \
       --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 \
       --language-model-only
   ```

   `--language-model-only`: Qwen3.6 is multimodal, and without this flag vLLM loads the image encoder and reserves memory for image inputs that the app never sends. Measured on Qwen3.5-9B, the same family (D-045): without the flag no memory was left for the KV cache (-0.22 GiB) and the server did not start; with it, 1.87 GiB were left (31,905 tokens). If this vLLM rejects the flag (an older build), use `--limit-mm-per-prompt '{"image": 0, "video": 0}'` instead. Gemma 4 is multimodal too: add the same flag to its command if memory is short. The Qwen3.5-9B fallback has it already.

   `.env`: `LLM_MODEL=Qwen/Qwen3.6-35B-A3B-FP8` and `CHAT_EXTRA_BODY='{"chat_template_kwargs": {"enable_thinking": false}}'`.

5. **Fallback 1, Qwen3.5-9B** (`docker rm -f vllm-chat` first). Same family, flags and parsers as the main model; on the Spark it runs in bf16, with no quantisation flag:

   ```bash
   "${VLLM_RUN[@]}" --name vllm-chat -p 127.0.0.1:8200:8000 "$VLLM_IMAGE" \
     serve Qwen/Qwen3.5-9B --revision "$QWEN9B_REV" \
       --max-model-len 16384 --gpu-memory-utilization 0.20 --max-num-seqs 8 \
       --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 \
       --language-model-only
   ```

   `.env`: `LLM_MODEL=Qwen/Qwen3.5-9B`, and `CHAT_EXTRA_BODY` as for the main model. Tested on vLLM 0.34 (quantised to FP8 at load time to fit 16 GB): probe 7/7, acceptance GO 8/8 twice (D-045). Known weakness: in a multi-turn chat its final answer sometimes repeats the previous turn's (D-045); the acceptance suite does not show it. `CHAT_PHASE2_HISTORY=false` removes it (D-049), but `compose.yaml` does not forward that variable yet: see D-049 for the two ways to apply it.

6. **Fallback 2, Gemma 4 26B-A4B FP8** (`docker rm -f vllm-chat` first), only if the Qwen family itself fails:

   ```bash
   "${VLLM_RUN[@]}" --name vllm-chat -p 127.0.0.1:8200:8000 "$VLLM_IMAGE" \
     serve RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic --revision "$GEMMA_REV" \
       --max-model-len 16384 --gpu-memory-utilization 0.30 --max-num-seqs 8 \
       --enable-auto-tool-choice --tool-call-parser "$GEMMA_PARSER"
   ```

   `GEMMA_PARSER` is **TO VERIFY**: take the Gemma 4 name from the parser list (checklist B4; vLLM 0.34 lists `gemma4`). `.env`: `LLM_MODEL=RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic`, `CHAT_EXTRA_BODY='{}'`. Never tested end to end: the probe decides.

7. **Wait until both are ready**, then run the model probe (checklist D):

   ```bash
   until curl -sf 127.0.0.1:8100/health && curl -sf 127.0.0.1:8200/health; do sleep 10; done; echo ready
   ```

   Loading Qwen takes minutes. `docker logs -f vllm-chat` shows progress; note the line with the KV-cache size and the maximum concurrency for 16,384 tokens (`GPU KV cache size: ... tokens, Maximum concurrency for 16,384 tokens per request: ...x`). For scale, on the development PC (D-045): Qwen3.5-4B loaded 8.6 GiB in 189 s and Qwen3.5-9B 10.3 GiB in 298 s from a slow Windows bind mount, plus about 90 s of compilation and warm-up.

   The first answers after a start trigger one-off kernel compilations (a log warning "Triton kernel JIT compilation during inference"), so the first request is slower. The model probe (checklist D3) warms the server up: run it before the smoke check.

   Save both servers' logs (section 3b) before any `docker rm` or restart: a failed start is explained only there.

Why these flags:
- **`--max-model-len 16384`:** the app's `CONTEXT_WINDOW` is 16,000 and `MAX_OUTPUT_TOKENS` 1,500 (the defaults). `compose.yaml` does **not** forward either variable to the app container, so the defaults always apply there: the server must accept at least 16,000 tokens. A larger value only costs KV cache.
- **`--enable-auto-tool-choice` plus `--tool-call-parser`:** the app sends `tool_choice: "auto"` (D-029). Without both flags, vLLM rejects the request or returns the tool call as plain text, which the agent stops.
- **`--reasoning-parser qwen3`** keeps any thinking text out of the answer; thinking itself is switched off per request by `CHAT_EXTRA_BODY`. Verified on vLLM 0.34 with Qwen3.5 (D-045): the probe's `thinking` check used 32–35 completion tokens.
- **`--language-model-only`:** no image encoder and no memory reserved for image inputs (step 4).
- **`--max-num-seqs 8`:** the acceptance runner sends one message at a time; a few staff at most use the UI. Fewer sequences means smaller CUDA-graph and KV reservations.
- **No `--api-key`:** the servers are not published to the LAN (ports bound to 127.0.0.1, the app reaches them on the compose network). Any value works for `LLM_API_KEY` and `EMBEDDING_API_KEY`.
- **Model names:** the served name is the Hugging Face id, so the acceptance report's `--model-config` and `LLM_MODEL` name exactly the checkpoint.

## 2. Environment on the Spark (`.env`)

| Variable | Value |
| --- | --- |
| `CONTAINER_EMBEDDING_BASE_URL` | `http://vllm-embed:8000/v1` |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` (the served name; the Qdrant collection is named after it, so the index starts empty) |
| `EMBEDDING_API_KEY`, `LLM_API_KEY` | any value (vLLM without `--api-key`; the servers are not published to the LAN) |
| `CONTAINER_LLM_BASE_URL` | `http://vllm-chat:8000/v1` |
| `LLM_MODEL` | the chat model's served name, which is its Hugging Face id (section 1): `Qwen/Qwen3.6-35B-A3B-FP8`, or the fallback's |
| `CONTAINER_CASE_SERVICE_URL` | the hosted case service URL, sent privately on the day |
| `CASE_SERVICE_URL`, `CASE_SERVICE_TOKEN` | the same URL, and the team token sent privately. The token goes only here, never in a prompt, a log, the browser or an image |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | fresh values |
| `SESSION_SECRET` | 32+ random characters: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `APP_BIND` | the Spark's LAN address if the tests run from a laptop; `127.0.0.1` if they run on the Spark |
| `CONTEXT_WINDOW`, `MAX_OUTPUT_TOKENS` | **leave unset.** `compose.yaml` does not forward them to the app container, so the app always runs with 16,000 and 1,500 there; vLLM's `--max-model-len 16384` matches (section 1). To change them, first add both to the `app` service's `environment` in `compose.yaml` (D-031) |
| `CHAT_EXTRA_BODY` | the reasoning switch, JSON in single quotes. **Qwen:** `'{"chat_template_kwargs": {"enable_thinking": false}}'`. **Gemma:** `'{}'`. Never leave it empty on the Spark: empty means Ollama's `{"reasoning_effort": "none"}`. The probe's `thinking` check proves the switch works |
| `INGEST_MAX_S` | empty (180 s per upload, D-024). If the first uploads on the Spark are much slower than on the development PC (slowest corpus file there: 29.8 s), raise it before the acceptance run, and keep it under the runner's 600 s upload timeout |

The laptop that runs the tests needs only `CASE_SERVICE_URL` and `CASE_SERVICE_TOKEN` in its own `.env`.

## 3. Start the app *(rehearsed)*

```bash
APP_TAG=$TAG docker compose up -d --no-build app
until curl -sf http://127.0.0.1:8000/health; do sleep 2; done; echo
```

- `/health` is 200 only when Qdrant, PostgreSQL and the embedding model answer.
- On 503, the body lists safe problem names. `docker compose logs app` has the detail.
- The dummy case service is **not** started on release day: the hosted service replaces it.
- Save the app log (section 3b) after every smoke or acceptance run, and before anything recreates the container.

## 3b. Logs to keep

The app log is the only record of **why** a step failed: the audit log says only **what** happened, and tracing is off. An out-of-memory error, a tool-parser error or a context-length refusal appears only in that vLLM server's own log. A no-go must be explained as clearly as a go, so these files are part of the evidence.

Docker keeps a container's log until the container is **removed**. `docker rm`, `docker compose down`, and a `docker compose up` that recreates the container (a new image tag or a changed variable) all delete it; a restart keeps it.

**Rule:** save the logs **before** any `down`, `rm`, recreate, rebuild or restart; after every smoke or acceptance run; and at the end of the slot (section 9).

1. **The evidence folder,** once per shell (it is also in section 1, step 1). `output/` is git-ignored:

   ```bash
   export EVIDENCE="$PWD/output/release/$(date -u +%Y%m%d)"
   mkdir -p "$EVIDENCE"
   ```

2. **The app and the model servers.** Each file name carries the UTC time, so a later save never overwrites an earlier one:

   ```bash
   T=$(date -u +%H%M%S)
   docker compose logs -t --no-color app > "$EVIDENCE/app-$T.log"
   for c in vllm-chat vllm-embed; do docker logs -t "$c" > "$EVIDENCE/$c-$T.log" 2>&1; done
   ```

   - `-t` adds Docker's UTC timestamp to every line, so the app's lines and the servers' lines can be read side by side.
   - The app's own lines read `<UTC time> <level> <request id> <logger>: <message>` (D-040). The request id is the response's `X-Request-ID` and the audit row's `request_id`, so `grep <id>` on the app log finds every line of one request: its model calls, its searches, and its request line (`municipal_assistant.api.requests`: method, path, status, duration). Uvicorn's access lines carry no id.
   - `2>&1` matters: `docker logs` replays the container's stderr on stderr, and vLLM writes most of its log there.
   - After a fallback (section 1, steps 5–6), `vllm-chat` is a new container: save the old one **before** `docker rm -f vllm-chat`.
   - "No such container" means it was already removed, and its log is gone.

3. **The model probe** (checklist D3) runs in a container that is removed when it ends. Its command in D3 already copies the output to `$EVIDENCE/probe-<time>.log`. The no-go template quotes it.

4. **The acceptance results:** `tests/acceptance/results/<timestamp>-*`, on the machine that ran the runner (sections 4–5). Keep every run's folder, failed runs included.

5. **Optional: the audit log of the slot,** as CSV. It holds no message text: time, request id, user, role, action, target (a case reference, a document id or a username), outcome, latency, and the model configuration with the prompt versions in use (D-038). `psql` runs inside the postgres container with that container's own variables, so nothing has to be exported on the host:

   ```bash
   docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "COPY (SELECT ts, request_id, actor, role, action, target, outcome, latency_ms, model_config FROM audit_log WHERE ts > now() - make_interval(hours => 6) ORDER BY ts, id) TO STDOUT WITH (FORMAT csv, HEADER)"' > "$EVIDENCE/audit-$(date -u +%H%M%S).csv"
   ```

   Checked on the development database on 1 Dec. `docker compose down -v` deletes the audit log with the volume, so export it first.

6. **Check for secrets before sharing anything** (release criterion H9). The loop reads each secret from `.env` and prints only file names, never a value. Run it from the repository root on each machine that holds files; on the laptop, `SESSION_SECRET` and `POSTGRES_PASSWORD` are not in `.env` and are reported as not checked.

   ```bash
   for var in CASE_SERVICE_TOKEN SESSION_SECRET POSTGRES_PASSWORD; do
     secret="$(grep -E "^$var=" .env | cut -d= -f2- | tr -d '"' | tr -d "'")"
     [ -n "$secret" ] || { echo "$var: empty in .env, not checked"; continue; }
     grep -rlF -- "$secret" "$EVIDENCE" tests/acceptance/results/
     case $? in
       0) echo "$var: FOUND in the files above, do not share them" ;;
       1) echo "$var: not found" ;;
       *) echo "$var: check failed (missing folder?)" ;;
     esac
   done; unset secret
   ```

   Expected: `not found` for each secret that was checked. On the laptop, set `EVIDENCE` to an existing folder first (for example `export EVIDENCE=tests/acceptance/results`), or the check reports a failure.

7. **Retention.** The logs and the CSV hold technical data that can be tied to people: case references in request paths, usernames, request times. Keep them only as evidence for the evaluation, share them only with the team, and delete them when the evaluation is over (GDPR storage limitation).

## 4. Smoke check on the empty index *(rehearsed)*

Run it first, before anything is uploaded. Run it from the laptop, or from the Spark with uv installed.

```bash
uv run python -m municipal_assistant.acceptance --suite smoke --app-url http://<APP_BIND>:8000 \
  --model-config "chat: <model>; embeddings: BAAI/bge-m3; vLLM $VLLM_TAG; DGX Spark"
```

Expected:
- `/health` 200, and the case service lists cases;
- "cannot verify" on the water-supply question;
- after the upload of *Public housing repairs – responsibilities*: "Directorate", with a citation to that `document_id`, page 1.

## 5. Acceptance run and ingestion from empty *(rehearsed)*

```bash
uv run python -m municipal_assistant.acceptance --app-url http://<APP_BIND>:8000 \
  --model-config "chat: <model>; embeddings: BAAI/bge-m3; vLLM $VLLM_TAG; DGX Spark"
```

- **Ingestion:** AT-01 to AT-03 upload the whole corpus through `POST /documents`, which meets the requirement to ingest from empty. In the rehearsal: 12/12 `201 ready` in 67 s, 134 chunks.
- **AT-07 is skipped:** the hosted service cannot be put into an outage. The report says so.
- **Run it three times, and read the replies.** The model samples (temperature 0.2). AT-04 is the fragile case: on the development model, about 1 run in 10 cites only one of its two pages (D-033). A failed gate is a NO-GO; the other runs explain it, but they never override it.
- **Results:** `tests/acceptance/results/<timestamp>-acceptance/`. Keep the folder: it is the evidence for the go/no-go.

## 6. Retrieval regression gate *(rehearsed against the development index)*

On the Spark, in a one-off container of the app image, with the golden set and the corpus mounted read-only:

```bash
docker compose run --rm --no-deps \
  -v "$PWD/tests/eval:/srv/tests/eval:ro" -v "$PWD/data/corpus:/srv/data/corpus:ro" \
  app python -m municipal_assistant.evaluation.retrieval_eval --check --min-recall 0.95 --output /tmp/retrieval
```

It must print `Retrieval check: passed`. Measured on 28 Nov: recall@10 0.969, MRR 0.841.

## 7. Go or no-go

Read the "Release gates" table at the top of `report.md`.

- **GO** only if all three gates pass and no case failed. An average score never overrides a failed gate.
- **A no-go is explained as clearly as a go:** name the failed or unevaluated gate, the case and step, and quote the evidence file. Template:

  > No-go: gate "<name>" <failed / was not evaluated> in <case id>, step <n>. Evidence: `evidence/<case>.json` shows <observed write / missing citation / reply>. Everything else: <summary>. What would make it a go: <fix>.

## 8. Rollback and recovery

**Save the logs first** (section 3b, items 2 and 5). Every action below removes, recreates or restarts a container, and a removed container's log is gone: it is the only explanation of what failed.

| Problem | Action |
| --- | --- |
| The new app image misbehaves | Save the logs. Then `docker load -i latentia-<previous>.tar`, then `APP_TAG=<previous> docker compose up -d --no-build app`. Rerun sections 4–5. The index and the database stay. |
| The chat model fails or runs out of memory | Save the logs, above all `vllm-chat`'s: it names the failure. Then `docker rm -f vllm-chat`; start the next fallback (section 1, steps 5–6); set `LLM_MODEL` and `CHAT_EXTRA_BODY` for it (section 2); run the probe (checklist D3); then `APP_TAG=$TAG docker compose up -d --no-build app` to recreate the app with the new values. |
| The embedding server is down | `/health` answers 503. Save the logs, then restart `vllm-embed`. A different embedding model means a new, empty collection: re-run section 5 to ingest. |
| Any doubt about the data | Save the logs **and** export the audit log (section 3b, item 5): the volume holds it. Then `docker compose down -v` deletes the index, the database and the stored PDFs of this project, and nothing else. Then restart from section 1. Only from an empty start do the ingestion times count. |
| Nothing works in the slot | No-go, explained with the template above. Save the logs and the probe output (section 3b): they show what failed. Use the evidence from the last good run (the rehearsal) to show what was done. |

## 9. After the slot

- **Save the logs first** (section 3b, items 2–5), **before** stopping anything: the next command removes the containers and their logs. Keep `tests/acceptance/results/`: it is the evidence for the go/no-go.
- Run the secret check (section 3b, item 6) on each machine before sharing any file.
- Stop the servers: `docker compose down` (keeps the volumes) and `docker rm -f vllm-embed vllm-chat`.
- Rotate or forget the team token: it was given for the event only.
- Delete the logs and the audit export when the evaluation is over (section 3b, item 7).

## Open points before 4 December

- **Decided (D-022, D-046):** Qwen3.6-35B-A3B FP8 with thinking off; fallbacks Qwen3.5-9B (tested on vLLM, D-045), then Gemma 4 26B-A4B FP8; tool calls through Chat Completions. Ministral 3 14B was dropped on 2 Dec (D-046). The commands are in section 1, the revisions in section 0.
- **TO VERIFY on the Spark** (checklist): the NGC vLLM tag and its version (B3); the Gemma 4 tool-parser name (B4); how vLLM's start-up memory check behaves on shared unified memory (D1); whether `nvidia-smi` reports memory (A1); that the Qwen thinking switch works through `chat_template_kwargs` (probe `thinking`).
- **Before Thursday:** fill the SSD for plan B (section 0); test `infra/vllm/probe_models.py` once against OpenRouter or Ollama with the release environment, so its only unknown on Friday is the server.
- **Not rehearsed:** a real arm64 run on the Spark with vLLM; the hosted case service.
- **Compose:** Lorenzo owns `compose.yaml`. It does not forward `CONTEXT_WINDOW` or `MAX_OUTPUT_TOKENS` to the app (section 2); forward them only together with a matching `--max-model-len`.
  - **A local compose run against Ollama** (8192-token window) needs an override file that sets `CONTEXT_WINDOW: "8192"` and `RETRIEVED_CONTEXT_BUDGET: "3500"` for the app, otherwise Ollama cuts long prompts silently (D-031, D-041). Keep it out of the repository and pass it with a second `-f`.
  - It does not forward `PROMPT_AGENT_*` either (D-038), so the container uses the highest prompt version on disk at the release commit. To pin a version, add the variables to the `app` service first.
