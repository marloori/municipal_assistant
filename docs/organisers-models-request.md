# Model weights and container for the Latentia team on the DGX Spark

Request to the FusionLab organisers, updated on 2 December 2026 (it replaces the list of 1 December). The release slot is on Friday 4 December. The servers run offline (`HF_HUB_OFFLINE=1`): the weights must be on the Spark before the slot, at the exact revisions below.

## Model weights (Hugging Face, all public, no token needed)

Download them in this order: if time or disk runs short, the first two are the ones we need.

| # | Repository | Revision | Size | Use |
| --- | --- | --- | --- | --- |
| 1 | `BAAI/bge-m3` | `5617a9f61b028005a4858fdac845db406aefb181` | 4.6 GB | embeddings |
| 2 | `Qwen/Qwen3.6-35B-A3B-FP8` | `c653bba46dfa06e9658dcc0b0dc87fe4685f14a2` | 37.5 GB | chat, main model |
| 3 | `Qwen/Qwen3.5-9B` | `c202236235762e1c871ad0ccb60c8ee5ba337b9a` | 19.3 GB | chat, fallback 1 |
| 4 | `RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic` | `24225d6fc3613bb4367d1b48953d2c35722c9135` | 28.7 GB | chat, fallback 2 |

About 90 GB in total. **Changes since 1 December:**
- `Qwen/Qwen3.5-9B` replaces `mistralai/Ministral-3-14B-Instruct-2512`, which is no longer needed.
- Gemma's revision is now `24225d6`: the repository was updated on 2 December, with the same weights.

Into the Hugging Face cache we will mount (`$HF_HOME`, by default `~/.cache/huggingface`):

```bash
for spec in "BAAI/bge-m3 5617a9f61b028005a4858fdac845db406aefb181" \
            "Qwen/Qwen3.6-35B-A3B-FP8 c653bba46dfa06e9658dcc0b0dc87fe4685f14a2" \
            "Qwen/Qwen3.5-9B c202236235762e1c871ad0ccb60c8ee5ba337b9a" \
            "RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic 24225d6fc3613bb4367d1b48953d2c35722c9135"; do
  set -- $spec; hf download "$1" --revision "$2"
done
```

(`hf` is the Hugging Face CLI: `pip install -U huggingface_hub`, or `uvx --from huggingface_hub hf download ...`.)

## Container

- **The newest `nvcr.io/nvidia/vllm` tag from NGC,** at least vLLM 0.17. Ideally it is close to vLLM 0.34, the version we tested on 2 December. Please tell us which tag it is.
- **If possible, also `vllm/vllm-openai:v0.34.0`** from Docker Hub (published for arm64), as a backup in case the NGC image misses a flag we use.

## Check

On the Spark, this prints `ok` for every model at the right revision:

```bash
for spec in "BAAI/bge-m3 5617a9f61b028005a4858fdac845db406aefb181" \
            "Qwen/Qwen3.6-35B-A3B-FP8 c653bba46dfa06e9658dcc0b0dc87fe4685f14a2" \
            "Qwen/Qwen3.5-9B c202236235762e1c871ad0ccb60c8ee5ba337b9a" \
            "RedHatAI/gemma-4-26B-A4B-it-FP8-dynamic 24225d6fc3613bb4367d1b48953d2c35722c9135"; do
  set -- $spec; d="${HF_HOME:-$HOME/.cache/huggingface}/hub/models--${1//\//--}/snapshots/$2"
  [ -d "$d" ] && echo "ok       $1" || echo "MISSING  $1"
done
```

## Memory

We expect about 50–60 GB of the 128 GB of unified memory to be free for us during the slot. Main model and embeddings together take about 48 GB. The fallbacks run only instead of the main model, never next to it.
