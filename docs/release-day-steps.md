# Release day: the steps, in order (Friday 4 December 2026)

The order of work for whoever runs the release on the DGX Spark. Every command comes from [release-runbook.md](release-runbook.md), which holds the full procedure, the manual commands behind each installer step, and every fallback. Placeholders: `<TAG>` is the release tag, `<VLLM_TAG>` is the NGC vLLM tag, `<HF_HOME>` is the folder that holds the weights.

**Official sequence:** a 5-minute presentation (2 slides), then the deploy, then the tests against the hosted services. Ask the organisers whether phases 1–3 may start before the slot.

## 0. Thursday: before leaving

- [ ] **Merge into `develop`**, in this order: `feat/quarantine-review`, `feat/explain-letter`, `feat/guardrail` (Lorenzo reviews; PR texts are in `output/pr/`).
- [ ] **Decide `CHAT_PHASE2_HISTORY`** before tagging (D-049; `false` recommended). Compose does not forward it, so either flip the default in `config.py` or add the line to `compose.yaml`. `GUARDRAIL_ENABLED` stays off (D-050).
- [ ] **First release into `main`:** a PR `develop` → `main`, reviewed by the other owner (nobody pushes to `main` directly). From here on, the tag, the images and the Spark all use **the commit on `main` after this merge**: with a merge commit or a squash its hash differs from `develop`'s.
- [ ] **All tests pass on `main`** at that commit: `uv run pytest`, `uv run ruff check .`, `uv run ty check`, `node --test frontend/tests/`.
- [ ] **Tag that commit and push the tag** (`v1.0.0` works too: use the same name for the git tag and the images):

  ```bash
  git switch main && git pull
  TAG=rc-20261203-$(git rev-parse --short HEAD)
  git tag -a "$TAG" -m "Release candidate for 4 December" && git push origin "$TAG"
  ```

- [ ] **Build the arm64 images from the same checkout and save them** (on the development PC: the Avast workaround of D-041):

  ```bash
  docker buildx build --platform linux/arm64 -f app/Dockerfile -t latentia-app:$TAG --load .
  docker buildx build --platform linux/arm64 -f dummy_cases/Dockerfile -t latentia-dummy-cases:$TAG --load .
  docker save latentia-app:$TAG latentia-dummy-cases:$TAG -o latentia-$TAG.tar
  ```

  Bring the tar to the Spark (USB stick or laptop). The rollback is the previous good tag's tar: the first release has none, so a broken image means fixing and rebuilding, or a no-go.
- [ ] **Ask the organisers:**
  - the folder that holds the weights (`<HF_HOME>`), and whether they are the pinned revisions (runbook section 0);
  - the NGC vLLM tag, and whether `docker login nvcr.io` is needed;
  - whether a laptop may reach the Spark over the LAN;
  - how the case-service URL and token will be sent.
- [ ] **UI accounts for a live demo:** the installer creates none. Decide whether the demo needs them.

## 1. Code and images on the Spark (10 min)

```bash
git clone https://github.com/marloori/municipal_assistant.git && cd municipal_assistant
git checkout <TAG> && git describe --tags --exact-match        # prints <TAG>
docker load -i latentia-<TAG>.tar
docker image inspect --format '{{.Architecture}}' latentia-app:<TAG>   # arm64
```

No tar? Build on the Spark (native arm64, needs network): `APP_TAG=<TAG> docker compose build app`.

## 2. The env file: do not copy ours

The installer writes `.env` itself, with fresh secrets (step 2 below). It fills only empty values, so a copied development `.env` would keep `LLM_MODEL=change-me` and the dummy's URL and token, and the app would start without a chat model and point at a service that does not exist. **The only things to type are the case-service URL and the token**, when the installer asks for them; the token is not echoed.

## 3. Spark settings: only what is needed

Change only what the installer's check (step 1) reports, or what the organisers ask for:
- Docker with Compose v2, and the GPU visible in containers;
- free memory: at least 50 GB for the main model; with 30–50 GB the installer picks fallback 1 (Qwen3.5-9B); with less, tell the organisers;
- ports 8000, 8100, 8200, 5432, 6333 and 6334 free;
- `docker login nvcr.io` if the vLLM image needs it;
- **only if a laptop must open the UI:** `APP_BIND` must be the Spark's LAN address (the installer writes `127.0.0.1`). Run menu 1 and 2 first, set `APP_BIND` in `.env`, then choose `a`: it keeps the values already set.

## 4. The installer (about 45 minutes)

Once, to store the settings (no secrets; they are remembered):

```bash
python3 scripts/release.py --vllm-image nvcr.io/nvidia/vllm:<VLLM_TAG> --app-tag <TAG> \
  --hf-home <HF_HOME> --runs 3
```

Then `python3 scripts/release.py` and choose **`a`**: it runs every step without pausing and stops at the first failure.

| Step | What it does | What you do |
| --- | --- | --- |
| 1 Check | aarch64, GPU, Docker, vLLM ≥ 0.17, parsers, weights at the pinned revisions, ports | fix what it reports |
| 2 Configure | writes `.env` with fresh secrets | type the case-service URL and the token |
| 3 Models | starts `vllm-embed` and `vllm-chat` (main model, or fallback 1 from the free memory), then the probe | wait for `All model checks passed.` |
| 4 App | starts the app; `/health` must answer 200 | — |
| 5 Smoke | on the **empty** index: "cannot verify", then the upload, then "Directorate" with page 1 | — |
| 6 Acceptance ×3 | AT-01..03 ingest the corpus from empty; AT-07 is skipped (the hosted service cannot be put into an outage) | — |
| 7 Logs | saves the logs, exports the audit log, runs the secret check | — |

Every run writes a transcript in `output/release/<date>/` with secrets masked. The results are in `tests/acceptance/results/`.

## 5. Go or no-go

Open each `report.md` and read its "Release gates" table (runbook section 7).
- **GO** only if all three gates pass and no case failed, in every run.
- One failed gate is a **no-go**; the other runs explain it, but they never override it. Explain it with the template in runbook section 7.
- AT-04 is the fragile case: about 1 run in 10 cites only one of its two pages (D-033, D-049).

## 6. If something fails

**Always save the logs first** (menu 7): a removed container takes its log with it.

| Problem | What to do |
| --- | --- |
| Probe or smoke check fails on the main model | `python3 scripts/release.py --chat fallback1 models`, then `app`, `smoke`, `accept`. The choice is remembered: `--chat auto` restores the default |
| vLLM stops at start-up with a memory error | the installer prints the error and the remedy (runbook section 1, step 2). "less than desired": a **smaller** `--chat-share`. "cache blocks" or "KV cache memory": `--chat-extra "--kv-cache-dtype fp8"`, then a **larger** `--chat-share`. "CUDA out of memory": `--chat-extra "--enforce-eager"` |
| The smoke check must run again after an upload | it needs an empty index: after the logs **and** the audit export, `docker compose down -v` deletes this project's index, database and stored PDFs; then restart from step 3 |
| The new app image misbehaves | `docker load -i latentia-<previous>.tar`, then `python3 scripts/release.py --app-tag <previous> app` |
| Nothing works | no-go, explained with the template; keep the logs and the probe output |

## 7. After the slot

Menu 7 (logs), then menu 9 (stop: it saves the logs first and keeps the volumes). Keep `tests/acceptance/results/`. Forget the team token: it was given for the event only.

## Never

- Copy the development `.env`, or run `scripts/dev-up.sh` on the Spark (it starts Ollama and the dummy, for development only).
- Run `docker compose config` without a filter on a shared screen: it prints the secrets.
- Paste the token anywhere except the installer's prompt: not a chat, a prompt, a file or a log.
- Run `docker compose down -v` before the logs and the audit export are saved.
