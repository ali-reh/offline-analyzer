"""What a document asked for in the chat is made from, when the request is about the
library's own documents (Ali, 2026-11-09: "a Word document in Arabic explaining all my
documents, each with its title, summary, key figures, dates and parties" came back as a
template of [brackets] -- nothing of his documents reached it).

- "all my documents", «كل مستنداتي», «كل الملفات تبعي»: every document, as an overview
  built from the summaries the app wrote when it read them (`overview`);
- a kind of them -- "my contracts", «العقود كلن», «عن الفواتير»: those of that category;
- documents named by their titles -- "invoices_q3", "contrat_fr": their text, as notes to
  write from (`notes`). More than a few named: an overview of those.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from offline_analyzer.core.ports import DocumentRepository

#: "all my documents", "every file", «كل مستنداتي», «الملفات كلها», «كل الملفات تبعي».
_ALL = re.compile(
    r"\b(?:all|every|each)\s+(?:of\s+)?(?:my|the|our)?\s*(?:documents?|files?|docs?)\b"
    r"|\b(?:my|the)\s+(?:whole\s+|entire\s+)?library\b"
    r"|(?<!\w)[وبل]?(?:كل|جميع|كافة|كلّ)\s+(?:مستنداتي|ملفاتي|وثائقي|المستندات|الملفات|الوثائق|الوثايق)"
    r"(?!\w)"
    r"|(?<!\w)(?:مستنداتي|ملفاتي|المستندات|الملفات|الوثائق)\s+(?:كلها|كلن|كلهم|جميعها|كلّها)"
    r"(?!\w)",
    re.IGNORECASE,
)
#: A kind of document, as the library names it.
_KINDS = {
    "Contract": r"contracts|العقود|عقودي",
    "Invoice": r"invoices|bills|الفواتير|فواتيري",
    "Report": r"reports|التقارير|تقاريري",
    "Policy": r"policies|السياسات",
    "Receipt": r"receipts|الإيصالات|الوصولات|الايصالات",
    "Letter": r"letters|الرسائل|رسائلي",
    "Certificate": r"certificates|الشهادات|شهاداتي",
}
#: A subject narrower than a category, and the titles that say it: "my leases", «عقود
#: الإيجار» are the documents with "lease" in their titles -- with the NDA and the bill of
#: sale they are all Contracts (Ali, 2026-11-10: «عقود الإيجار» picked nothing).
_SUBJECTS = (
    (
        re.compile(
            r"\b(?:leases|lease\s+(?:agreements|contracts)|rental\s+(?:agreements|contracts))\b"
            r"|(?<!\w)[وبل]?(?:ال)?عقود\s+(?:ال)?(?:[اإ]يجار|[اأ]جار)(?!\w)|(?<!\w)[اإ]يجاراتي(?!\w)",
            re.IGNORECASE,
        ),
        re.compile(r"lease|(?<![a-z])rent|[اإ]يجار", re.IGNORECASE),
    ),
)
#: "a report on ...", «تقرير», «دراسة», «تحليل»: written from the documents, not an
#: overview of each in turn.
_REPORT = re.compile(
    r"\b(?:report|study|analy[sz]\w*|review)\b|(?<!\w)[وب]?(?:تقرير|دراس[ةه]|تحليل)",
    re.IGNORECASE,
)
_ALL_OF = r"(?:all|every|each|كل|جميع|كافة)"
_ALL_AFTER = r"(?:كلها|كلن|كلهم|جميعها|all)"
_ABOUT = r"(?:about|on|of|for|covering|عن|حول|بخصوص|لـ?)"


@dataclass(frozen=True)
class Gathered:
    """What the request is made from: an overview of many documents (`overview`, for
    the builder) or the text of a few (`notes`, for the model to write from)."""

    titles: tuple[str, ...]
    overview: str = ""
    notes: str = ""


def gather(
    request: str, documents: DocumentRepository, *, notes_budget: int = 12_000
) -> Gathered | None:
    """The library's documents `request` is about, or None when it names none."""
    everything = [d for d in documents.list_all() if d.title]
    if not everything:
        return None
    named = _named(request, everything)
    if named:
        # «عن عقود الإيجار بمكتبتي lease_ar و lease_en ...»: the leases, the named and the
        # others -- the commercial lease was left out (Ali's leases report, 2026-11-10).
        named += [d for d in _of_subject(request, everything) if d not in named]
    if named and len(named) <= 4:
        return Gathered(
            tuple(d.title or "" for d in named), notes=_texts(named, documents, notes_budget)
        )
    chosen = named
    if not chosen:
        chosen = _of_subject(request, everything)
    if not chosen:
        kinds = _kinds(request)
        if kinds:
            chosen = [d for d in everything if d.category in kinds]
        elif _ALL.search(request):
            chosen = everything
    if not chosen:
        return None
    if (_COMPARE.search(request) or _REPORT.search(request)) and len(chosen) <= 15:
        # "compare them", «قارن بيناتن», «تقرير عن عقود الإيجار»: a report written from
        # them, not an overview of each in turn (the night run, 2026-11-09).
        return Gathered(
            tuple(d.title or "" for d in chosen),
            notes=_briefly(chosen, documents, notes_budget),
        )
    return Gathered(tuple(d.title or "" for d in chosen), overview=_overview(chosen, documents))


def _named(request: str, everything: list[Any]) -> list[Any]:
    """The documents whose titles the request says ("lease_en", "lease en 2"); a title
    inside a longer one ("lease_en" in "lease_en_2") does not count."""
    text = request.casefold()
    found = []
    for document in sorted(everything, key=lambda d: -len(d.title)):
        title = document.title.casefold()
        if len(title) < 5:
            continue
        spellings = {title, title.replace("_", " "), title.replace("_", "-")}
        for spelled in spellings:
            hit = re.search(rf"(?<![\w-]){re.escape(spelled)}(?![\w-])", text)
            if hit:
                found.append(document)
                text = text[: hit.start()] + " " + text[hit.end() :]
                break
    return sorted(found, key=everything.index)


def _of_subject(request: str, everything: list[Any]) -> list[Any]:
    """The documents of a subject the request names ("my leases"), by their titles."""
    for said, titled in _SUBJECTS:
        if said.search(request):
            return [d for d in everything if titled.search(d.title or "")]
    return []


def _kinds(request: str) -> set[str]:
    kinds = set()
    for category, words in _KINDS.items():
        if re.search(
            rf"(?<!\w)(?:{_ALL_OF}\s+(?:my\s+|the\s+|of\s+my\s+)?(?:{words})"
            rf"|(?:{words})\s+{_ALL_AFTER}"
            rf"|{_ABOUT}\s*(?:my\s+|the\s+|all\s+(?:my\s+|the\s+)?)?(?:{words}))(?!\w)",
            request,
            re.IGNORECASE,
        ):
            kinds.add(category)
    return kinds


def _texts(named: list[Any], documents: DocumentRepository, budget: int) -> str:
    each = max(1500, budget // max(1, len(named)))
    parts = []
    for document in named:
        pages = documents.get_pages(document.id)
        text = "\n".join(p.text for p in pages if p.text.strip())
        parts.append(f"[{document.title}]\n{text[:each]}")
    return "\n\n".join(parts)


def _overview(chosen: list[Any], documents: DocumentRepository) -> str:
    """The documents, each with what the app knows of it: JSON, for the builder."""
    rows = []
    for document in chosen:
        summary = documents.get_summary(document.id)
        rows.append(
            {
                "title": document.title,
                "category": document.category or "Other",
                "language": document.language or "",
                "short": summary.short.strip() if summary else "",
                "key_points": [p.strip() for p in (summary.key_points if summary else [])][:8],
            }
        )
    return json.dumps(rows, ensure_ascii=False)


#: "compare them", "a comparison", «قارن بيناتن», «مقارنة».
_COMPARE = re.compile(
    r"\bcompar\w*|\bversus\b|\bvs\.?\b|(?<!\w)[وب]?(?:قارن|مقارن[ةه]|قارني|يقارن)\w*",
    re.IGNORECASE,
)


def _briefly(chosen: list[Any], documents: DocumentRepository, budget: int) -> str:
    """Each document to write from: its whole text when short, else the summary the app
    wrote and its key points -- all of them within `budget`."""
    each = max(600, budget // max(1, len(chosen)))
    parts = []
    for document in chosen:
        pages = documents.get_pages(document.id)
        text = "\n".join(p.text for p in pages if p.text.strip())
        if len(text) > each:
            summary = documents.get_summary(document.id)
            points = "\n".join(
                f"- {p.strip()}" for p in (summary.key_points if summary else [])[:8]
            )
            text = ((summary.short.strip() if summary else "") + "\n" + points).strip() or text[
                :each
            ]
        parts.append(f"[{document.title}]\n{text[:each]}")
    return "\n\n".join(parts)
