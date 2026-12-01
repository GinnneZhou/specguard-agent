#!/usr/bin/env bash
set -euo pipefail
# Linux + NVIDIA GPU; run in a dedicated Python 3.11 virtual environment.
# Optional MODEL_PATH can point to a downloaded, revision-pinned HF snapshot.
exec python -m vllm.entrypoints.openai.api_server \
  --model "${MODEL_PATH:-Qwen/Qwen2.5-Coder-7B-Instruct}" \
  --served-model-name Qwen/Qwen2.5-Coder-7B-Instruct \
  --host 127.0.0.1 --port 8000 \
  --dtype half --max-model-len 8192 --max-num-seqs 1 \
  --gpu-memory-utilization 0.85 --generation-config vllm --seed 42
