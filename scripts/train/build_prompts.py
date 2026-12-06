"""The exact prompts the app sends the builder's model, for a list of requests -- the
inputs of the training examples (Ali, 2026-11-06: "train the model").

    python scripts/train/build_prompts.py <requests.json> <prompts.jsonl>

requests.json: [{"id", "request"}], each a request as typed in the chat ("قالب استمارة
...", "write an article about ..."). Each goes through the builder's own path -- a
template designed, or a document drafted -- with a model that only records what it is
asked; a request the builder answers without the model (a library template) is left
out, as is one filled from facts (a CV for someone). The prompt recorded is the one the
app sends, word for word: the skill, the request, the language line.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any


class _Asked(Exception):
    """Raised once the prompt is recorded: nothing more is needed of the call."""


class _Recorder:
    """A LanguageModel that records the one prompt it is sent, and stops the call."""

    name = "recorder"

    def __init__(self) -> None:
        self.prompt = ""
        self.schema: dict[str, Any] | None = None

    def chat(self, messages: Any, **kwargs: Any) -> str:
        schema = kwargs.get("json_schema") or {}
        if "template" in schema.get("properties", {}):
            # "Which library template is it?" -- none: the template is designed, and that
            # call is the one recorded.
            return '{"template": "none"}'
        self.prompt = messages[-1]["content"]
        self.schema = kwargs.get("json_schema")
        raise _Asked


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    import logging

    logging.disable(logging.CRITICAL)
    from offline_analyzer.builder import library
    from offline_analyzer.builder.model import DRAFT_SCHEMA, TEMPLATE_SCHEMA
    from offline_analyzer.builder.service import FILLED_KINDS, DocumentBuilder

    requests = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = Path(sys.argv[2])
    folder = Path(tempfile.mkdtemp())
    kept, skipped = 0, []
    with out.open("w", encoding="utf-8") as handle:
        for item in requests:
            recorder = _Recorder()
            builder = DocumentBuilder(recorder)  # type: ignore[arg-type]
            request = item["request"]
            template = DocumentBuilder.wants_template(request)
            if not template and library.pick(request) in FILLED_KINDS:
                skipped.append((item["id"], "filled from facts"))
                continue
            try:
                if template:
                    builder.create_template(request, folder)
                else:
                    builder.make_document(request, folder)
            except _Asked:
                pass
            except Exception as exc:
                skipped.append((item["id"], f"{type(exc).__name__}: {exc}"))
                continue
            if not recorder.prompt:
                skipped.append((item["id"], "answered without the model"))
                continue
            task = "design" if recorder.schema == TEMPLATE_SCHEMA else "draft"
            if recorder.schema not in (TEMPLATE_SCHEMA, DRAFT_SCHEMA):
                skipped.append((item["id"], "another kind of call"))
                continue
            record = {"id": item["id"], "task": task, "request": request, "prompt": recorder.prompt}
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            kept += 1
    print(f"{kept} prompts written to {out}")
    for item_id, why in skipped:
        print(f"  left out {item_id}: {why}")


if __name__ == "__main__":
    main()
