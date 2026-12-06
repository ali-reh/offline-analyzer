"""Training examples from the checked replies: chat pairs, the reply in the order the
app's schema asks for (it holds the model to that order when it answers).

    python scripts/train/make_dataset.py <data folder>

Reads prompts.jsonl and replies/<id>.json; keeps only replies check_example.py passes;
writes train.jsonl and val.jsonl (about one in ten, both languages and both tasks in
each) with {"id", "task", "messages": [{"role": "user"}, {"role": "assistant"}]}.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any


def ordered(value: Any, schema: dict[str, Any]) -> Any:
    """`value` with its keys in the schema's order -- the order the model must write."""
    if isinstance(value, dict) and schema.get("type") == "object":
        known = schema.get("properties", {})
        extra = schema.get("additionalProperties")
        out = {k: ordered(value[k], known[k]) for k in known if k in value}
        for key, item in value.items():
            if key not in known:
                out[key] = ordered(item, extra) if isinstance(extra, dict) else item
        return out
    if isinstance(value, list) and schema.get("type") == "array":
        return [ordered(item, schema.get("items", {})) for item in value]
    return value


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    data = Path(sys.argv[1])
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import logging

    logging.disable(logging.CRITICAL)
    from check_example import check

    from offline_analyzer.builder.model import DRAFT_SCHEMA, TEMPLATE_SCHEMA

    examples = [json.loads(line) for line in (data / "prompts.jsonl").open(encoding="utf-8")]
    kept: list[dict[str, Any]] = []
    left = []
    for example in examples:
        path = data / "replies" / f"{example['id']}.json"
        if not path.is_file():
            left.append((example["id"], "no reply"))
            continue
        reply = json.loads(path.read_text(encoding="utf-8"))
        problems = check(example, reply)
        if problems:
            left.append((example["id"], problems[0]))
            continue
        schema = TEMPLATE_SCHEMA if example["task"] == "design" else DRAFT_SCHEMA
        answer = json.dumps(ordered(reply, schema), ensure_ascii=False)
        kept.append(
            {
                "id": example["id"],
                "task": example["task"],
                "messages": [
                    {"role": "user", "content": example["prompt"]},
                    {"role": "assistant", "content": answer},
                ],
            }
        )
    random.Random(7).shuffle(kept)
    # One in ten for checking the loss, from each kind (language x task).
    val: list[dict[str, Any]] = []
    for kind in {(e["id"][:2], e["task"]) for e in kept}:
        group = [e for e in kept if (e["id"][:2], e["task"]) == kind]
        val += group[: max(1, len(group) // 10)] if len(group) >= 5 else []
    train = [e for e in kept if e not in val]
    for name, rows in (("train.jsonl", train), ("val.jsonl", val)):
        with (data / name).open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(train)} training and {len(val)} checking examples; {len(left)} left out")
    for example_id, why in left[:20]:
        print(f"  left out {example_id}: {why}")


if __name__ == "__main__":
    main()
