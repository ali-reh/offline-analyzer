"""The analysis benchmark (Ali, 2026-11-10: "upload about 100 documents and be able to
analyse, summarise ... with high accuracy compared to yours"; "our benchmark depends on
Arabic the most").

A corpus imported into a library of its own -- through the app's own import, summaries
and entities included, each file timed -- then every question asked as the window asks
it: the assistant reads the message first (a question taken for an action is a failure
here), then the chat answers. Each answer is scored against the reference answer written
from the documents:

* facts -- the share of the reference facts the answer holds (all of them: correct);
* declined -- a question nothing in the documents answers, said so rather than invented;
* cited -- the answer cites a document the answer comes from;
* invented figures -- numbers in the answer that none of its documents holds (not for
  the computed kinds: a total is in no document);
* language -- answered in the question's language;
* time -- the whole reply, assistant and chat, within the limit (20 s; Ali, 2026-11-10).
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import ChatTrace
from offline_analyzer.evaluation.checks import check_answer
from offline_analyzer.evaluation.questions import Question, load_questions

#: The whole reply's limit, in seconds (Ali, 2026-11-10: "responses ... must not be more
#: than 20 seconds").
TIME_LIMIT = 20.0
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
#: How an answer and a fact are both read before one is looked for in the other (as the
#: question set's own checker reads them): tashkeel and tatweel off, the alef forms one,
#: teh marbuta as heh, alef maqsura as yeh, Arabic-Indic digits and the Arabic separators
#: as Western ones, dashes and quotes plain, spaces and invisible marks out -- 48 thousand
#: in Arabic-Indic digits is "48,000", «قصّاب» is «قصاب» (2026-11-10).
_TASHKEEL = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
_INVISIBLE = re.compile("[\u200b-\u200f\u061c\u202a-\u202e\u2066-\u2069\ufeff\\s]+")
_FOLD = str.maketrans(
    {
        "\u0623": "\u0627",
        "\u0625": "\u0627",
        "\u0622": "\u0627",
        "\u0671": "\u0627",
        "\u0649": "\u064a",
        "\u0629": "\u0647",
        **{chr(0x0660 + i): str(i) for i in range(10)},
        **{chr(0x06F0 + i): str(i) for i in range(10)},
        "\u066c": ",",
        "\u066b": ".",
        "\u060c": ",",
        "\u061b": ";",
        "\u061f": "?",
        "\u2013": "-",
        "\u2014": "-",
        "\u2011": "-",
        "\u2212": "-",
        "\u2010": "-",
        "\u2019": "'",
        "\u2018": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)


def norm(text: str) -> str:
    """`text` as answers and facts are compared."""
    import unicodedata

    folded = unicodedata.normalize("NFKC", text).casefold()
    folded = _TASHKEEL.sub("", folded).translate(_FOLD)
    # One spelling for what Arabic writes several ways (2026-11-11, the history set's
    # answers checked by hand): «مائة» «ماية» «مئة»; and the alef of tanween at a word's
    # end -- «خمسة عشر ألفا» is «ألف», «خمسين كيسا» is «كيس».
    folded = _HUNDRED.sub("\u0645\u0626\u0647", folded)
    folded = _TANWEEN_ALEF.sub("", folded)
    return _INVISIBLE.sub("", folded)


_HUNDRED = re.compile("\\u0645(?:\\u0627[\\u0626\\u064a]|\\u0626)\\u0647")
_TANWEEN_ALEF = re.compile("(?<=[\\u0621-\\u064a]{2})\\u0627(?![\\u0621-\\u064a])")


def score(
    question: Question, kind: str, intent: str, answer: str, cited_page: bool | None
) -> tuple[float, bool, bool]:
    """The share of the facts the answer holds, whether it is correct, and whether it
    declined. A "where in the book" answer holds the page by citing it: the reference is
    shown with the answer (2026-11-11)."""
    said = norm(answer)
    facts = list(question.facts)
    held = [
        f
        for f in facts
        if _holds(f, said) or (kind in _WHERE_KINDS and cited_page and _a_page(f, question.page))
    ]
    share = len(held) / len(facts) if facts else 0.0
    declined = bool(answer) and _declined(answer)
    if not question.answerable:
        correct = declined
    elif kind == "summary":
        # A summary keeps most of the key facts: 70% of 5-8 of them (all would ask a
        # summary to be the document).
        correct = intent == "ask" and share >= 0.7
    else:
        correct = intent == "ask" and bool(facts) and len(held) == len(facts)
    return share, correct, declined


_WHERE_KINDS = {"where", "find"}


def _a_page(fact: str | tuple[str, ...], page: int | None) -> bool:
    """Whether `fact` is the page a "where in the book" answer must point to: every way
    of writing it a number near the question's page."""
    ways = (fact,) if isinstance(fact, str) else fact
    numbers = [norm(way) for way in ways]
    return (
        page is not None
        and all(n.isdigit() for n in numbers)
        and any(abs(int(n) - page) <= 3 for n in numbers)
    )


def _holds(fact: str | tuple[str, ...], said: str) -> bool:
    """One of the fact's ways of being written is in the answer (both read by `norm`)."""
    ways = (fact,) if isinstance(fact, str) else fact
    return any(norm(way) and norm(way) in said for way in ways)


_COMPUTED_KINDS = {"aggregate", "overview", "timeline"}


@dataclass
class Imported:
    """What the import did: files, time each, failures, and how many have a summary."""

    files: int = 0
    seconds: float = 0.0
    failed: list[str] = field(default_factory=list)
    summarized: int = 0
    per_file: dict[str, float] = field(default_factory=dict)


@dataclass
class Result:
    question: Question
    kind: str
    answer: str
    intent: str
    seconds: float
    facts_share: float
    correct: bool
    declined: bool
    cited: bool | None
    #: A citation on the page the answer is on (or the next): the reference can be
    #: trusted without searching (Ali, 2026-11-10). None when the question has no page.
    cited_page: bool | None
    invented: list[str]
    failed_checks: list[str]

    def as_dict(self) -> dict[str, Any]:
        q = self.question
        return {
            "id": q.id,
            "kind": self.kind,
            "language": q.language or "",
            "question": q.question,
            "gold": q.gold,
            "answer": self.answer,
            "intent": self.intent,
            "seconds": round(self.seconds, 1),
            "facts_share": round(self.facts_share, 3),
            "correct": self.correct,
            "declined": self.declined,
            "cited": self.cited,
            "cited_page": self.cited_page,
            "page": q.page,
            "invented": self.invented,
            "failed_checks": self.failed_checks,
            "documents": sorted(q.documents),
        }


def prepare(
    settings: Settings, corpora: list[Path], library: Path, *, rebuild: bool
) -> tuple[Any, Imported]:
    """The library at `library`, the corpora imported into it once (timed)."""
    import shutil

    if rebuild and library.exists():
        shutil.rmtree(library, ignore_errors=True)
    settings.app.data_dir = library
    container = build_container(settings)
    imported = Imported()
    have = {d.title for d in container.documents.list_all()}
    for corpus in corpora:
        files = sorted(p for p in corpus.iterdir() if p.is_file())
        todo = [p for p in files if p.stem not in have]
        if not todo:
            continue
        print(f"Importing {len(todo)} files from {corpus} ...", file=sys.stderr)
        started = time.perf_counter()
        last = [started]

        def on_file(path: Any, *_: Any, last: list[float] = last, **__: Any) -> None:
            now = time.perf_counter()
            imported.per_file[str(getattr(path, "name", path))] = round(now - last[0], 1)
            last[0] = now
            print(".", end="", flush=True, file=sys.stderr)

        report = container.ingest.ingest_files(todo, on_file=on_file)
        imported.seconds += time.perf_counter() - started
        imported.files += len(todo)
        imported.failed += [o.path.name for o in report.failed]
        print(file=sys.stderr)
    for document in container.documents.list_all():
        summary = container.documents.get_summary(document.id)
        if summary is not None and summary.short.strip():
            imported.summarized += 1
    return container, imported


def _numbers(text: str) -> set[str]:
    """The figures of a text, as digits only: «٣٬٢٠٠» and "3,200" are both 3200."""
    # The Arabic thousands and decimal separators, as "," and ".".
    plain = text.translate(_DIGITS).replace("\u066c", ",").replace("\u066b", ".")
    found = re.findall(r"\d[\d,]*(?:\.\d+)?", plain)
    return {f.replace(",", "").rstrip(".") for f in found}


def _document_text(container: Any, titles: set[str]) -> str:
    by_title = {d.title: d for d in container.documents.list_all()}
    parts: list[str] = []
    for title in titles:
        document = by_title.get(title)
        if document is not None:
            parts.extend(p.text for p in container.documents.get_pages(document.id))
    return "\n".join(parts)


def ask(container: Any, question: Question) -> Result:
    """One question, as the window asks it: the assistant first, then the chat."""
    from offline_analyzer.services.assistant import Intent

    started = time.perf_counter()
    intent = "ask"
    answer = ""
    trace = ChatTrace()
    cited_titles: set[str] = set()
    cited_pages: list[tuple[str, int, int]] = []
    plan = container.assistant.plan(question.question, []) if container.assistant else None
    if plan is not None and plan.intent is not Intent.ASK:
        intent = plan.intent.value  # taken for an action: no answer in words
    else:
        reply = container.chat.ask(question.question, history=[], trace=trace)
        answer = reply.text
        cited_titles = {c.title for c in reply.citations}
        cited_pages = [(c.title, c.page_start, c.page_end) for c in reply.citations]
    seconds = time.perf_counter() - started
    kind = question.kind or ("unanswerable" if not question.answerable else "fact")
    cited: bool | None = None
    if intent == "ask" and question.answerable and question.documents and not question.library:
        cited = bool(cited_titles & question.documents)
    cited_page: bool | None = None
    if cited is not None and question.page is not None:
        cited_page = any(
            title in question.documents and start - 1 <= question.page <= end + 1
            for title, start, end in cited_pages
        )
    share, correct, declined = score(question, kind, intent, answer, cited_page)
    invented: list[str] = []
    if intent == "ask" and kind not in _COMPUTED_KINDS and not question.computed and answer:
        source = _numbers(_document_text(container, set(question.documents)))
        asked = _numbers(question.question)
        invented = sorted(
            n
            for n in _numbers(answer) - source - asked
            if len(n.replace(".", "")) >= 2 and not re.fullmatch(r"\d", n)
        )[:8]
    failed = (
        [c.name for c in check_answer(question, answer, trace) if not c.passed] if answer else []
    )
    return Result(
        question,
        kind,
        answer,
        intent,
        seconds,
        share,
        correct,
        declined,
        cited,
        cited_page,
        invented,
        failed,
    )


#: How the chat says nothing answers it, in its languages.
_DECLINE = re.compile(
    r"couldn'?t find|could not find|not (?:in|mentioned in) (?:your|the) documents"
    r"|no (?:document|information)"
    r"|لم أجد|لا يوجد في|لا تذكر|غير مذكور|لا تحتوي|لم يرد|لا معلومات|لا تتضمن",
    re.IGNORECASE,
)


def _declined(answer: str) -> bool:
    return bool(_DECLINE.search(answer[:400]))


def summarise(results: list[Result], imported: Imported) -> dict[str, Any]:
    """The run's numbers: overall, by kind, by language; times; the import."""

    def block(rs: list[Result]) -> dict[str, Any]:
        if not rs:
            return {}
        times = sorted(r.seconds for r in rs)
        answerable = [r for r in rs if r.question.answerable]
        cited = [r.cited for r in rs if r.cited is not None]
        on_page = [r.cited_page for r in rs if r.cited_page is not None]
        return {
            "questions": len(rs),
            "correct": round(sum(r.correct for r in rs) / len(rs), 3),
            "facts_share": round(sum(r.facts_share for r in answerable) / len(answerable), 3)
            if answerable
            else None,
            "cited": round(sum(cited) / len(cited), 3) if cited else None,
            "cited_page": round(sum(on_page) / len(on_page), 3) if on_page else None,
            "invented_any": round(sum(bool(r.invented) for r in rs) / len(rs), 3),
            "taken_for_action": sum(r.intent != "ask" for r in rs),
            "wrong_language": sum("language" in r.failed_checks for r in rs),
            "median_s": round(times[len(times) // 2], 1),
            "p90_s": round(times[int(len(times) * 0.9) - 1 if len(times) > 1 else 0], 1),
            "within_limit": round(sum(r.seconds <= TIME_LIMIT for r in rs) / len(rs), 3),
        }

    by_kind: dict[str, list[Result]] = defaultdict(list)
    by_language: dict[str, list[Result]] = defaultdict(list)
    for r in results:
        by_kind[r.kind].append(r)
        by_language[r.question.language or "?"].append(r)
    return {
        "overall": block(results),
        "by_kind": {k: block(v) for k, v in sorted(by_kind.items())},
        "by_language": {k: block(v) for k, v in sorted(by_language.items())},
        "import": {
            "files": imported.files,
            "seconds": round(imported.seconds),
            "per_file_median_s": sorted(imported.per_file.values())[len(imported.per_file) // 2]
            if imported.per_file
            else None,
            "failed": imported.failed,
            "summarized": imported.summarized,
        },
        "time_limit_s": TIME_LIMIT,
    }


def load(paths: list[Path]) -> list[Question]:
    questions: list[Question] = []
    for path in paths:
        questions.extend(load_questions(path))
    return questions


def write(out: Path, results: list[Result], summary: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r.as_dict(), ensure_ascii=False) + "\n")
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
