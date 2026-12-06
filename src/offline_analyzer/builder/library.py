"""The built-in templates, ready to fill.

Each is a JSON file in `library/` -- a DocState with `{{placeholders}}` -- used two
ways: as the starting point when a template of that kind is asked for (the layout is
right from the start, not the model's guess), and as an example the model learns the
shape from when it designs a kind the library does not have.

A kind may have an Arabic one of its own beside it, `<kind>.ar.json`: designed for
Arabic, not converted -- used whenever the document is in Arabic (Ali, 2026-11-10: the
set was replaced by Qwen's designs and Claude's proposals and articles).
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

from offline_analyzer.builder.state import DocState

FOLDER = Path(__file__).parent / "library"

#: The words a request uses for each template, English and Arabic; the first match wins,
#: so the more particular kinds come first.
_TRIGGERS: list[tuple[str, str]] = [
    ("internship_report", r"\binternship\s+report\b|\btraining\s+report\b|تقرير\s+(?:ال)?تدريب"),
    (
        "cover_letter",
        r"\bcover(?:ing)?\s*letter\b|\bmotivation\s+letter\b|\bapplication\s+letter\b|رسالة\s+(?:تغطية|تقديم)",
    ),
    (
        "cv_two_column",
        r"\b(?:two|2|double)[- ]?colu?mns?\b.*\b(?:cv|resume|curriculum)\b|\b(?:cv|resume"
        r"|curriculum vitae)\b.*\b(?:two|2|double)[- ]?colu?mns?\b|\bsidebar\b.*\b(?:cv|resume)\b"
        r"|\b(?:cv|resume)\b.*\bsidebar\b",
    ),
    (
        "cv",
        r"\bcv\b|\bc\.v\.?|\bresume\b|\bcurriculum\s+vitae\b|\bresum[eé]\b|سيرة\s+ذاتية|السيرة\s+الذاتية",
    ),
    ("invoice", r"\binvoice\b|\bbill\b(?!\s+to)|\breceipt\b|فاتورة"),
    (
        "meeting_notes",
        r"\bmeeting\s+(?:notes|minutes)\b|\bminutes\b|\bmeeting\b|محضر\s+(?:ال)?اجتماع|محضر",
    ),
    (
        "research_proposal",
        r"\bresearch\s+proposal\b|\bthesis\s+proposal\b|مقترح\s+بحث|مقترح\s+رسال[ةه]|خط[ةه]\s+بحث",
    ),
    (
        "grant_proposal",
        r"\b(?:grant|funding)\s+(?:proposal|application|request)\b|طلب\s+(?:تمويل|منح[ةه])"
        r"|مقترح\s+(?:تمويل|منح[ةه])",
    ),
    ("project_proposal", r"\bproposal\b|\bproject\s+plan\b|مقترح|اقتراح\s+مشروع"),
    ("certificate", r"\bcertificate\b|\bdiploma\b|\baward\b|شهادة"),
    ("memo", r"\bmemo\b|\bmemorandum\b|مذكرة"),
    (
        "academic_article",
        r"\b(?:academic|scientific|research|journal)\s+(?:article|paper)\b|ورق[ةه]\s+بحثي[ةه]"
        r"|مقال[ةه]?\s+(?:علمي[ةه]?|[أا]كاديمي[ةه]?|بحثي[ةه]?)",
    ),
    ("blog_article", r"\bblog\s*(?:post|article)?\b|تدوين[ةه]|مقال[ةه]?\s+(?:مدون[ةه]|للمدون[ةه])"),
    ("letter", r"\bletter\b|رسالة|خطاب|كتاب\s+رسمي"),
    ("article", r"\barticles?\b|\bop-?ed\b|(?<!\w)[وب]?(?:ال)?مقال[ةه]?(?!\w)"),
    ("report", r"\breport\b|تقرير"),
]

#: The names shown and said for each.
TITLES = {
    "cv": "CV / resume (one column)",
    "cv_two_column": "CV / resume (two columns)",
    "cover_letter": "Cover letter",
    "letter": "Formal letter",
    "invoice": "Invoice",
    "meeting_notes": "Meeting notes",
    "report": "Report",
    "project_proposal": "Project proposal",
    "certificate": "Certificate",
    "memo": "Memo",
    "internship_report": "Internship report",
    "research_proposal": "Research proposal",
    "grant_proposal": "Grant proposal",
    "article": "Article",
    "academic_article": "Academic article",
    "blog_article": "Blog article",
}

#: The names the sidebar shows in Arabic -- friendly, as people call them (Ali, 2026-11-10).
TITLES_AR = {
    "cv": "سيرة ذاتية",
    "cv_two_column": "سيرة ذاتية بعمودين",
    "cover_letter": "رسالة تقديم لوظيفة",
    "letter": "رسالة رسمية",
    "invoice": "فاتورة",
    "meeting_notes": "محضر اجتماع",
    "report": "تقرير",
    "project_proposal": "مقترح مشروع",
    "certificate": "شهادة تقدير",
    "memo": "مذكرة داخلية",
    "internship_report": "تقرير تدريب",
    "research_proposal": "مقترح بحثي",
    "grant_proposal": "طلب منحة أو تمويل",
    "article": "مقال",
    "academic_article": "مقال علمي",
    "blog_article": "تدوينة",
}


def names() -> list[str]:
    """The kinds, each once (its Arabic one is not another kind)."""
    return sorted(p.stem for p in FOLDER.glob("*.json") if not p.stem.endswith(".ar"))


def has_arabic(key: str) -> bool:
    return (FOLDER / f"{key}.ar.json").is_file()


@cache
def _raw(key: str) -> str:
    return (FOLDER / f"{key}.json").read_text(encoding="utf-8")


def load(key: str, *, arabic: bool = False) -> DocState:
    """A fresh copy of the library template `key` (a new id each time) -- its Arabic one,
    when `arabic` and it has one."""
    if key not in names():
        raise KeyError(f"no template called {key!r}")
    raw = _raw(f"{key}.ar") if arabic and has_arabic(key) else _raw(key)
    return DocState.model_validate(json.loads(raw)).with_ids()


def pick(request: str) -> str | None:
    """The library template a request names ("a cv template", "فاتورة"); None when it
    names none of them."""
    text = request.casefold()
    text = re.sub(r"\b(?:resum|resumee|cirriculum|curiculum|curriculm)\b", "resume", text)
    text = re.sub(r"\bc\s*v\b", "cv", text)
    text = re.sub(r"\binvoic\b|\binvioce\b|\binvoce\b", "invoice", text)
    text = re.sub(r"\bletr\b|\bleter\b|\blettre\b", "letter", text)
    text = re.sub(r"\bcertificat\b|\bcertifcate\b|\bcertficate\b", "certificate", text)
    text = re.sub(r"\breprot\b|\brepot\b|\braport\b", "report", text)
    text = re.sub(r"\bcolums?\b|\bcoloumns?\b|\bcolumm?s\b|\bclumns?\b", "columns", text)
    text = re.sub(r"\bcoverletter\b", "cover letter", text)
    text = re.sub(r"\bcovr\b|\bcovering\b", "cover", text)
    text = re.sub(r"\bcover\s*l?etter\b|\bcover\s+leter\b", "cover letter", text)
    for key, pattern in _TRIGGERS:
        if re.search(pattern, text):
            return key
    return None


def example(key: str) -> str:
    """The template as compact JSON, for a prompt."""
    state = load(key)
    return state.model_dump_json(
        exclude={
            "id",
            "typography",
            "layout",
            "hints",
            "fill",
            "page_target",
            "schema_version",
            "source_template",
        },
        exclude_defaults=True,
    )
