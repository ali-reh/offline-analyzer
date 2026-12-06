"""Shared pieces of the extraction fine-tune: the prompt the model sees, the reply
shapes it must return, and the checks a reply must pass before it is trained on.

The task: one document + one request (Arabic or English) -> one JSON object, grounded
in the document. It fits the 12 GB card (trainplan.md section 1): a prompt is the
instruction, one document of at most MAX_DOC_CHARS and the request, with the reply about
800-1,800 tokens -- inside the 2,048-token training ceiling.

Three request kinds, one prompt:
- "full":   extract every field of FULL_SCHEMA
- "ask":    answer one question  -> ANSWER_SCHEMA
- "absent": a question the document does not answer -> found = false (no guessing)
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import json
import re
from typing import Any

#: Longer documents are left out of training: they would not fit with the reply.
MAX_DOC_CHARS = 2500

ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "answer": {"type": ["string", "null"]},
        "evidence": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
    },
    "required": ["found", "answer", "evidence"],
    "additionalProperties": False,
}

FULL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string", "enum": ["بيان", "خبر", "تصريح", "مقال"]},
        "issuer": {"type": ["string", "null"]},
        "event_date": {"type": ["string", "null"]},
        "places": {"type": "array", "items": {"type": "string"}},
        "people": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "birth_year": {"type": ["integer", "null"]},
                    "nationality": {"type": ["string", "null"]},
                    "role": {"type": ["string", "null"]},
                },
                "required": ["name", "birth_year", "nationality", "role"],
                "additionalProperties": False,
            },
        },
        "organizations": {"type": "array", "items": {"type": "string"}},
        "events": {"type": "array", "items": {"type": "string"}},
        "seized_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "string"},
                    "quantity": {"type": ["string", "null"]},
                },
                "required": ["item", "quantity"],
                "additionalProperties": False,
            },
        },
        "counts": {
            "type": "object",
            "properties": {
                "arrested": {"type": ["integer", "null"]},
                "killed": {"type": ["integer", "null"]},
                "injured": {"type": ["integer", "null"]},
            },
            "required": ["arrested", "killed", "injured"],
            "additionalProperties": False,
        },
        "summary": {"type": "string"},
    },
    "required": [
        "document_type",
        "issuer",
        "event_date",
        "places",
        "people",
        "organizations",
        "events",
        "seized_items",
        "counts",
        "summary",
    ],
    "additionalProperties": False,
}

QGEN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "minItems": 2,
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "answer": {"type": "string"},
                    "evidence": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 3,
                    },
                },
                "required": ["question", "answer", "evidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

INSTRUCTION = """أنت أداة لاستخراج المعلومات من المستندات. اقرأ المستند ثم نف\u0651ذ الطلب اعتماد\u064bا على المستند وحده.

القواعد:
1. أعد كائن JSON واحد\u064bا فقط بالشكل المطلوب، بلا أي نص قبله أو بعده.
2. لا تضف معلومة غير موجودة في المستند، ولا تستنتج ما لم ي\u064fذكر.
3. انسخ الأدلة (evidence) حرفي\u064bا من المستند: مقاطع قصيرة كما وردت تمام\u064bا.
4. إذا لم يرد الجواب في المستند فأعد "found": false و "answer": null و "evidence": [].
5. أجب بلغة الطلب: طلب بالعربية جوابه بالعربية، وطلب بالإنجليزية جوابه بالإنجليزية (والأدلة تبقى كما في المستند).
6. الأسماء المحجوبة مثل [اسم محجوب] والأحرف الأولى مثل «ح. ح.» ت\u064fنقل كما هي، ولا ي\u064fخم\u064e\u0651ن أصحابها."""

ANSWER_SHAPE = '{"found": true|false, "answer": "<الجواب أو null>", "evidence": ["<مقطع منسوخ حرفي\u064bا>", ...]}'

FULL_REQUEST = (
    "استخرج كل المعلومات المنظمة من المستند بالشكل التالي (القوائم الفارغة [] والقيم null لما لم ي\u064fذكر):\n"
    '{"document_type": "بيان|خبر|تصريح|مقال", "issuer": "الجهة المصدرة أو null", "event_date": "تاريخ الحدث كما ورد أو null", '
    '"places": [...], "people": [{"name": "...", "birth_year": سنة أو null, "nationality": "... أو null", "role": "... أو null"}], '
    '"organizations": [...], "events": ["ما حدث، بإيجاز"], "seized_items": [{"item": "...", "quantity": "... أو null"}], '
    '"counts": {"arrested": عدد أو null, "killed": عدد أو null, "injured": عدد أو null}, "summary": "ملخص في جملة أو جملتين"}'
)

QGEN_REQUEST = (
    "اكتب سؤالين أو ثلاثة أسئلة متنوعة قد يطرحها محلل على هذا المستند (من؟ ماذا؟ أين؟ متى؟ كم؟ لماذا؟)، "
    "يكون جواب كل منها موجود\u064bا في المستند، مع الجواب الدقيق ودليل منسوخ حرفي\u064bا. "
    'الشكل: {"items": [{"question": "...", "answer": "...", "evidence": ["..."]}]}'
)


def document_block(doc: dict[str, Any]) -> str:
    return (
        f'<document id="{doc["id"]}" date="{doc.get("date") or "غير معروف"}" '
        f'source="الوكالة الوطنية للإعلام">\n{doc.get("title", "")}\n\n{doc["text"]}\n</document>'
    )


def build_prompt(doc: dict[str, Any], kind: str, question: str | None = None) -> str:
    """The user turn, identical at training and at inference."""
    if kind == "full":
        request = FULL_REQUEST
    elif kind == "qgen":
        request = QGEN_REQUEST
    else:
        request = f"{question}\n\nالشكل: {ANSWER_SHAPE}"
    return f"{INSTRUCTION}\n\n{document_block(doc)}\n\nالطلب: {request}"


# ---------------- grounding ----------------

_MARKS = re.compile(r"[\u064b-\u0652\u0640\u0670]")
_PUNCT = re.compile(r"[\"'«»“”‘’()\[\]{}،,.:;؛!?؟\-–—/\\]")


def fold(text: str) -> str:
    """For matching only: diacritics and tatweel out, letter variants folded,
    punctuation to spaces, whitespace collapsed, lower case."""
    text = _MARKS.sub("", text)
    for a, b in (
        ("أ", "ا"),
        ("إ", "ا"),
        ("آ", "ا"),
        ("ٱ", "ا"),
        ("ة", "ه"),
        ("ى", "ي"),
        ("ؤ", "و"),
        ("ئ", "ي"),
    ):
        text = text.replace(a, b)
    text = _PUNCT.sub(" ", text)
    return " ".join(text.lower().split())


def grounded(snippet: str, doc_text: str) -> bool:
    """The snippet appears in the document as whole words (after folding): a quote cut
    mid-word ("... في الشراون") does not count."""
    s = fold(snippet)
    return bool(s) and f" {s} " in f" {fold(doc_text)} "


def _type_ok(value: Any, spec: Any) -> bool:
    kinds = spec if isinstance(spec, list) else [spec]
    checks = {
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
        "array": lambda v: isinstance(v, list),
        "object": lambda v: isinstance(v, dict),
    }
    return any(checks[k](value) for k in kinds)


def schema_problems(value: Any, schema: dict[str, Any], where: str = "$") -> list[str]:
    """The subset of JSON Schema these replies use; enough to reject a malformed reply."""
    problems: list[str] = []
    if "type" in schema and not _type_ok(value, schema["type"]):
        return [f"{where}: expected {schema['type']}"]
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{where}: {value!r} not in {schema['enum']}")
    if isinstance(value, dict) and "properties" in schema:
        for key in schema.get("required", []):
            if key not in value:
                problems.append(f"{where}.{key}: missing")
        for key, item in value.items():
            if key in schema["properties"]:
                problems += schema_problems(item, schema["properties"][key], f"{where}.{key}")
            elif schema.get("additionalProperties") is False:
                problems.append(f"{where}.{key}: not allowed")
    if isinstance(value, list) and "items" in schema:
        if len(value) > schema.get("maxItems", 10**9):
            problems.append(f"{where}: more than {schema['maxItems']} items")
        if len(value) < schema.get("minItems", 0):
            problems.append(f"{where}: fewer than {schema['minItems']} items")
        for i, item in enumerate(value):
            problems += schema_problems(item, schema["items"], f"{where}[{i}]")
    return problems


_ARABIC_NUM = re.compile(r"\d+|[٠-٩]+")


def check_reply(
    kind: str, reply: Any, doc: dict[str, Any], question: str | None = None
) -> list[str]:
    """Every reason a reply must not be trained on. Empty list = keep it."""
    text = f"{doc.get('title', '')}\n{doc['text']}"
    if kind == "full":
        problems = schema_problems(reply, FULL_SCHEMA)
        if problems:
            return problems
        for name in ("places", "organizations"):
            for v in reply[name]:
                if not grounded(v, text):
                    problems.append(f"{name}: {v!r} not in the document")
        for p in reply["people"]:
            if not grounded(p["name"], text):
                problems.append(f"people: {p['name']!r} not in the document")
            if p["birth_year"] is not None and str(p["birth_year"]) not in text:
                problems.append(f"people: birth year {p['birth_year']} not in the document")
        for s in reply["seized_items"]:
            if not grounded(s["item"], text):
                problems.append(f"seized_items: {s['item']!r} not in the document")
        if reply["issuer"] and not grounded(reply["issuer"], text):
            problems.append(f"issuer: {reply['issuer']!r} not in the document")
        if not reply["summary"].strip():
            problems.append("summary is empty")
        return problems
    if kind == "qgen":
        problems = schema_problems(reply, QGEN_SCHEMA)
        if problems:
            return problems
        for i, item in enumerate(reply["items"]):
            for e in item["evidence"]:
                if not grounded(e, text):
                    problems.append(f"items[{i}] evidence not verbatim: {e[:60]!r}")
            if not item["answer"].strip() or not item["question"].strip():
                problems.append(f"items[{i}] empty question or answer")
        return problems
    problems = schema_problems(reply, ANSWER_SCHEMA)
    if problems:
        return problems
    if reply["found"]:
        if not reply["answer"] or not str(reply["answer"]).strip():
            problems.append("found but no answer")
        if not reply["evidence"]:
            problems.append("found but no evidence")
        for e in reply["evidence"]:
            if not grounded(e, text):
                problems.append(f"evidence not verbatim: {e[:60]!r}")
        if (
            question
            and _is_english(question)
            and _ARABIC_LETTERS.search(reply["answer"] or "")
            and not _LATIN.search(reply["answer"] or "")
        ):
            problems.append("English question answered in Arabic")
    else:
        if reply["answer"] is not None or reply["evidence"]:
            problems.append("not found, yet an answer or evidence is given")
    return problems


_ARABIC_LETTERS = re.compile(r"[ء-ي]")
_LATIN = re.compile(r"[A-Za-z]")


def _is_english(text: str) -> bool:
    return len(_LATIN.findall(text)) > len(_ARABIC_LETTERS.findall(text))


def reply_text(reply: Any) -> str:
    """The assistant turn exactly as trained: compact JSON, Arabic as Arabic."""
    return json.dumps(reply, ensure_ascii=False)
