"""A training example's reply, checked before it is trained on.

    python scripts/train/check_example.py <data folder> <id> [<id> ...]
    python scripts/train/check_example.py <data folder> --all

The reply (replies/<id>.json, the JSON object only) must be what the app wants of its
model, and better than what the model gives today:

- it fits the schema the app holds the model to (keys, list lengths, string lengths),
  and the app reads it (DocState) -- what the model is trained on is what it can say;
- in Arabic, Arabic throughout (placeholders and [brackets] aside), no other script;
- a document: 5+ sections, real length (an article 750+ words, no [brackets], an
  introduction and a conclusion); a proposal, letter, report ... invents no numbers
  (a number not in the request is a [bracket]);
- a template: 6+ sections, 10+ placeholders, names short snake_case, every repeating
  section with its one pattern, Arabic labels for an Arabic request.

Prints PASS or FAIL with every reason, per id; exits 1 when one fails.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")
_FOREIGN = re.compile(
    r"[Ͱ-ϿЀ-ԯ԰-׿ऀ-෿฀-๿぀-ヿ"
    r"㐀-䶿一-鿿가-힯]"
)
_PLACEHOLDER = re.compile(r"\{\{\s*([^}]+?)\s*\}\}")
_BRACKET = re.compile(r"\[[^\]\n]{1,80}\]")
_NAME = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)?$")
_ARTICLE = re.compile(r"\barticles?\b|\bessays?\b|(?<!\w)(?:ال)?مقال[اةه]?(?!\w)", re.I)


def _schema_problems(value: Any, schema: dict[str, Any], where: str) -> list[str]:
    """Where `value` does not fit `schema` (the app's, with its bounds)."""
    problems: list[str] = []
    kind = schema.get("type")
    if kind == "object" and isinstance(value, dict):
        known = schema.get("properties", {})
        extra = schema.get("additionalProperties")
        for key, item in value.items():
            if key in known:
                problems += _schema_problems(item, known[key], f"{where}.{key}")
            elif isinstance(extra, dict):
                problems += _schema_problems(item, extra, f"{where}.{key}")
            elif known:
                problems.append(f"{where}: key {key!r} is not in the schema")
        for key in schema.get("required", []):
            if key not in value:
                problems.append(f"{where}: {key!r} is missing")
    elif kind == "array":
        if not isinstance(value, list):
            return [f"{where}: not a list"]
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            problems.append(f"{where}: {len(value)} items, at most {schema['maxItems']}")
        for n, item in enumerate(value):
            problems += _schema_problems(item, schema.get("items", {}), f"{where}[{n}]")
    elif kind == "string":
        if not isinstance(value, str):
            return [f"{where}: not text"]
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            problems.append(f"{where}: {len(value)} characters, at most {schema['maxLength']}")
        if "enum" in schema and value not in schema["enum"]:
            problems.append(f"{where}: {value!r} is not one of {schema['enum']}")
    elif kind == "integer" and not isinstance(value, int):
        problems.append(f"{where}: not a whole number")
    elif kind == "boolean" and not isinstance(value, bool):
        problems.append(f"{where}: not true/false")
    return problems


def _texts(reply: dict[str, Any]) -> list[str]:
    header = reply.get("header") or {}
    found = [reply.get("name", ""), header.get("title", ""), header.get("subtitle", "")]
    found += header.get("details") or []
    for section in reply.get("sections") or []:
        found.append(section.get("title", ""))
        found += section.get("paragraphs") or []
        found += section.get("items") or []
        found += section.get("signers") or []
        for pair in section.get("pairs") or []:
            found += [pair.get("label", ""), pair.get("value", "")]
        table = section.get("table") or {}
        found += table.get("columns") or []
        for row in table.get("rows") or []:
            found += row
        for entry in section.get("entries") or []:
            found += [str(v) for v in entry.values() if isinstance(v, str)]
            found += entry.get("bullets") or []
    return [t for t in found if isinstance(t, str)]


def _arabic_share(texts: list[str]) -> float:
    bare = _BRACKET.sub("", _PLACEHOLDER.sub("", " ".join(texts)))
    arabic, latin = len(_ARABIC.findall(bare)), len(_LATIN.findall(bare))
    return arabic / max(1, arabic + latin)


def check(example: dict[str, Any], reply: Any) -> list[str]:
    """Every reason `reply` is not good enough to train on; [] when it is."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from offline_analyzer.builder.model import DRAFT_SCHEMA, TEMPLATE_SCHEMA, trimmed
    from offline_analyzer.builder.state import DocState

    if not isinstance(reply, dict):
        return ["the reply is not one JSON object"]
    task, request = example["task"], example["request"]
    arabic = bool(_ARABIC.search(request)) or "arabic" in request.casefold()
    schema = TEMPLATE_SCHEMA if task == "design" else DRAFT_SCHEMA
    problems = _schema_problems(reply, schema, "reply")
    role = "template" if task == "design" else "document"
    try:
        state = trimmed(DocState.model_validate({**reply, "role": role}), drafted=task == "draft")
    except ValueError as exc:
        return [*problems, f"the app cannot read it: {str(exc)[:300]}"]
    texts = _texts(reply)
    if _FOREIGN.search(" ".join(texts)):
        problems.append("letters of another script (Chinese, Cyrillic ...)")
    if arabic and _arabic_share(texts) < 0.95:
        problems.append(f"not Arabic enough: {_arabic_share(texts):.2f} of the letters (0.95+)")
    sections = reply.get("sections") or []
    if task == "draft":
        words = sum(len(t.split()) for t in texts)
        article = _ARTICLE.search(request) is not None
        if len(sections) < 5:
            problems.append(f"{len(sections)} sections: 5 or more")
        # A letter, a memo, a speech is short by nature: no padding to a length.
        short = re.search(
            r"\b(?:letter|memo|speech|press release)\b|(?<!\w)(?:خطاب|رسال[ةه]|مذكر[ةه]|كلم[ةه]|بيان)",
            request,
            re.IGNORECASE,
        )
        least = 750 if article else 150 if short else 350
        if words < least:
            problems.append(f"{words} words: {least} or more")
        if article and _BRACKET.search(" ".join(texts)):
            problems.append("an article has no [brackets] to fill")
        if not article:
            given = set(re.findall(r"\d+", request))
            invented = {
                n
                for t in texts
                for n in re.findall(r"\d+", _BRACKET.sub("", t))
                if len(n) > 1 and n not in given
            }
            if invented:
                problems.append(
                    f"numbers not in the request: {sorted(invented)[:6]} -- use [brackets]"
                )
        for section in sections:
            if section.get("kind") == "text" and not section.get("paragraphs"):
                problems.append(
                    f"section {section.get('title')!r}: a text section with no paragraphs"
                )
    else:
        names = state.placeholders()
        if len(sections) < 6:
            problems.append(f"{len(sections)} sections: 6 or more")
        if len(names) < 10:
            problems.append(f"{len(names)} placeholders: 10 or more")
        for name in names:
            if not _NAME.match(name) or len(name) > 40:
                problems.append(f"placeholder {name!r}: short English snake_case (≤40)")
        for section in sections:
            kind, title = section.get("kind"), section.get("title")
            if section.get("repeat") and (
                len(section["repeat"]) > 40 or not _NAME.match(section["repeat"])
            ):
                problems.append(
                    f"section {title!r}: repeat name {section['repeat']!r} too long or not snake_case"
                )
            if kind == "text" and not section.get("paragraphs"):
                problems.append(f"section {title!r}: a text section with no paragraphs")
            if kind == "list" and not section.get("items"):
                problems.append(f"section {title!r}: a list with no items")
            if kind == "table" and not (section.get("table") or {}).get("columns"):
                problems.append(f"section {title!r}: a table with no columns")
            if kind == "pairs" and not section.get("pairs"):
                problems.append(f"section {title!r}: pairs with none")
            if kind == "signature" and not section.get("signers"):
                problems.append(f"section {title!r}: a signature with no signers")
    return problems


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    data = Path(sys.argv[1])
    examples = {
        e["id"]: e
        for e in (json.loads(line) for line in (data / "prompts.jsonl").open(encoding="utf-8"))
    }
    wanted = list(examples) if sys.argv[2:] == ["--all"] else sys.argv[2:]
    failed = 0
    for example_id in wanted:
        path = data / "replies" / f"{example_id}.json"
        if not path.is_file():
            if sys.argv[2:] != ["--all"]:
                print(f"FAIL {example_id}: no reply file {path}")
                failed += 1
            continue
        try:
            reply = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            print(f"FAIL {example_id}: not JSON ({exc})")
            failed += 1
            continue
        problems = check(examples[example_id], reply)
        if problems:
            failed += 1
            print(f"FAIL {example_id}:")
            for problem in problems[:15]:
                print(f"   - {problem}")
        else:
            print(f"PASS {example_id}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
