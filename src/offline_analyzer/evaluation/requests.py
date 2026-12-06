"""How well the chat understands what it is asked to do (Ali, 2026-11-04: "make tests
and check false positives ... the same experience I have with you or OpenAI").

A labelled set of messages -- requests, traps that only look like requests, follow-ups
with the conversation and the files sent before them -- is read by the assistant
(services/assistant.py), with its rules alone or with the chat model, and each reading
is put in one of the ways people feel it:

* false action -- a question, a thank-you, a how-to read as something to do. The worst
  mistake: the chat sets off to do what nobody asked.
* missed action -- a request answered with words.
* wrong action -- a request read as another one.
* wrong detail -- the right action with the wrong template, brief, category, format ...
* not yet -- what the app cannot do yet (a file sent back in the chat, a document
  rewritten, a format converted), counted apart: the road ahead. Answering with words
  is the honest fallback; doing something else instead is said too.

The set, tests/fixtures/assistant_eval/messages.yaml, was written by someone who had not
seen the rules, so it measures people's wording rather than the rules' own. The command
line is scripts/eval_requests.py; tests/unit/test_assistant_eval.py keeps the rules from
slipping back (a baseline of the cases that pass).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.config.paths import app_root
from offline_analyzer.core.ports import ChatMessage, LanguageModel
from offline_analyzer.services.assistant import Assistant, Plan

FIXTURES = app_root() / "tests" / "fixtures" / "assistant_eval"
MESSAGES = FIXTURES / "messages.yaml"
BASELINE = FIXTURES / "baseline.json"

#: The library every case is read against: the set was written for it.
TEMPLATES: tuple[tuple[str, str, str | None], ...] = (
    ("t-cv-modern", "CV (modern)", "CV"),
    ("t-cv-classic", "CV (classic)", "CV"),
    ("t-cover", "Cover letter", "Letter"),
    ("t-intern", "Internship report", "Report"),
    ("t-fyp", "FYP proposal", "Proposal"),
    ("t-cert", "Course certificate", "Certificate"),
    ("t-cpp", "C++ Project Template", None),
    ("t-java", "Java Project Proposal", None),
    ("t-ar-report", "تقرير عن التنوع السكاني في لبنان", None),
    ("t-ar-cv", "السيرة الذاتية", "CV"),
)
CATEGORIES = ("Contract", "Invoice", "Report", "Letter", "Needs review")
DOCUMENTS = (
    ("d-board", "Board minutes March 2024"),
    ("d-lease", "Lease agreement - Sara Khalil"),
    ("d-loan", "Bank loan offer"),
    ("d-invoice", "Invoice 2291 - Office supplies"),
    ("d-sales", "Quarterly sales report Q3"),
    ("d-board-ar", "محضر اجتماع مجلس الإدارة"),
    ("d-contract", "Employment contract - Rami Haddad"),
    ("d-slides", "Project kickoff slides"),
)
HOME_FOLDERS = ("Downloads", "Desktop", "Documents")
#: The app's commands by name, as the window's menus and Ctrl+K list them.
COMMANDS = (
    "Import…",
    "Import a template…",
    "Organize into folders…",
    "Export…",
    "Undo last organize",
    "New chat",
    "Recent chats",
    "All documents",
    "Search",
    "Saved searches",
    "People & places",
    "Needs review",
    "Overview",
    "Write a document…",
    "Design a template…",
    "Templates",
    "House style",
    "Settings & health",
    "Show tasks running",
    "Check health again",
)

#: What people ask for that the app cannot do yet.
FUTURE: frozenset[str] = frozenset()
#: Asked for by another name: a document converted to PDF is a file sent as a PDF.
SAME_AS = {"convert_document": "send_file"}
#: The details a case can expect, in the order they are reported.
DETAILS = (
    "template",
    "options",
    "brief",
    "category",
    "format",
    "scope",
    "move",
    "setting",
    "value",
    "screen",
    "document",
    "query",
    "folder",
    "file_format",
    "answer_as",
)
PROBLEMS = (
    "false_action",
    "missed_action",
    "wrong_action",
    "wrong_detail",
    "not_yet",
)


@dataclass(frozen=True)
class Case:
    id: str
    message: str
    #: request | trap | follow_up
    kind: str
    intent: str
    note: str = ""
    history: tuple[ChatMessage, ...] = ()
    #: Names of files sent to the chat before this message.
    attached: tuple[str, ...] = ()
    #: The details the message determines (DETAILS), as the set gives them.
    expected: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Result:
    case: Case
    plan: Plan
    #: "" when it read the message right; else one of PROBLEMS.
    problem: str
    why: str = ""

    @property
    def ok(self) -> bool:
        return not self.problem


def load_cases(path: Path = MESSAGES) -> list[Case]:
    # Imported here: PyYAML is a dev dependency.
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw = data["cases"] if isinstance(data, dict) else data
    cases = []
    for item in raw:
        # The set nests them (context: history / attached; expected: details); flat works too.
        context = item.get("context") or item
        details = item.get("expected") or item
        history = tuple(
            {"role": str(m["role"]), "content": str(m["content"])}
            for m in context.get("history") or ()
        )
        cases.append(
            Case(
                id=str(item["id"]),
                message=str(item["message"]),
                kind=str(item.get("kind", "request")),
                intent=str(item["intent"]),
                note=str(item.get("note") or ""),
                history=history,  # type: ignore[arg-type]
                attached=tuple(str(name) for name in context.get("attached") or ()),
                expected={key: details[key] for key in DETAILS if key in details},
            )
        )
    return cases


def digest(cases: Sequence[Case]) -> str:
    text = json.dumps(
        [(c.id, c.message, c.intent, c.expected, c.history, c.attached) for c in cases],
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def make_assistant(model: LanguageModel | None, home: Path, *, reader: bool = False) -> Assistant:
    """The assistant over the set's library; `home` gets the three home folders."""
    for name in HOME_FOLDERS:
        (home / name).mkdir(parents=True, exist_ok=True)
    return Assistant(
        model,
        templates=lambda: TEMPLATES,
        documents=lambda: DOCUMENTS,
        categories=lambda: CATEGORIES,
        home=home,
        projects=lambda: (),
        commands=lambda: COMMANDS,
        reader=reader,
    )


def run(
    cases: Sequence[Case],
    assistant: Assistant,
    home: Path,
    on_result: Callable[[Result], None] | None = None,
) -> list[Result]:
    results = []
    for case in cases:
        attached = [(name, home / "attached" / name) for name in case.attached]
        plan = assistant.plan(case.message, case.history, attached)
        result = judge(case, plan)
        results.append(result)
        if on_result is not None:
            on_result(result)
    return results


def judge(case: Case, plan: Plan) -> Result:
    got, wanted = plan.intent.value, SAME_AS.get(case.intent, case.intent)
    if wanted in FUTURE:
        did = "answered" if got == "ask" else f"did {got} instead"
        return Result(case, plan, "not_yet", did)
    if wanted == "ask":
        if got != "ask":
            return Result(case, plan, "false_action", got)
        # An answer handed over as a file ("... in a Word file"), or not.
        if "answer_as" in case.expected and case.expected["answer_as"] != plan.answer_as:
            why = f"answer_as {plan.answer_as!r}, wanted {case.expected['answer_as']!r}"
            return Result(case, plan, "wrong_detail", why)
        return Result(case, plan, "", got)
    if got == "ask":
        return Result(case, plan, "missed_action", "answered")
    if got != wanted:
        return Result(case, plan, "wrong_action", got)
    wrong = _wrong_details(case, plan)
    return Result(case, plan, "wrong_detail" if wrong else "", "; ".join(wrong))


def _wrong_details(case: Case, plan: Plan) -> list[str]:
    expected, wrong = case.expected, []
    if "template" in expected or "options" in expected:
        said = _template_said(expected, plan)
        if said:
            wrong.append(said)
    if case.intent == "write_document":
        brief = expected.get("brief") or ""
        if not _alike(brief, plan.brief):
            wrong.append(f"brief {plan.brief!r}, wanted {brief!r}")
    simple = {
        "category": plan.category,
        "format": plan.format,
        "scope": plan.scope,
        "move": plan.move,
        "setting": plan.setting,
        "value": plan.value,
        "screen": plan.screen,
        "document": plan.document_title,
        "folder": plan.folder.name if plan.folder else None,
        "file_format": plan.file_format,
        "answer_as": plan.answer_as,
    }
    for key, has in simple.items():
        if key in expected and expected[key] != has:
            wrong.append(f"{key} {has!r}, wanted {expected[key]!r}")
    if "query" in expected and not _covers(str(expected["query"] or ""), plan.query):
        wrong.append(f"query {plan.query!r}, wanted {expected['query']!r}")
    return wrong


def _template_said(expected: dict[str, Any], plan: Plan) -> str:
    wanted = expected.get("template")
    if isinstance(wanted, str) and wanted.startswith("@attached:"):
        name = wanted.removeprefix("@attached:")
        if plan.template_file is None or plan.template_file.name != name:
            return f"template {_shown(plan)}, wanted the file sent {name!r}"
        return ""
    if wanted:
        if plan.template_file is not None or plan.template_name != wanted:
            return f"template {_shown(plan)}, wanted {wanted!r}"
        return ""
    if plan.template_id is not None or plan.template_file is not None:
        return f"template {_shown(plan)}, wanted to be asked which"
    options = expected.get("options")
    if options and set(options) != set(plan.options):
        return f"offered {list(plan.options)}, wanted {list(options)}"
    return ""


def _shown(plan: Plan) -> str:
    if plan.template_file is not None:
        return f"the file {plan.template_file.name!r}"
    return repr(plan.template_name) if plan.template_name else "none"


def _plain(text: str) -> str:
    words = re.findall(r"[^\W_]+", text.casefold())
    while words and words[0] in ("a", "an", "the"):
        words.pop(0)
    return " ".join(words)


def _alike(wanted: str, got: str) -> bool:
    a, b = _plain(wanted), _plain(got)
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def _covers(wanted: str, got: str) -> bool:
    a, b = _plain(wanted), _plain(got)
    return set(a.split()) <= set(b.split()) or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


# --- the numbers ----------------------------------------------------------------------


def metrics(results: Sequence[Result]) -> dict[str, Any]:
    """The numbers a run is compared on. Rates are of the cases they can happen to."""
    supported = [r for r in results if r.case.intent not in FUTURE]
    answers = [r for r in supported if r.case.intent == "ask"]
    actions = [r for r in supported if r.case.intent != "ask"]
    count = Counter(r.problem for r in results)
    future = [r for r in results if r.case.intent in FUTURE]

    def rate(n: int, of: int) -> float:
        return round(n / of, 3) if of else 0.0

    return {
        "cases": len(results),
        "right": sum(r.ok for r in results),
        "accuracy": rate(sum(r.ok for r in supported), len(supported)),
        "intent_accuracy": rate(
            sum(
                r.plan.intent.value == SAME_AS.get(r.case.intent, r.case.intent) for r in supported
            ),
            len(supported),
        ),
        # The headline (Ali, 2026-11-04: "assess false positives with %"): the chat did
        # something nobody asked -- an action for a question, or the wrong action.
        "false_positive_rate": rate(count["false_action"] + count["wrong_action"], len(supported)),
        "false_action_rate": rate(count["false_action"], len(answers)),
        "wrong_action_rate": rate(count["wrong_action"], len(actions)),
        "missed_action_rate": rate(count["missed_action"], len(actions)),
        "wrong_detail_rate": rate(count["wrong_detail"], len(actions)),
        "wrong_action": count["wrong_action"],
        "wrong_detail": count["wrong_detail"],
        "traps": len([r for r in results if r.case.kind == "trap"]),
        "traps_right": sum(r.ok for r in results if r.case.kind == "trap"),
        "follow_ups": len([r for r in results if r.case.kind == "follow_up"]),
        "follow_ups_right": sum(r.ok for r in results if r.case.kind == "follow_up"),
        "not_yet": len(future),
        "not_yet_did_something_else": sum(r.why != "answered" for r in future),
    }


def per_intent(results: Sequence[Result]) -> dict[str, tuple[int, int]]:
    """For each intent the set expects: (right, cases)."""
    table: dict[str, list[int]] = {}
    for result in results:
        row = table.setdefault(result.case.intent, [0, 0])
        row[0] += result.ok
        row[1] += 1
    return {intent: (row[0], row[1]) for intent, row in sorted(table.items())}


def report(results: Sequence[Result], *, show: int = 400) -> str:
    """The run, for a person: the numbers, each intent, then every case read wrong."""
    numbers = metrics(results)
    lines = ["Requests understood", ""]
    lines += [f"  {key:28} {value}" for key, value in numbers.items()]
    lines += ["", "  intent                       right / cases"]
    for intent, (right, total) in per_intent(results).items():
        lines.append(f"  {intent:28} {right:4} / {total}")
    for problem in PROBLEMS:
        wrong = [r for r in results if r.problem == problem]
        if not wrong:
            continue
        lines += ["", f"{problem.replace('_', ' ')} ({len(wrong)})"]
        for result in wrong[:show]:
            case = result.case
            lines.append(
                f"  - {case.id}: {case.message!r}"
                f"\n      wanted {case.intent}, got {result.plan.intent.value}"
                + (f" -- {result.why}" if result.why else "")
            )
    return "\n".join(lines)


# --- the baseline ---------------------------------------------------------------------


def save_baseline(results: Sequence[Result], cases: Sequence[Case], path: Path = BASELINE) -> None:
    data = {
        "messages_digest": digest(cases),
        "metrics": metrics(results),
        "passing": sorted(r.case.id for r in results if r.ok),
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_baseline(path: Path = BASELINE) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def regressions(results: Sequence[Result], baseline: dict[str, Any]) -> list[Result]:
    """The cases that passed in the baseline and fail now."""
    passing = set(baseline.get("passing", ()))
    return [r for r in results if r.case.id in passing and not r.ok]
