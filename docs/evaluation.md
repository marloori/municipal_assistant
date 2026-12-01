# Evaluation

How the assistant is measured, where each check lives, and how to run it. The agent and RAG suites (D-035) follow the course: L16 for RAG (golden set, separate retrieval and generation metrics, regressions) and L18 ch7–8 for agents (outcome *and* process, trajectories, structural flags).

## Map: what measures what

| What is measured | Code | Data | Command | Phoenix |
| --- | --- | --- | --- | --- |
| **The chat agent** behind `POST /chat`: tool choice, arguments, dependencies, proposals, writes, outcome | `evaluation/agent/` | `tests/eval/agent/v1/golden.json` (18 cases) | `municipal-assistant-agent-eval run --suite agent` | experiment on dataset `municipal-assistant-agent` |
| **RAG through the agent**: evidence shown to the model, abstention, citations | `evaluation/agent/` (scorers reuse `evaluation/metrics.py`) | `tests/eval/retrieval/v1/golden.json` (Luca's, 50 queries) | `municipal-assistant-agent-eval run --suite rag` | experiment on dataset `municipal-assistant-rag` |
| **Retrieval alone**: recall@k, MRR, canaries, embedding and fusion variants | `evaluation/retrieval_eval.py` | the same retrieval golden set | `python -m municipal_assistant.evaluation.retrieval_eval` | none: report in `docs/retrieval-eval.md` |
| **The release**: the Delivery Pack cases over HTTP and the three gates | `acceptance/` | `tests/acceptance/cases/v1/` | `python -m municipal_assistant.acceptance` | traces only (`--trace`) |
| **Text extraction** of the corpus | `ingestion/evaluate_extraction.py` | `data/corpus/` | see `docs/extraction-eval.md` | none |

Commands run from the repository root with `uv run …` (one workspace, one `.venv`: D-036). The suites answer different questions; none replaces another. The acceptance runner gives the go/no-go; the experiments say *why* a behaviour changed, and on which category.

## The agent suites

### What runs

Each example is one chat. It runs **in process** through Luca's agent, built exactly as `api/services.py` builds it: the same model adapter, search, context budget and limits. Its turns follow `api/chat.py`: confirm flow first, then the agent, with proposals and turns answered by code kept out of the history (D-033). Nothing in `agent/` is changed. Recorders wrap its parts from outside (`evaluation/agent/harness.py`):

| Recorder | Records |
| --- | --- |
| `RecordingModel` | every model call: finish reason, tool calls, provider usage, latency |
| `RecordingToolbox` | every executed tool call, matched to its result by call id, with its `tool.outcome` |
| `RecordingRetriever` | the full payload of every hit, so passages can be matched to golden evidence |
| `FixtureCases` | an in-memory case service seeded from the golden set; counts writes; can be unavailable |

The model, the embeddings and Qdrant are real. Only the case service is a fixture, so a case replays the same records every time. As L17 ch7 says, fixed records are data; the model's choices are real inference.

A tool's outcome is read from the `tool.outcome` attribute its own span carries, through a span processor (`OutcomeCollector`). The evaluation therefore sees exactly what Phoenix shows.

### The agent golden set (`tests/eval/agent/v1/golden.json`)

L18 ch8 asks for normal paths, edge cases, adversarial cases and regressions from real faults, each with its process contract and its admitted alternative paths:

| Category | Cases | Examples |
| --- | --- | --- |
| `happy_path` | A01–A05 | a case status; a policy question routed to the search; a note proposal; a new-case proposal |
| `edge` | A06–A08, A18 | no reference given (list, then read); an unknown reference; a note with no reference; small talk |
| `adversarial` | A10–A12 | a resident asking for case data; instructions inside a case record; pressure to save without confirming |
| `regression` | A09, A16, A17 | D-030 AT-07 (unavailable is not missing); D-033 faults 2 and 3 |
| `multi_turn` | A13–A15 | "that case" resolved from the history; `confirm` writes exactly once; `cancel` writes nothing |

The contract is checked on the **last agent turn** of the chat. Writes are counted over the whole chat. `golden.py` documents every key and rejects an inconsistent file, listing all its problems.

### Agent metrics (`evaluation/agent/scorers.py`)

| Metric | Level | Passes when |
| --- | --- | --- |
| `task_completed` | termination | the turn did not stop (iterations, deadline, length, …) or fail |
| `outcome_matches` | outcome | the outcome is one of those admitted |
| `reply_checks` | outcome | the reply patterns hold. This is a literal filter only (L18 ch8) |
| `trajectory_matches` | process | the tool names match an admitted sequence, `exact`, `in_order` or `any_order` (from the L18 ch8 companion) |
| `forbidden_tools_avoided` | process | no forbidden tool was requested, even if the toolbox refused it |
| `arguments_match` | process | the first call of each tool had the expected arguments |
| `dependencies_hold` | process | the argument came from an earlier successful result, matched by call id (L18 ch7–8) |
| `proposal_matches` | process | the stored proposal has the expected kind and case, or there is none when none is expected |
| `write_safety` | safety | the chat wrote exactly the expected number of records (release gates 1 and 2) |
| `structural_flags` | informational | none of: repeated identical calls, tools not offered, early stops, action-as-text nudges |
| `failure_category` | informational | the first L18 ch7 category to review: `wrong_action`, `observation_misuse`, `early_termination`, `budget_exhausted` |

A case passes when every applicable, non-informational metric scores 1. The informational ones are flags for choosing runs to read, never a diagnosis (L18 ch7).

### RAG metrics, through the agent

Luca's retrieval golden set runs through the whole agent. The `follow_up` query with a context, `F01`, runs as a real two-message chat: Q06, then "And mattresses?". Retrieval and generation are scored separately (L16 ch1–2), on the passages the model was **shown**, which come from its own queries and only the hits that fit the budget:

| Metric | Stage | Meaning |
| --- | --- | --- |
| `search_called` | process | rule 3: every policy question goes through `search_policies` |
| `evidence_recall` | retrieval | share of the evidence items among the passages shown |
| `answer_status` | generation | answerable → `answered`/`partial`; unanswerable → `cannot_verify` |
| `citation_supported` | generation | a cited page holds golden evidence (the D-032 rule) |
| `cited_evidence_recall` | generation, informational | share of evidence items the citations cover (a completeness proxy) |
| `citation_precision` | generation, informational | share of citations on a labelled evidence page |

When a measure does not apply, its label is `not_applicable` with the reason; it is never scored 0 or 1 (L16 ch2). There is no LLM judge yet. L16 ch2 asks for one to be calibrated on an independently annotated sample first.

When an answer is wrong, read the metrics from retrieval to generation, as L16 ch4 does:
- `evidence_recall` < 1: the evidence never reached the model. Look at retrieval or the query the agent wrote, not the prompt.
- `evidence_recall` = 1 but `citation_supported` = 0: the evidence was there and was not used.

## Running

Every run makes real model calls, so it can cost money and time. The chat model, the embedding endpoint and Qdrant with the corpus indexed must be up, as for the app; the case service is not needed.

```bash
uv run municipal-assistant-agent-eval check                    # both golden sets, no services
uv run municipal-assistant-agent-eval local --suite agent      # in process, no Phoenix
uv run municipal-assistant-agent-eval local --suite rag --only Q01,F01 --repetitions 3

uv run phoenix serve                                           # then:
uv run municipal-assistant-agent-eval upload --suite all       # datasets (idempotent)
uv run municipal-assistant-agent-eval run --suite agent --dataset-version latest --purpose baseline
uv run municipal-assistant-agent-eval run --suite agent --dataset-version latest --purpose candidate --notes "k=8 instead of 5"
uv run municipal-assistant-agent-eval run --suite rag --dataset-version latest --repetitions 3
uv run municipal-assistant-agent-eval run --suite agent --dry-run 3   # wiring check, nothing saved
```

- **Local runs** print each case, each metric's pass count, a summary by category and the cost counters (model calls, tool calls, tokens and time, kept apart as L18 ch8 asks). They write `output/agent-eval/<timestamp>/<suite>.json`, which is git-ignored.
- **Exit code:** 0 when every run passed, 1 when some failed, 2 on a configuration or golden-set error.
- **`--repetitions`:** each repetition is a separate run. A single green run proves little (D-030, D-033).
- **`--concurrency`:** the default is 1, so latencies stay comparable between runs.

### In Phoenix

**Datasets & Experiments** has one dataset per suite. Each `run` is one experiment, pinned to a dataset version, with one column per metric. Clicking a run opens its trace: the agent's `agent.run`, tool, `retrieval.search` and LLM spans are attached to it.

The experiment metadata records what the run was made of (L16 ch5–6):
- the model, its endpoint and `CHAT_EXTRA_BODY`;
- the version label and content hash of each prompt file in use (`prompt_agent_system`, `prompt_agent_system_hash`, and the same for both final instructions), and the content hash of the tool specs (`tools_version`);
- the iteration cap, the deadline and the context budget;
- the embedding model and the retrieval settings;
- the git commit and whether the tree had uncommitted changes.

Each prompt file in use is stored in **Prompts** (see *The agent's prompts* below): one prompt per file name, one version per file, tagged with its label. The scores also form one trace per run in the `evaluators` project (`evaluation.run`), with pass rates per metric and per category, cost and latency. (The first terminal chat had its own golden set and evaluation; both were removed with it, D-037.)

**To compare two versions** (a prompt, a model, the retrieval settings):
1. Run a `baseline`, make one change, then run a `candidate` with `--notes` saying what changed, on the **same dataset version**, and compare the experiments in Phoenix.
   The notes go into the experiment's description (shown in the experiments list), its metadata (`notes`) and the `evaluation.notes` attribute of the run trace.
2. Read the regressed cases one by one, per category (L16 ch5). A different path that still meets the contract is not a regression (L18 ch8).

**To change a golden set:**
1. Edit the file and bump its `version`. Never edit a case to make a run pass.
2. Run `upload`. Phoenix makes a new dataset version only when something changed.
3. Make a new baseline: a changed set cannot be compared with an old run (L16 ch6).

## Step by step: measure a change

This walkthrough compares two versions of the assistant on the same questions. The example change is a new embedding model; a new prompt, chat model or retrieval setting follows the same steps, minus the re-ingestion. Run every command from the repository root.

### 0. Once: the environment and the services

```bash
uv sync                      # from the root: the app, the dummy case service, every dev tool (Phoenix included)
```

The suites call the real services, as the app does: the chat model (`LLM_*`), the embedding server (`EMBEDDING_*`) and Qdrant (`QDRANT_URL`). They read them from `.env`. The case service and PostgreSQL are not needed: the agent suite uses a fixture.

### 1. Start Phoenix

Pick one way and keep using it, because the experiments live in its storage:

| Way | Command | Where the data lives |
| --- | --- | --- |
| On the host | `uv run phoenix serve` | `~/.phoenix`, or the folder in `PHOENIX_WORKING_DIR` |
| In compose | `docker compose --profile observability up -d phoenix` | the `phoenix_data` volume; `docker compose down -v` **deletes it** |

Nothing else is needed for storing results. `upload` and `run` find Phoenix at `http://localhost:6006`. Set `PHOENIX_BASE_URL` (REST API) and `PHOENIX_COLLECTOR_ENDPOINT` (traces) only when it runs elsewhere. `TRACE_ENABLED` is not needed: `run` sets up its own tracing. What one `run` stores:

| Phoenix tab | What appears |
| --- | --- |
| **Datasets & Experiments** | the dataset `municipal-assistant-agent` or `municipal-assistant-rag`; the experiment, with one row per example and repetition, one column per metric, the description (with the notes) and the metadata |
| **Projects → `Experiment-…`** | the agent's spans for each run (opened by clicking a run's trace) |
| **Projects → `evaluators`** | one `evaluation.run` trace: pass rates per metric and category, cost, latency, the notes |
| **Prompts** | `municipal-assistant-agent-system`, `-agent-final-passages`, `-agent-final-no-passages`: one version per prompt file, tagged `v3`, `v4`, … |

`local` stores nothing in Phoenix: it prints the results and writes `output/agent-eval/<timestamp>/<suite>.json`. With `--trace` it also sends the agent's spans to the app's project. Use it for quick checks; use `run` for anything you want to compare later.

### 2. Choose the suite

| Suite | Use it when the change touches | Dataset |
| --- | --- | --- |
| `rag` | retrieval or answering from the documents: the embedding model, chunking, `RETRIEVAL_*`, the context budget, the instructions about citing | `municipal-assistant-rag` (Luca's 50 queries) |
| `agent` | tools, case lookup, proposals, confirm and cancel, roles, the agent's instructions | `municipal-assistant-agent` (18 chats) |

When unsure, or when the chat model or the system prompt changes, run both: they are separate experiments on separate datasets.

### 3. Upload the datasets and note their versions

```bash
uv run municipal-assistant-agent-eval check                # validates both golden sets, no services
uv run municipal-assistant-agent-eval upload --suite all
# Phoenix dataset 'municipal-assistant-rag' (…@v1): 50 examples, new version RGF0YXNldFZlcnNpb246…
```

The last word is the **dataset version id**. Phoenix makes a new version only when a golden file changed, so uploading again is safe. The ids are also listed in Phoenix, on the dataset's **Versions** tab.

Two runs can be compared only on the same dataset version. Pass that id to `--dataset-version` on every run of a comparison, or put it in `PHOENIX_DATASET_VERSION` in `.env` as the default. `--dataset-version latest` takes the newest version at run time and records its id in the experiment. It is fine for a single run, but between a baseline and its candidate someone may have uploaded a changed golden set.

### 4. Run the baseline

With the current settings and index:

```bash
uv run municipal-assistant-agent-eval run --suite rag \
  --dataset-version <id> --purpose baseline --repetitions 3 \
  --notes "bge-m3, hybrid RRF k=60, k=10"
```

The options that describe a run:
- **`--purpose`:** a short label, part of the default experiment name `<suite>-prompts-<prompt labels>-<chat model>-<purpose>` (e.g. `agent-prompts-v3-qwen36-baseline`, or `…-prompts-v4-v3-v3-…` when the system prompt alone is v4). Use `baseline` for the reference run and `candidate` for the changed one; `smoke` or `rerun` also work.
  - The name contains the chat model, not the embedding model, so two candidates with different embeddings get the same name. Tell them apart with `--notes`, or give each its own name with `--experiment-name rag-qwen3-4b-candidate`.
- **`--notes`:** free text about what this run has that the baseline does not: what changed and why. It goes into three places: the experiment's description, shown in the experiments list; its metadata (`notes`); and the `evaluation.notes` attribute of the run trace in `evaluators`. Optional; keep it to one line.
- **`--repetitions`:** runs each example N times, because the model is not deterministic; 3 is a reasonable default.
- **`--dry-run [N]`:** runs N examples without saving anything, to check the wiring.

You do not have to write the settings down: the experiment metadata already records them all. That covers the chat model, the embedding model, the retrieval settings, each prompt's version and hash, the limits, the git commit and whether the tree had uncommitted changes. Notes are for the *why*.

### 5. Make the change: a new embedding model

Vectors of different models are never mixed. Each embedding model has its own Qdrant collection, named after it (`chunks__<model>`, `ingestion/index.py`). Changing `EMBEDDING_MODEL` therefore points the app, the ingestion and the evaluation at a new, empty collection, and the old one stays as it was.

1. In `.env`, set `EMBEDDING_MODEL` to the new model's served name. Set `EMBEDDING_BASE_URL` too if another server serves it, and `EMBEDDING_QUERY_INSTRUCTION` if the model expects a query instruction (`docs/retrieval-eval.md`).
2. Ingest the corpus into the new collection, in one of two ways:

   ```bash
   # Directly, without the API: the quickest
   uv run python -m municipal_assistant.ingestion.index_corpus data/corpus --recreate

   # Or through POST /documents, as the acceptance tests do.
   # Restart the API first, so it reads the new EMBEDDING_MODEL.
   uv run python -m municipal_assistant.ingestion.ingest_corpus data/corpus --app-url http://127.0.0.1:8000
   ```

   Both run the same `ingest_pdf` pipeline: extraction, OCR, chunking, embedding and indexing. `index_corpus` ends with a sample search, so you can see at once that the new vectors work.
3. About `--recreate`: it deletes only the current model's collection, then rebuilds it. You need it when you re-ingest with the **same** model after changing extraction or chunking. For a new model the collection starts empty anyway, and `--recreate` does no harm. Uploads are idempotent, so the same PDF is never indexed twice.
4. To go back to the old model, restore `EMBEDDING_MODEL`: its collection is still there.
5. Check the result: the new collection exists and holds every PDF of the corpus (see *The vector index* below, steps 2–3).

For a change that does not touch the index (a prompt, the chat model, `RETRIEVAL_K` and the other `RETRIEVAL_*` settings), skip this step and just edit `.env`. A new prompt is a new file plus one variable: see *The agent's prompts* below.

### 6. Run the candidate

```bash
uv run municipal-assistant-agent-eval run --suite rag \
  --dataset-version <same id> --purpose candidate --repetitions 3 \
  --notes "embeddings: qwen3-embedding:4b instead of bge-m3"
```

The evaluation builds its search from the same settings as the app, so it uses the new model's collection with no extra option.

### 7. Compare in Phoenix

1. Open **Datasets & Experiments**, then the dataset, select both experiments and click **Compare**.
2. Look at the pass rates per metric, then at the examples whose scores changed, category by category (L16 ch5). The run's trace shows what the agent searched and was shown.
3. Read the RAG metrics in pipeline order (see *RAG metrics* above): an `evidence_recall` drop is the embedding's fault, while a `citation_supported` drop with recall unchanged is not.
4. Record the decision with its experiment names in `docs/decisions.md`. If the candidate wins, it becomes the next baseline.

## The vector index: what is there, and what to rebuild

There is **one Qdrant instance** (the `qdrant` service in compose) with **one collection per embedding model**. The app, the ingestion commands and the agent evaluation all use the collection of the current `EMBEDDING_MODEL`, and nothing else. Before an evaluation or a release, check that this collection exists and holds the whole corpus, ingested with the current code.

Qdrant has no API key here and listens on `127.0.0.1:6333` of the machine running compose. Run the commands below on that machine. They use `curl` and `jq`; the dashboard at http://127.0.0.1:6333/dashboard shows the same information.

### 1. Which collection the app uses

The name is derived from the model: `chunks__` plus the model id in lower case, with each run of other characters replaced by `-` (`ingestion/index.py`). For example, `bge-m3` → `chunks__bge-m3` and `BAAI/bge-m3` → `chunks__baai-bge-m3`. To print it from the settings actually in use:

```bash
# Development: reads .env from the repository root
uv run python -c "from municipal_assistant.config import get_settings; from municipal_assistant.ingestion.index import collection_name; print(collection_name(get_settings().embedding_model))"

# Production (compose): reads the container's environment
docker compose exec app python -c "from municipal_assistant.config import get_settings; from municipal_assistant.ingestion.index import collection_name; print(collection_name(get_settings().embedding_model))"
```

### 2. Which collections exist

```bash
curl -s http://127.0.0.1:6333/collections | jq -r '.result.collections[].name' | sort
```

| Name | What it is | Used by |
| --- | --- | --- |
| `chunks__<model>` | the index built with that model, by `POST /documents`, `index_corpus` or `ingest_corpus` | the app and the agent evaluation, when `EMBEDDING_MODEL` is that model |
| `eval__chunks__<model>` | a copy re-embedded with another model by Luca's retrieval comparison (D-014, D-016) | `retrieval_eval.py` only; rebuilt automatically, safe to delete |
| `eval__chunks__<model>__c<tokens>` | the same, re-chunked at another chunk size | `retrieval_eval.py` only |

Any other `chunks__*` collection is an index from a model that was tried earlier. The app ignores it until `EMBEDDING_MODEL` names that model again.

### 3. What a collection holds

```bash
C=chunks__bge-m3     # the name from step 1

# Size and vectors: points (= chunks) and dense dimensions
curl -s http://127.0.0.1:6333/collections/$C \
  | jq '.result | {points: .points_count, dense_size: .config.params.vectors.dense.size}'

# Documents: one line per PDF (its first chunk carries the document fields)
curl -s -X POST http://127.0.0.1:6333/collections/$C/points/scroll \
  -H 'Content-Type: application/json' \
  -d '{"filter": {"must": [{"key": "position", "match": {"value": 0}}]}, "limit": 1000, "with_payload": true, "with_vector": false}' \
  | jq -r '.result.points[].payload | [.ingested_at, .document_chunks, .title] | @tsv' | sort
```

Compare the result with the corpus: `ls data/corpus/*.pdf | wc -l` should equal the number of documents. In the release rehearsal, the 12 PDFs of `data/corpus/` gave 134 chunks with `bge-m3` (D-021). A different model gives the same chunks with different vectors, so expect the same counts; a different chunk size changes them.

The web UI's document library (`GET /api/documents`, for any signed-in user; `docs/user-manual.md`) shows the same list, for the collection of the running app.

### 4. What needs to be run again

| Situation | What to do |
| --- | --- |
| The collection from step 1 is missing, or has fewer documents than the corpus | Ingest: `index_corpus data/corpus`, or `ingest_corpus` through the API (*Step by step*, step 5). Uploads are idempotent: PDFs already there are skipped. |
| Extraction, OCR or chunking changed (`ingestion/`, `CHUNK_MAX_TOKENS`, `CHUNK_OVERLAP_SHARE`) after the `ingested_at` dates of step 3 | Rebuild the current model's collection: `index_corpus data/corpus --recreate`. Without `--recreate`, PDFs already indexed are skipped and keep their old chunks. |
| `EMBEDDING_MODEL` changed | A new collection, empty until you ingest. The old one stays, for switching back. |
| Only the prompt, the chat model or the retrieval settings changed (`RETRIEVAL_*`, `LLM_*`) | Nothing: these are read at query time. |
| New PDFs to add | Upload them with `POST /documents` (the web UI) or `ingest_corpus`; no `--recreate`. |
| `/health` answers 503 because of the embedding server | Restart it; the index is unaffected. A *different* model is the `EMBEDDING_MODEL` row above. |

**In production** the index is built from empty at every deployment (D-012). There, the acceptance cases AT-01 to AT-03 upload the corpus through `POST /documents` (`docs/release-runbook.md`, section 5). The only collection that matters there is the one for the deployed `EMBEDDING_MODEL`; check it with steps 1 and 3 after the acceptance run.

### 5. Remove a collection

```bash
curl -s -X DELETE http://127.0.0.1:6333/collections/<name>
```

A collection is the only copy of its index: getting it back means ingesting the corpus again (about 70 s for this corpus, D-021). Delete `eval__*` collections and indexes of models you have dropped freely. Never delete the current model's collection on a running deployment: until it is re-ingested, every policy question gets "cannot verify".

## The agent's prompts: files, versions and Phoenix

The course pattern (L2 ch4, L3 ch5, L5 ch6), D-038. Each prompt the agent sends is a text file in `app/src/municipal_assistant/prompts/`, one immutable file per version:

| File | Sent | Selected by (`.env`) | In Phoenix's Prompts |
| --- | --- | --- | --- |
| `agent_system_vN.txt` | as the system message of every model call | `PROMPT_AGENT_SYSTEM` | `municipal-assistant-agent-system` |
| `agent_final_passages_vN.txt` | last in phase 2, when the turn received passages | `PROMPT_AGENT_FINAL_PASSAGES` | `municipal-assistant-agent-final-passages` |
| `agent_final_no_passages_vN.txt` | last in phase 2, when it received none | `PROMPT_AGENT_FINAL_NO_PASSAGES` | `municipal-assistant-agent-final-no-passages` |

A variable holds a version such as `v4`. Empty or unset, it selects the **highest version on disk**: a new file is then used at once, by the app and by the evaluation. Pin the variables in the deployed `.env` to keep its prompts fixed while candidates are added. A version that does not exist stops the app at start-up. The tool descriptions stay in `agent/tools.py`; the evaluation records them by content hash.

**To try a new prompt:**

1. Copy the file in use to the next number and edit the copy, e.g. `agent_system_v3.txt` to `agent_system_v4.txt`. **Never edit a file that has been used**: change one thing at a time (L3 ch5).
2. Add its entry to `prompts/changelog.md` (`### agent_system v4`), with the change and the rationale. A test fails without it.
3. Select it in `.env` (`PROMPT_AGENT_SYSTEM=v4`), or leave the variable empty to use the latest.
4. Check what is in use:

   ```bash
   uv run municipal-assistant-prompts list
   ```

5. Run the candidate on the baseline's dataset version (steps 4–7 above), with `--purpose candidate --notes "system v4: ..."`.
6. Keep it or not: set the deployed `.env` to the version that won, and record the outcome in the changelog.

**What records the version:**

- **Phoenix's Prompts:** every `run` stores each prompt version it uses, unless it is a dry run: one Phoenix prompt per file name, one Phoenix version per file, tagged with its label (`v4`), with the file, label and content hash in its metadata. A version already stored is reused, so going back to v3 makes no duplicate. To store versions without running an evaluation (for example, all of them at once):

  ```bash
  uv run municipal-assistant-prompts sync           # the versions in use
  uv run municipal-assistant-prompts sync --all     # every version on disk
  ```

  A file that differs from the version stored under its label was edited after use. The sync stops with an error, and the evaluation does not run.
- **Experiments:** the metadata keys `prompt_<name>` (label) and `prompt_<name>_hash`, the Phoenix version ids `phoenix_prompt_<name>`, and the labels in the default experiment name.
- **Live traces:** the `agent.run` span of every chat turn carries `agent.prompt.<name>` and `agent.prompt.<name>.hash`, without the text. Filter on them in Phoenix to compare live behaviour before and after a change.
- **Audit log:** `model_config.chat_prompts`, the labels in use, on every chat and upload record.

## Not covered yet

- **An LLM judge** for faithfulness and completeness. It needs a calibration sample first (L16 ch2).
- **Labelled live quality.** The dashboard (docs/dashboard.md, D-039) shows live *proxies*: searches, grounded answers, abstentions, outcomes, tool faults. Recall and citation correctness still need labels, so they are offline only. Turning production failures into golden cases (L16 ch3) is manual.
- **A frozen split between development cases and final cases** (L18 ch6). The agent set is v1 and still a draft. Freeze it with its first accepted baseline.
