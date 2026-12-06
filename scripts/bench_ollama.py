"""Benchmark an Ollama model at several context sizes on this machine's GPU.

Usage (from the project folder, with Ollama running):
    python scripts/bench_ollama.py qwen3:8b
    python scripts/bench_ollama.py gemma3:12b --ctx 4096 8192 16384 32768

For each num_ctx it loads the model, warms it up, then reports:
  - prompt speed  (tokens/s reading the prompt; matters for RAG, which sends long prompts)
  - answer speed  (tokens/s writing the answer; what the user feels while streaming)
  - GPU share     (from /api/ps: 100% means everything fits in VRAM)
Pick the largest num_ctx that still shows 100% GPU and an answer speed you are happy with.
"""

from __future__ import annotations

import argparse
import json
from urllib.request import Request, urlopen

URL = "http://127.0.0.1:11434"

# A long-ish prompt, roughly like a RAG request with several passages.
PASSAGE = (
    "The lease is between Karim Haddad and Nour Saleh for an apartment in Hamra, Beirut. "
    "Rent is 1,200 USD per month for two years starting 1 March 2026, with a 2,400 USD deposit. "
)
PROMPT = (
    PASSAGE * 60
    + "\n\nQuestion: What is the monthly rent and the deposit? Answer in two sentences."
)


def post(path: str, payload: dict) -> dict:
    request = Request(
        f"{URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=900) as response:
        return json.loads(response.read())


def get(path: str) -> dict:
    with urlopen(f"{URL}{path}", timeout=30) as response:
        return json.loads(response.read())


_RUN = 0


def run(model: str, num_ctx: int, num_gpu: int | None) -> dict:
    global _RUN
    _RUN += 1
    options: dict[str, int] = {"num_ctx": num_ctx, "num_predict": 200, "temperature": 0}
    if num_gpu is not None:
        options["num_gpu"] = num_gpu
    # A different first line every run: Ollama caches a prompt it has already read, and
    # an identical prompt would be "read" in no time, inflating prompt tok/s.
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": f"Run {_RUN}.\n{PROMPT}"}],
        "stream": False,
        "options": options,
    }
    if model.startswith("qwen3"):
        payload["think"] = False  # thinking would distort the answer-speed numbers
    return post("/api/chat", payload)


def gpu_share(model: str) -> str:
    for loaded in get("/api/ps").get("models", []):
        if loaded.get("name") == model or loaded.get("model") == model:
            total, vram = loaded.get("size", 0), loaded.get("size_vram", 0)
            gb = total / 1024**3
            return f"{100 * vram / total:.0f}% GPU ({gb:.1f} GB)" if total else "?"
    return "not loaded"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("--ctx", type=int, nargs="+", default=[4096, 8192, 16384, 32768])
    parser.add_argument(
        "--num-gpu", type=int, default=None, help="force GPU layers (omit = Ollama decides)"
    )
    args = parser.parse_args()

    print(
        f"{'num_ctx':>8} | {'load s':>6} | {'prompt tok/s':>12} | {'answer tok/s':>12} | GPU share"
    )
    print("-" * 70)
    for num_ctx in args.ctx:
        try:
            first = run(args.model, num_ctx, args.num_gpu)  # loads the model at this size
            result = run(args.model, num_ctx, args.num_gpu)  # warm run: the one we measure
        except Exception as exc:  # out of memory, model missing, ...
            print(f"{num_ctx:>8} | failed: {exc}")
            continue
        load = first.get("load_duration", 0) / 1e9
        p_tok, p_ns = result.get("prompt_eval_count", 0), result.get("prompt_eval_duration", 1)
        e_tok, e_ns = result.get("eval_count", 0), result.get("eval_duration", 1)
        print(
            f"{num_ctx:>8} | {load:>6.1f} | {p_tok / (p_ns / 1e9):>12.0f} | "
            f"{e_tok / (e_ns / 1e9):>12.1f} | {gpu_share(args.model)}"
        )


if __name__ == "__main__":
    main()
