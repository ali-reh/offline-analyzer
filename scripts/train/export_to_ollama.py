"""A trained adapter as an Ollama model: merged into the base (CPU, bf16), converted to
GGUF (llama.cpp's convert_hf_to_gguf.py), created in Ollama with qwen3's own chat
template and settings, written q8_0 (8.7 GB, on a 12 GB card whole). Ollama 0.40 refuses
LoRA adapters ("LoRA adapters are no longer supported"), hence the merge.

    train\\.venv\\Scripts\\python scripts/train/export_to_ollama.py \\
        --adapter train/runs/ft1/adapter --base train/base/Qwen3-8B-from-ollama \\
        --name qwen3-docs:ft1 --work train/runs/ft1 [--keep]

The merged model (16 GB) and the GGUF are removed once Ollama has its copy,
unless --keep.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--like", default="qwen3:8b", help="whose chat template and settings")
    parser.add_argument("--llama-cpp", type=Path, default=Path("train/llama.cpp"))
    # Ollama 0.40 quantizes only safetensors imports (and those need MLX, which Windows
    # has not): the GGUF is written already quantized, q8_0 -- 8.7 GB, on the card whole.
    parser.add_argument("--outtype", default="q8_0")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    merged = args.work / "merged"
    gguf = (args.work / f"model-{args.outtype}.gguf").resolve()

    if not (merged / "model.safetensors").is_file():
        import torch
        from peft import PeftModel
        from safetensors.torch import save_file
        from transformers import AutoModelForCausalLM

        print("merging the adapter into the base (CPU, bf16) ...", flush=True)
        try:
            base = AutoModelForCausalLM.from_pretrained(
                args.base, dtype=torch.bfloat16, device_map={"": "cpu"}, low_cpu_mem_usage=True
            )
        except TypeError:
            base = AutoModelForCausalLM.from_pretrained(
                args.base, torch_dtype=torch.bfloat16, device_map={"": "cpu"},
                low_cpu_mem_usage=True,
            )  # fmt: skip
        model = PeftModel.from_pretrained(base, args.adapter).merge_and_unload()
        merged.mkdir(parents=True, exist_ok=True)
        state = {
            k: v.detach().to(torch.bfloat16).contiguous() for k, v in model.state_dict().items()
        }
        save_file(state, str(merged / "model.safetensors"), metadata={"format": "pt"})
        del state, model, base
        for item in args.base.iterdir():  # the config, tokenizer and chat template
            if item.suffix != ".safetensors" and item.is_file():
                shutil.copyfile(item, merged / item.name)
        config = json.loads((merged / "config.json").read_text(encoding="utf-8"))
        config["architectures"] = ["Qwen3ForCausalLM"]
        (merged / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    if not gguf.is_file():
        print(f"converting to GGUF ({args.outtype}) ...", flush=True)
        subprocess.run(
            [sys.executable, str(args.llama_cpp / "convert_hf_to_gguf.py"), str(merged),
             "--outfile", str(gguf), "--outtype", args.outtype],
            check=True,
        )  # fmt: skip

    like = subprocess.run(
        ["ollama", "show", args.like, "--modelfile"], capture_output=True, text=True,
        encoding="utf-8", check=True,
    ).stdout  # fmt: skip
    kept = [line for line in like.split("\n") if not line.startswith(("FROM ", "#"))]
    modelfile = args.work / "Modelfile"
    modelfile.write_text("\n".join([f"FROM {gguf}", *kept]), encoding="utf-8")
    print(f"creating {args.name} in Ollama ({args.outtype}) ...", flush=True)
    subprocess.run(["ollama", "create", args.name, "-f", str(modelfile)], check=True)
    if not args.keep:
        shutil.rmtree(merged, ignore_errors=True)
        gguf.unlink(missing_ok=True)
    print(f"done: {args.name}", flush=True)


if __name__ == "__main__":
    main()
