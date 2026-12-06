"""Label the prompts with a bigger local model (the teacher), offline through Ollama.

    python scripts/train/extract/label_with_teacher.py <data folder> [--model qwen3:14b] [--limit N]

For every prompt without a reply, asks the teacher (temperature 0, thinking off, JSON held
to the reply's schema by Ollama's `format`), checks the reply with common.check_reply, and
retries once with the problems listed. A passing reply is written to replies/<id>.json; a
failing one to rejected/<id>.json with its reasons -- never trained on.

Resumable: stop it any time and run it again; finished ids are skipped. Unload other
models first if the GPU is shared (`ollama stop <model>`).
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ANSWER_SCHEMA, FULL_SCHEMA, QGEN_SCHEMA, check_reply

SCHEMAS = {"full": FULL_SCHEMA, "qgen": QGEN_SCHEMA, "ask": ANSWER_SCHEMA, "absent": ANSWER_SCHEMA}


def ask(url: str, model: str, prompt: str, schema: dict, timeout: int = 600) -> str:
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "format": schema,
        "messages": [{"role": "user", "content": prompt}],
        "options": {"temperature": 0, "num_ctx": 6144, "num_predict": 1200},
    }
    req = urllib.request.Request(
        f"{url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))["message"]["content"]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("data", type=Path)
    ap.add_argument("--model", default="qwen3:14b")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument(
        "--limit", type=int, default=0, help="stop after this many new labels (0 = all)"
    )
    args = ap.parse_args()
    docs = {d["id"]: d for d in map(json.loads, (args.data / "docs.jsonl").open(encoding="utf-8"))}
    prompts = [json.loads(line) for line in (args.data / "prompts.jsonl").open(encoding="utf-8")]
    (args.data / "replies").mkdir(exist_ok=True)
    (args.data / "rejected").mkdir(exist_ok=True)
    todo = [
        p
        for p in prompts
        if not (args.data / "replies" / f"{p['id']}.json").exists()
        and not (args.data / "rejected" / f"{p['id']}.json").exists()
    ]
    print(f"{len(prompts)} prompts, {len(todo)} to label with {args.model}")
    done = kept = 0
    t0 = time.time()
    for p in todo:
        if args.limit and done >= args.limit:
            break
        doc = docs[p["doc_id"]]
        prompt, problems, reply = p["prompt"], ["no reply"], None
        for _attempt in range(2):
            try:
                raw = ask(args.url, args.model, prompt, SCHEMAS[p["kind"]])
                reply = json.loads(raw)
                problems = check_reply(p["kind"], reply, doc, p.get("question"))
            except (urllib.error.URLError, TimeoutError) as exc:
                sys.exit(
                    f"Ollama not reachable at {args.url} ({exc}). Start Ollama and run again; finished labels are kept."
                )
            except json.JSONDecodeError as exc:
                problems = [f"not JSON: {exc}"]
            if not problems:
                break
            prompt = (
                p["prompt"]
                + "\n\nرد\u0651ك السابق ر\u064fفض للأسباب التالية، فصح\u0651حه: "
                + "؛ ".join(problems[:5])
                + "\nتذك\u0651ر: الأدلة ت\u064fنسخ حرفي\u064bا من المستند، ولا ت\u064fذكر معلومة غير موجودة فيه."
            )
        done += 1
        if problems:
            (args.data / "rejected" / f"{p['id']}.json").write_text(
                json.dumps({"problems": problems, "reply": reply}, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        else:
            kept += 1
            (args.data / "replies" / f"{p['id']}.json").write_text(
                json.dumps(reply, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        if done % 10 == 0:
            rate = done / (time.time() - t0)
            left = (min(len(todo), args.limit or len(todo)) - done) / max(rate, 1e-6)
            print(
                f"{done} labelled, {kept} passed ({kept / done:.0%}) · {rate * 60:.1f}/min · ~{left / 60:.0f} min left",
                flush=True,
            )
    print(f"done: {done} labelled this run, {kept} passed the checks")


if __name__ == "__main__":
    main()
