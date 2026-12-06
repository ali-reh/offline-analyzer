"""The training base from the model Ollama already has: its GGUF read by transformers,
saved as a model the trainer loads -- no 6-16 GB download (Hugging Face's CDN gives this
network 15 KB/s). The adapter is then trained on the very weights it runs on in Ollama.

    train\\.venv\\Scripts\\python scripts/train/gguf_base.py --ollama qwen3:8b \\
        --out train/base/Qwen3-8B-from-ollama [--tokenizer train/base/Qwen3-8B-bnb-4bit]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def main() -> None:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    parser = argparse.ArgumentParser()
    parser.add_argument("--ollama", default="qwen3:8b")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, default=None)
    args = parser.parse_args()
    modelfile = subprocess.run(
        ["ollama", "show", args.ollama, "--modelfile"], capture_output=True, text=True,
        encoding="utf-8", check=True,
    ).stdout  # fmt: skip
    blob = Path(
        next(line[5:].strip() for line in modelfile.splitlines() if line.startswith("FROM "))
    )
    print(f"reading {blob} ({blob.stat().st_size / 2**30:.1f} GB) ...", flush=True)
    try:
        model = AutoModelForCausalLM.from_pretrained(
            str(blob.parent), gguf_file=blob.name, dtype=torch.bfloat16, low_cpu_mem_usage=True
        )
    except TypeError:
        model = AutoModelForCausalLM.from_pretrained(
            str(blob.parent), gguf_file=blob.name, torch_dtype=torch.bfloat16,
            low_cpu_mem_usage=True,
        )  # fmt: skip
    args.out.mkdir(parents=True, exist_ok=True)
    # The weights are read out of the GGUF into bf16 already; transformers will not
    # save_pretrained a model it marked "GGUF-quantized", so they are written as they are.
    from safetensors.torch import save_file

    state = {
        name: tensor.detach().to(torch.bfloat16).contiguous()
        for name, tensor in model.state_dict().items()
    }  # noqa: E501
    save_file(state, str(args.out / "model.safetensors"), metadata={"format": "pt"})
    config = model.config
    if hasattr(config, "quantization_config"):
        delattr(config, "quantization_config")
    config.architectures = ["Qwen3ForCausalLM"]  # the converters read the kind from it
    config.save_pretrained(args.out)
    print(f"model saved ({len(state)} tensors)", flush=True)
    del state, model
    if args.tokenizer and (args.tokenizer / "tokenizer.json").is_file():
        for name in ("tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt",
                     "special_tokens_map.json", "added_tokens.json", "chat_template.jinja",
                     "generation_config.json"):  # fmt: skip
            if (args.tokenizer / name).is_file():
                shutil.copyfile(args.tokenizer / name, args.out / name)
    else:
        AutoTokenizer.from_pretrained(str(blob.parent), gguf_file=blob.name).save_pretrained(
            args.out
        )
    print(f"done: {args.out}", flush=True)


if __name__ == "__main__":
    main()
