# Release runbook — Friday 4 December 2026

How to deploy the Latentia assistant on the shared DGX Spark, check it and decide go or no-go. Written for whoever runs the release (Lorenzo, the frontend and databases owner, or a Claude session helping them).

- **Sequence:** 5-minute presentation, then deploy, then rerun the tests against the hosted services.
- **Markers:** **TO DECIDE** marks a choice still open; **TO VERIFY** marks a fact to check on the day, because it changes between releases.
- **Rehearsed on 28 Nov:** the steps marked *(rehearsed)*, in compose on the development PC (amd64) with Ollama in place of vLLM. The images themselves are built and checked for arm64.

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
- [ ] **On the Spark:** the repository is cloned at the release commit. The tar is copied over (scp or USB) and loaded with `docker load -i latentia-$TAG.tar`.
  - Building on the Spark instead also works when it has network: `docker compose build`, native arm64.
- [ ] **vLLM container:** pull the newest `nvcr.io/nvidia/vllm` tag from the [NGC catalog](https://catalog.ngc.nvidia.com/orgs/nvidia/containers/vllm) and write it down here: `VLLM_TAG=__________` (**TO VERIFY**). NVIDIA's [Spark playbook](https://build.nvidia.com/spark/vllm/instructions) uses this container, and some containers need NGC credentials.
- [ ] **Model weights in the Hugging Face cache on the Spark**, so nothing downloads during the slot:
  - the embedding model `BAAI/bge-m3`;
  - the chat model: **TO DECIDE** in Step 6. Proposal D-022: `Qwen/Qwen3.6-35B-A3B` (FP8 variant if it holds quality), with the flags from its official vLLM recipe (vLLM ≥ 0.17). Pin the revision.
- [ ] **A `.env` written on the Spark** (section 2), with fresh random secrets. It is never copied into an image or a chat.
- [ ] **Free memory:** the Spark is shared. Check with `nvidia-smi` and `free -g` how much of the 128 GB unified memory is free, and size `--gpu-memory-utilization` below.

## 1. Start the model servers (vLLM)

Run them on the compose network, so the app reaches them by name.

1. Create the network: start the databases first.

   ```bash
   export COMPOSE_PROJECT_NAME=latentia   # unique on a shared machine; volumes are named after it
   docker compose up -d qdrant postgres
   ```

2. Start the embedding server. bge-m3 is small, about 1.1 GB in fp16; vLLM's default would take 90 % of the memory.

   ```bash
   docker run -d --name vllm-embed --network ${COMPOSE_PROJECT_NAME}_default \
     --gpus all --ipc=host -p 127.0.0.1:8100:8000 \
     -v $HOME/.cache/huggingface:/root/.cache/huggingface \
     nvcr.io/nvidia/vllm:$VLLM_TAG \
     vllm serve BAAI/bge-m3 --gpu-memory-utilization 0.08
   ```

3. Start the chat server. Use the model and flags decided in Step 6 (**TO DECIDE**, **TO VERIFY**).

   ```bash
   docker run -d --name vllm-chat --network ${COMPOSE_PROJECT_NAME}_default \
     --gpus all --ipc=host -p 127.0.0.1:8200:8000 \
     -v $HOME/.cache/huggingface:/root/.cache/huggingface \
     nvcr.io/nvidia/vllm:$VLLM_TAG \
     vllm serve <CHAT_MODEL> --revision <REV> --gpu-memory-utilization 0.55 \
       --enable-auto-tool-choice --tool-call-parser <PARSER>
   # proposal D-022: <CHAT_MODEL>=Qwen/Qwen3.6-35B-A3B(-FP8), <PARSER>=qwen3_coder, plus --reasoning-parser qwen3 (TO VERIFY)
   ```

4. Check that both servers answer:
   - `curl -s 127.0.0.1:8100/v1/models` lists `BAAI/bge-m3`;
   - `curl -s 127.0.0.1:8200/v1/models` lists the chat model.

   Then embed one word:

   ```bash
   curl -s 127.0.0.1:8100/v1/embeddings -H 'Content-Type: application/json' \
     -d '{"model":"BAAI/bge-m3","input":["health check"]}' | head -c 200
   ```

Notes:
- **Runner:** vLLM picks the embedding runner for bge-m3 by itself; `--runner pooling` is optional ([vLLM pooling models](https://docs.vllm.ai/en/stable/models/pooling_models/embed/)).
- **No `dimensions` parameter:** bge-m3 rejects it, and the app never sends it.
- **Why not `127.0.0.1` alone:** on Linux, a server bound only to `127.0.0.1` is not reachable from containers through `host.docker.internal`. That is why vLLM joins the compose network. The loopback ports are only for the checks above.

## 2. Environment on the Spark (`.env`)

| Variable | Value |
| --- | --- |
| `CONTAINER_EMBEDDING_BASE_URL` | `http://vllm-embed:8000/v1` |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` (the served name; the Qdrant collection is named after it, so the index starts empty) |
| `EMBEDDING_API_KEY`, `LLM_API_KEY` | any value (vLLM without `--api-key`; the servers are not published to the LAN) |
| `CONTAINER_LLM_BASE_URL` | `http://vllm-chat:8000/v1` |
| `LLM_MODEL` | the chat model's served name |
| `CONTAINER_CASE_SERVICE_URL` | the hosted case service URL, sent privately on the day |
| `CASE_SERVICE_URL`, `CASE_SERVICE_TOKEN` | the same URL, and the team token sent privately. The token goes only here, never in a prompt, a log, the browser or an image |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | fresh values |
| `SESSION_SECRET` | 32+ random characters: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `APP_BIND` | the Spark's LAN address if the tests run from a laptop; `127.0.0.1` if they run on the Spark |
| `CONTEXT_WINDOW` | the chat model's real window: the same number as vLLM's `--max-model-len` for it, or smaller (D-031). With 16000 or more the defaults fit; with less, lower `RETRIEVED_CONTEXT_BUDGET` too, or the app refuses to start |
| `CHAT_EXTRA_BODY` | the switch that turns reasoning off on vLLM, as JSON in single quotes, e.g. `'{"chat_template_kwargs": {"enable_thinking": false}}'` for Qwen (to verify on the Spark; Lorenzo's `vllm serve` notes). Empty means Ollama's `{"reasoning_effort": "none"}` |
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

| Problem | Action |
| --- | --- |
| The new app image misbehaves | `docker load -i latentia-<previous>.tar`, then `APP_TAG=<previous> docker compose up -d --no-build app`. Rerun sections 4–5. The index and the database stay. |
| The chat model fails or runs out of memory | `docker rm -f vllm-chat`, start it again with a smaller model or less memory, set `LLM_MODEL`, then `docker compose up -d --no-build app` to recreate the app with the new value. |
| The embedding server is down | `/health` answers 503. Restart `vllm-embed`. A different embedding model means a new, empty collection: re-run section 5 to ingest. |
| Any doubt about the data | `docker compose down -v` deletes the index, the database and the stored PDFs of this project, and nothing else. Then restart from section 1. Only from an empty start do the ingestion times count. |
| Nothing works in the slot | No-go, explained with the template above. Use the evidence from the last good run (the rehearsal) to show what was done. |

## 9. After the slot

- Save `tests/acceptance/results/` and `docker compose logs app > app.log`. Check the log for tokens before sharing it.
- Stop the servers: `docker compose down` (keeps the volumes) and `docker rm -f vllm-embed vllm-chat`.
- Rotate or forget the team token: it was given for the event only.

## Open points before 4 December

- **TO DECIDE:** the chat model and its tool-call parser (Step 6), and its memory share next to bge-m3 on a shared Spark.
- **TO VERIFY:** the NGC vLLM tag; whether the chosen vLLM serves the API the chat client uses (Chat Completions or Responses) with tool calls.
- **Not rehearsed yet:** a real arm64 run on the Spark with vLLM; the chat path (not built); the hosted case service.
- **Compose:** Lorenzo owns `compose.yaml`; this runbook follows the version on the `step-9-docker` branch.
