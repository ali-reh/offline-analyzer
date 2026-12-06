"""Real Arabic documents vs what the app makes from a simple prompt for the same idea.

    python scripts/eval_arabic_real.py <lab folder> [ids] [--out ours] [--model qwen3-docs:ft1]   # e.g. ../doc-lab/arabic-real

The lab folder holds cases.json (id, kind, prompt, and the reference under refs/<id>/:
its text in text.txt or source.txt). Each prompt goes through the chat's own path -- the
assistant reads it (rules), the delivery makes it (the builder, the real model) -- and
lands in ours/<id>/: the file, its text, page pictures, and metrics.json:

- route: what the assistant read the prompt as (a document, a template, or "ask": the
  chat would have answered in words, not made a file)
- seconds, pages, words, sections
- arabic_share: Arabic letters / (Arabic + Latin), placeholders and brackets aside
- foreign: letters of other scripts (Chinese, Hebrew ...) -- should be 0
- rtl: drawn right to left
- gaps: [brackets] / {{fields}} left to fill
- coverage: share of the reference's 30 most telling words found in ours
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")
_FOREIGN = re.compile(r"[\u0370-\u03ff\u0400-\u052f\u0530-\u05ff\u0900-\u0dff\u0e00-\u0e7f\u10a0-\u10ff\u1200-\u137f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_GAP = re.compile(r"\{\{[^}]+\}\}|\[[^\]\n]{1,60}\]")
_STOP = set(
    "في من على إلى الى عن مع هذا هذه ذلك التي الذي التى أن ان أو او ثم كما كان كانت يكون تكون "
    "لا ما هو هي هم قد بين حيث عند كل بعض غير أي اي لم لن إن وفي ومن وعلى والتي الذي ويتم "
    "يتم خلال بها له لها به منها فيها عليها إلا الا أكثر اكثر عام تم وقد ولا".split()
)


def plain(text: str) -> str:
    text = re.sub(r"[ً-ْـ]", "", text)
    text = re.sub(r"[أإآ]", "ا", text)
    return text.replace("ى", "ي").replace("ة", "ه")


def words(text: str) -> list[str]:
    letters = re.sub(r"[،؛؟٪٫٬]", " ", plain(text))  # Arabic punctuation is not part of a word
    found = [re.sub(r"^(?:وال|بال|فال|كال|لل|ال|و)(?=\w{3})", "", w) for w in re.findall(r"[؀-ۿ]{3,}", letters)]
    return [w for w in found if w not in _STOP and len(w) >= 3]


def coverage(reference: str, ours: str, top: int = 30) -> tuple[float, list[str]]:
    counts = Counter(words(reference))
    telling = [w for w, _ in counts.most_common(top)]
    have = set(words(ours))
    missing = [w for w in telling if w not in have]
    return (1 - len(missing) / len(telling)) if telling else 0.0, missing


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    args = sys.argv[1:]
    out_name = "ours"
    model_name = None
    ollama_url = None
    if "--ollama-url" in args:  # another server speaking Ollama's API (a trained model)
        at = args.index("--ollama-url")
        ollama_url = args[at + 1]
        del args[at : at + 2]
    if "--model" in args:  # another Ollama model than the app's (a trained one)
        at = args.index("--model")
        model_name = args[at + 1]
        del args[at : at + 2]
    if "--out" in args:
        at = args.index("--out")
        out_name = args[at + 1]
        del args[at : at + 2]
    lab = Path(args[0]).resolve()
    only = set(args[1].split(",")) if len(args) > 1 else None
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from offline_analyzer.authoring.render import page_images
    from offline_analyzer.bootstrap import _with_model
    from offline_analyzer.builder import render
    from offline_analyzer.builder.measure import LibreOfficePages
    from offline_analyzer.builder.service import DocumentBuilder
    from offline_analyzer.config.settings import get_settings
    from offline_analyzer.llm.factory import build_language_model
    from offline_analyzer.services.assistant import Assistant, Intent
    from offline_analyzer.services.file_delivery import FileDelivery
    from offline_analyzer.templates.pdf_converter import LibreOfficeConverter

    settings = get_settings()
    chosen = _with_model(settings, model_name or settings.templates.model)
    if ollama_url:
        chosen = chosen.model_copy(
            update={"llm": chosen.llm.model_copy(update={"ollama_url": ollama_url})}
        )
    model = build_language_model(chosen)
    converter = LibreOfficeConverter()
    builder = DocumentBuilder(model, counter=LibreOfficePages(), converter=converter)
    delivery = FileDelivery(None, None, converter, builder=builder)  # type: ignore[arg-type]
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    makes = {Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT, Intent.DESIGN_TEMPLATE, Intent.EXTRACT_TEMPLATE}

    cases = json.loads((lab / "cases.json").read_text(encoding="utf-8"))
    for case in cases:
        if only and case["id"] not in only:
            continue
        ref_id = case.get("ref", case["id"])
        ref_folder = lab / "refs" / ref_id
        ref_text = next(
            (f.read_text(encoding="utf-8") for f in (ref_folder / "text.txt", ref_folder / "source.txt") if f.is_file()),
            "",
        )
        out = lab / out_name / case["id"]
        if out.exists():
            import shutil

            shutil.rmtree(out)
        out.mkdir(parents=True)
        plan = assistant.plan(case["prompt"])
        route = plan.intent.value
        started = time.monotonic()
        try:
            # As the chat does: a document or template asked for is made from the words as typed.
            made = delivery.make(case["prompt"], out, "docx", None, "plain")
            error = ""
        except Exception as exc:  # noqa: BLE001 -- a failure is a result
            made, error = None, f"{type(exc).__name__}: {exc}"
        seconds = round(time.monotonic() - started, 1)
        metrics: dict[str, object] = {"id": case["id"], "kind": case["kind"], "prompt": case["prompt"], "route": route,
                                      "made_in_chat": plan.intent in makes, "seconds": seconds, "error": error}
        if made is not None:
            state = builder.state(made.path)
            text = render.plain_text(render.drawn(state))
            (out / "ours.txt").write_text(text, encoding="utf-8")
            bare = _GAP.sub("", text)
            arabic, latin = len(_ARABIC.findall(bare)), len(_LATIN.findall(bare))
            share, missing = coverage(ref_text, text)
            pdf = out / "ours.pdf"
            render.write(state, pdf, converter=converter)
            pictures = page_images(pdf, out / "pages", dpi=60)
            metrics.update(
                file=made.path.name,
                role=state.role,
                language=state.language,
                rtl=state.rtl,
                pages=len(pictures),
                words=len(text.split()),
                ref_words=len(ref_text.split()),
                sections=len(state.sections),
                arabic_share=round(arabic / max(1, arabic + latin), 3),
                foreign=len(_FOREIGN.findall(text)),
                gaps=len(_GAP.findall(text)),
                coverage=round(share, 3),
                missing_ideas=missing[:12],
                reply=made.summary[:300],
            )
        (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: metrics.get(k) for k in ("id", "route", "seconds", "pages", "words", "sections", "arabic_share", "foreign", "rtl", "gaps", "coverage", "error")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
