"""Start the pinned 4-bit Qwen checkpoint with the same settings used by the client."""
import argparse
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlparse

from .cli import read_config


def check_snapshot(root):
    """Check the actual quantization and all shards named by this checkpoint's index."""
    root = Path(root)
    quant = json.loads((root / "config.json").read_text()).get("quantization_config", {})
    if quant.get("quant_method") != "awq" or quant.get("bits") != 4:
        raise ValueError(f"{root} is not a 4-bit AWQ checkpoint")
    index = json.loads((root / "model.safetensors.index.json").read_text())
    shards = set(index["weight_map"].values())
    if not shards or any(Path(name).name != name or not name.endswith(".safetensors") for name in shards):
        raise ValueError("Invalid checkpoint index")
    for name in sorted(shards | {"tokenizer_config.json", "tokenizer.json", "generation_config.json",
                                 "vocab.json", "merges.txt"}):
        if not (root / name).is_file() or not (root / name).stat().st_size:
            raise FileNotFoundError(f"Missing checkpoint file: {name}")
    if sum((root / name).stat().st_size for name in shards) < index["metadata"]["total_size"]:
        raise ValueError("Truncated AWQ checkpoint")
    return root


def snapshot(cfg):
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    options = dict(repo_id=cfg["model"], revision=cfg["model_revision"],
                   allow_patterns=["*.safetensors", "*.json", "merges.txt"])
    try:
        return check_snapshot(snapshot_download(**options, local_files_only=True))
    except (LocalEntryNotFoundError, FileNotFoundError):
        print(f"Downloading {cfg['model']} (about 5.6 GB)...", flush=True)
        return check_snapshot(snapshot_download(**options, max_workers=3))


def server_command(cfg, root, port):
    args = [sys.executable, "-m", "vllm.entrypoints.openai.api_server",
            "--model", str(root), "--served-model-name", cfg["model"],
            "--host", "127.0.0.1", "--port", str(port),
            "--generation-config", "vllm", "--seed", str(cfg["seed"])]
    settings = cfg["vllm"]
    for name in ("quantization", "dtype", "max_model_len", "max_num_seqs", "gpu_memory_utilization"):
        args.extend(["--" + name.replace("_", "-"), str(settings[name])])
    if settings["enforce_eager"]:
        args.append("--enforce-eager")
    if settings.get("enable_chunked_prefill"):
        args.extend(["--enable-chunked-prefill", "--max-num-batched-tokens",
                     str(settings["max_num_batched_tokens"])])
    return args


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config")
    parser.add_argument("--download-only", action="store_true")
    args = parser.parse_args()
    cfg = read_config(args.config)
    port = int(os.environ.get("SPECGUARD_PORT") or urlparse(cfg["base_url"]).port)
    model_path = os.environ.get("MODEL_PATH")
    root = check_snapshot(model_path) if model_path else snapshot(cfg)
    print("AWQ 4-bit checkpoint ready:", root, flush=True)
    if args.download_only:
        return
    command = server_command(cfg, root, port)
    if cfg["vllm"].get("engine") == "V0":
        os.environ["VLLM_USE_V1"] = "0"
    print("vLLM:", " ".join(command[3:]), flush=True)
    os.execv(sys.executable, command)


if __name__ == "__main__":
    main()
