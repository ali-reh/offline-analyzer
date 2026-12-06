"""The chat's assistant reads a message into a Plan: an answer from the documents, or
something to do with its details. Rules first, in English and Arabic; the model only
for a request the rules cannot place or a detail they cannot find, and never for a
question."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.core.ports import ChatMessage
from offline_analyzer.services.assistant import Assistant, Intent, Plan
from tests.fakes import FakeChatModel

TEMPLATES = [
    ("t-fyp", "FYP proposal", "Proposal"),
    ("t-cv-modern", "CV (modern)", "CV"),
    ("t-cv-classic", "CV (classic)", "CV"),
    ("t-cert", "Course certificate", "Certificate"),
    ("t-intern", "Internship report", "Report"),
]
ALL_TEMPLATES = tuple(name for _, name, _ in TEMPLATES)
CVS = ("CV (modern)", "CV (classic)")
DOCUMENTS = [
    ("d-board", "Board minutes March 2024"),
    ("d-lease", "Lease agreement - Sara Khalil"),
    ("d-loan", "Bank loan offer"),
    ("d-ar", "محضر اجتماع مجلس الإدارة"),
]
CATEGORIES = ["Contract", "Invoice", "Report", "Letter", "Needs review"]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    for name in ("Downloads", "Desktop", "Documents"):
        (tmp_path / name).mkdir()
    (tmp_path / "Desktop" / "report.docx").write_bytes(b"")
    return tmp_path


def make(
    home: Path,
    model: Any = None,
    *,
    templates: Sequence[tuple[str, str, str | None]] = TEMPLATES,
    categories: Sequence[str] = CATEGORIES,
) -> Assistant:
    return Assistant(model, lambda: templates, lambda: DOCUMENTS, lambda: categories, home)


def reply(**said: object) -> FakeChatModel:
    """A model whose structured reply is `said`, with every other field empty."""
    empty: dict[str, object] = {
        "intent": "ask",
        "template": "",
        "category": "",
        "format": "",
        "scope": "all",
        "with_text": True,
        "move": False,
        "folder": "",
        "document": "",
        "query": "",
        "description": "",
        "setting": "",
        "value": "",
        "screen": "",
    }
    return FakeChatModel(structured_reply=json.dumps({**empty, **said}, ensure_ascii=False))


class BrokenModel(FakeChatModel):
    """Every structured call fails, as a model that is not running does."""

    def chat(self, messages: Sequence[dict[str, str]], **options: Any) -> str:
        if options.get("json_schema") is not None:
            self.structured.append([dict(message) for message in messages])
            raise RuntimeError("the model is not running")
        return super().chat(messages, **options)


# --- every kind of message, by the rules alone ---------------------------------------------

QUESTIONS = [
    "what does the indemnity clause say?",
    "who signed the lease?",
    "how many contracts do I have?",
    "summarize the board minutes",
    "ما مدة عقد الإيجار؟",
    "what is the export policy?",
    "which organization signed?",
    "Can you summarize the board minutes?",
    "Tell me about the export controls",
    "Export policy: what does it say?",
    "write a summary of the lease",
    "write an email to the landlord",
    "show me the rent clause",
    "find the termination date in the lease",
    "show me my documents",
    "open questions in the minutes?",
    "hello",
    "Is there an import duty mentioned?",
    "I want to know the rent",
    "لخّص محضر الاجتماع",
    "هل يوجد بند عن التصدير في العقد؟",
    "how do I organize the appendix of the report?",
]

PHRASINGS: list[tuple[str, Intent, dict[str, object]]] = [
    *[(question, Intent.ASK, {}) for question in QUESTIONS],
    # Importing.
    ("import my downloads folder", Intent.IMPORT, {"folder": "Downloads"}),
    ("استورد مجلد التنزيلات", Intent.IMPORT, {"folder": "Downloads"}),
    ("add the files from my desktop", Intent.IMPORT, {"folder": "Desktop"}),
    ("import from my documents folder", Intent.IMPORT, {"folder": "Documents"}),
    ("please import some files", Intent.IMPORT, {"folder": None}),
    ("أضف الملفات من سطح المكتب", Intent.IMPORT, {"folder": "Desktop"}),
    # Exporting.
    (
        "export the contracts as csv",
        Intent.EXPORT,
        {"category": "Contract", "scope": "category", "format": "csv", "with_text": True},
    ),
    (
        "can you export the contracts without the full text?",
        Intent.EXPORT,
        {"category": "Contract", "scope": "category", "format": None, "with_text": False},
    ),
    (
        "please export the selected documents to jsonl",
        Intent.EXPORT,
        {"scope": "selected", "format": "jsonl"},
    ),
    (
        "export my search results as a database",
        Intent.EXPORT,
        {"scope": "results", "format": "sqlite"},
    ),
    (
        "I want to export everything as plain text",
        Intent.EXPORT,
        {"scope": "all", "format": "txt", "category": None},
    ),
    (
        "صدّر العقود كملف CSV",
        Intent.EXPORT,
        {"category": "Contract", "scope": "category", "format": "csv"},
    ),
    (
        "أريد تصدير الفواتير بدون النص",
        Intent.EXPORT,
        {"category": "Invoice", "scope": "category", "with_text": False},
    ),
    (
        "give me a spreadsheet of my invoices",
        Intent.EXPORT,
        {"category": "Invoice", "format": "csv"},
    ),
    ("export as json, no wait, csv", Intent.EXPORT, {"format": "csv"}),
    ("export", Intent.EXPORT, {"format": None, "scope": "all", "with_text": True}),
    # Organizing.
    ("please organize my documents by year", Intent.ORGANIZE, {"move": False}),
    (
        "organize the contracts and move them",
        Intent.ORGANIZE,
        {"category": "Contract", "move": True},
    ),
    ("نظّم المستندات حسب السنة", Intent.ORGANIZE, {"move": False}),
    ("انقل الملفات إلى مجلدات حسب التصنيف", Intent.ORGANIZE, {"move": True}),
    ("sort my files into folders by category", Intent.ORGANIZE, {"move": False}),
    ("organize everything, copy, don't move", Intent.ORGANIZE, {"move": False}),
    ("undo the organize", Intent.UNDO_ORGANIZE, {}),
    ("put the files back", Intent.UNDO_ORGANIZE, {}),
    ("تراجع عن التنظيم", Intent.UNDO_ORGANIZE, {}),
    # Writing from a template.
    ("write a project proposal", Intent.WRITE_DOCUMENT, {"template": "FYP proposal"}),
    ("fill the modern CV", Intent.WRITE_DOCUMENT, {"template": "CV (modern)"}),
    ("fill my CV", Intent.WRITE_DOCUMENT, {"template": None, "options": CVS}),
    ("اكتب مقترح مشروع", Intent.WRITE_DOCUMENT, {"template": "FYP proposal"}),
    ("I need a CV", Intent.WRITE_DOCUMENT, {"options": CVS}),
    ("اكتب سيرتي الذاتية", Intent.WRITE_DOCUMENT, {"options": CVS}),
    ("start a new document", Intent.WRITE_DOCUMENT, {"options": ALL_TEMPLATES}),
    # Designing, listing and extracting templates.
    (
        "make me a template for meeting minutes",
        Intent.DESIGN_TEMPLATE,
        {"description": "meeting minutes"},
    ),
    (
        "create a meeting minutes template for the board",
        Intent.DESIGN_TEMPLATE,
        {"description": "meeting minutes template for the board"},
    ),
    (
        "I need a template for leave requests",
        Intent.DESIGN_TEMPLATE,
        {"description": "leave requests"},
    ),
    ("اعمل لي قالبًا لمحضر اجتماع", Intent.DESIGN_TEMPLATE, {"description": "لمحضر اجتماع"}),
    ("design a new invoice template", Intent.DESIGN_TEMPLATE, {"description": "invoice template"}),
    ("what templates do I have?", Intent.LIST_TEMPLATES, {}),
    ("ما هي القوالب المتوفرة؟", Intent.LIST_TEMPLATES, {}),
    ("show me my templates", Intent.LIST_TEMPLATES, {}),
    ("is there a template for invoices?", Intent.LIST_TEMPLATES, {}),
    ("extract the CV template to send", Intent.EXTRACT_TEMPLATE, {"options": CVS}),
    (
        "export the certificate template",
        Intent.EXTRACT_TEMPLATE,
        {"template": "Course certificate"},
    ),
    ("استخرج قالب الشهادة", Intent.EXTRACT_TEMPLATE, {"template": "Course certificate"}),
    # Filling from a list.
    (
        "fill the certificate template from my list",
        Intent.FILL_FROM_LIST,
        {"template": "Course certificate"},
    ),
    (
        "make certificates for everyone in the list",
        Intent.FILL_FROM_LIST,
        {"template": "Course certificate"},
    ),
    ("عبّئ قالب الشهادة من القائمة", Intent.FILL_FROM_LIST, {"template": "Course certificate"}),
    (
        "send the certificate to every student on my spreadsheet",
        Intent.FILL_FROM_LIST,
        {"template": "Course certificate"},
    ),
    # Restyling.
    ("restyle report.docx in my house style", Intent.RESTYLE, {"files": ("Desktop/report.docx",)}),
    ("apply my house style to the report", Intent.RESTYLE, {"files": ()}),
    ("نسّق التقرير بأسلوبي", Intent.RESTYLE, {}),
    # Settings.
    ("switch to dark theme", Intent.SETTING, {"setting": "theme", "value": "dark"}),
    ("dark mode please", Intent.SETTING, {"setting": "theme", "value": "dark"}),
    ("make it light", Intent.SETTING, {"setting": "theme", "value": "light"}),
    ("use Arabic", Intent.SETTING, {"setting": "language", "value": "ar"}),
    ("change the language to English", Intent.SETTING, {"setting": "language", "value": "en"}),
    ("غيّر إلى الوضع الداكن", Intent.SETTING, {"setting": "theme", "value": "dark"}),
    ("حوّل الواجهة للعربية", Intent.SETTING, {"setting": "language", "value": "ar"}),
    ("استخدم الإنجليزية", Intent.SETTING, {"setting": "language", "value": "en"}),
    # Opening a document.
    (
        "open the board minutes",
        Intent.OPEN_DOCUMENT,
        {"document": "Board minutes March 2024", "query": "board minutes"},
    ),
    ("open the tax return", Intent.OPEN_DOCUMENT, {"document": None, "query": "tax return"}),
    (
        "افتح محضر اجتماع مجلس الإدارة",
        Intent.OPEN_DOCUMENT,
        {"document": "محضر اجتماع مجلس الإدارة"},
    ),
    ("show me the lease", Intent.OPEN_DOCUMENT, {"document": "Lease agreement - Sara Khalil"}),
    # Searching.
    ("find documents about rent", Intent.SEARCH, {"query": "rent"}),
    ("search for invoices from 2023", Intent.SEARCH, {"query": "invoices from 2023"}),
    ("ابحث عن مستندات عن الإيجار", Intent.SEARCH, {"query": "الإيجار"}),
    ("look for anything mentioning Acme Corp", Intent.SEARCH, {"query": "Acme Corp"}),
    # Screens.
    ("search", Intent.OPEN_SCREEN, {"screen": "search"}),
    ("show me the entities", Intent.OPEN_SCREEN, {"screen": "entities"}),
    ("open settings", Intent.OPEN_SCREEN, {"screen": "settings"}),
    ("go to the import screen", Intent.OPEN_SCREEN, {"screen": "import"}),
    ("افتح الإعدادات", Intent.OPEN_SCREEN, {"screen": "settings"}),
    ("take me to the overview", Intent.OPEN_SCREEN, {"screen": "overview"}),
]


def check(plan: Plan, home: Path, details: dict[str, object]) -> None:
    """`details` as the test writes them: template and document by name, folder and
    files relative to `home`."""
    for key, wanted in details.items():
        if key == "template":
            assert plan.template_name == wanted, key
            ids = {name: template_id for template_id, name, _ in TEMPLATES}
            assert plan.template_id == (ids[str(wanted)] if wanted else None), key
        elif key == "document":
            assert plan.document_title == wanted, key
            ids = {title: document_id for document_id, title in DOCUMENTS}
            assert plan.document_id == (ids[str(wanted)] if wanted else None), key
        elif key == "folder":
            assert plan.folder == (home / str(wanted) if wanted else None), key
        elif key == "files":
            assert isinstance(wanted, tuple)
            assert plan.files == tuple(home / str(name) for name in wanted), key
        else:
            assert getattr(plan, key) == wanted, key


@pytest.mark.parametrize(("message", "intent", "details"), PHRASINGS)
def test_a_message_is_read_into_its_intent_and_details(
    home: Path, message: str, intent: Intent, details: dict[str, object]
) -> None:
    plan = make(home).plan(message)

    assert plan.intent is intent
    assert plan.said == message
    check(plan, home, details)


@pytest.mark.parametrize("question", QUESTIONS)
def test_a_question_is_answered_without_asking_the_model(home: Path, question: str) -> None:
    model = reply(intent="export")

    plan = make(home, model).plan(question)

    assert plan.intent is Intent.ASK
    assert model.structured == []


@pytest.mark.parametrize(
    "message",
    [
        "export the contracts as csv",
        "write a project proposal",
        "fill my CV",
        "open settings",
        "find documents about rent",
        "switch to dark theme",
        "استورد مجلد التنزيلات",
        "make me a template for meeting minutes",
    ],
)
def test_a_clear_command_is_read_without_the_model(home: Path, message: str) -> None:
    model = reply(intent="ask")

    plan = make(home, model).plan(message)

    assert plan.intent is not Intent.ASK
    assert model.structured == []


# --- templates ------------------------------------------------------------------------------


def test_one_matching_template_is_chosen_several_are_offered_none_offers_all(home: Path) -> None:
    assistant = make(home)

    one = assistant.plan("write my internship report")
    several = assistant.plan("write a CV")
    none = assistant.plan("write a document")

    assert (one.template_id, one.template_name, one.options) == (
        "t-intern",
        "Internship report",
        (),
    )
    assert (several.template_id, several.options) == (None, CVS)
    assert (none.template_id, none.options) == (None, ALL_TEMPLATES)


def test_a_template_is_matched_by_its_category_and_in_arabic(home: Path) -> None:
    assistant = make(home)

    assert assistant.plan("fill in a certificate").template_id == "t-cert"
    assert assistant.plan("املأ الشهادة").template_id == "t-cert"


def test_without_templates_there_is_nothing_to_offer(home: Path) -> None:
    plan = make(home, templates=[]).plan("write a project proposal")

    assert (plan.intent, plan.template_id, plan.options) == (Intent.WRITE_DOCUMENT, None, ())


# Ali's chat (2026-11-04): a template sent, read, then "fill it ..." offered two other
# templates, and "fill the tempalte inmternship report" started the Arabic report.
ALIS_TEMPLATES = [
    ("t-cpp", "C++ Project Template", None),
    ("t-java", "Java Project Proposal", None),
    ("t-ar", "تقرير عن التنوع السكاني في لبنان", None),
]
SENT = ("Template_InternshipReport_2026.docx", Path("sent/Template_InternshipReport_2026.docx"))
READ_IT: list[ChatMessage] = [
    {"role": "user", "content": "read this template please"},
    {"role": "assistant", "content": "This document is a template for an Internship Report."},
]


@pytest.mark.parametrize(
    ("message", "brief"),
    [
        (
            "can you fill it with a mobile app project about a gym",
            "a mobile app project about a gym",
        ),
        ("fill the tempalte inmternship report", ""),
        ("fill the template for the internship report", ""),
        ("fill it in for me", ""),
        ("fill it with my details", ""),
        ("fill it with my name and email", ""),
        ("املأه عن تطبيق جوال لنادي رياضي", "تطبيق جوال لنادي رياضي"),
        # Several steps (Ali, later the same day): what is made is what to write about,
        # the template is the one filled, sending it back is the download.
        (
            "make a mobile app for gym and fill this tempalte and resend to me to download it \\",
            "a mobile app for gym",
        ),
        (
            "fill this template with a booking app for my gym and send it back to me",
            "a booking app for my gym",
        ),
        ("write a report about my gym app using this template", "my gym app"),
        (
            "make a mobile app project for gym and fill this template",
            "a mobile app project for gym",
        ),
        ("write about a gym app and use the attached file", "a gym app"),
        ("اعمل تطبيق جوال لنادي رياضي واملأ هذا القالب وأرسله لي", "تطبيق جوال لنادي رياضي"),
    ],
)
def test_the_file_sent_to_the_chat_is_the_template_it_means(
    home: Path, message: str, brief: str
) -> None:
    plan = make(home, templates=ALIS_TEMPLATES).plan(message, READ_IT, [SENT])

    assert (plan.intent, plan.template_id, plan.options) == (Intent.WRITE_DOCUMENT, None, ())
    assert (plan.template_name, plan.template_file, plan.brief) == (SENT[0], SENT[1], brief)


def test_a_template_named_better_than_the_sent_file_is_still_chosen(home: Path) -> None:
    plan = make(home, templates=ALIS_TEMPLATES).plan("write the java proposal", READ_IT, [SENT])

    assert (plan.template_id, plan.template_file) == ("t-java", None)


def test_it_is_the_template_named_last_when_no_file_was_sent(home: Path) -> None:
    history: list[ChatMessage] = [
        {"role": "user", "content": "write my CV"},
        {"role": "assistant", "content": "Shall I start a CV (modern)?"},
    ]

    plan = make(home).plan("fill it with my time at the bank", history)

    assert (plan.template_id, plan.brief) == ("t-cv-modern", "my time at the bank")


@pytest.mark.parametrize(
    ("message", "template", "brief"),
    [
        ("fill the internshp report", "t-intern", ""),
        ("write the FYP proposal about a solar farm", "t-fyp", "a solar farm"),
        ("write a proposal for the FYP", "t-fyp", ""),
        ("write a better proposal", "t-fyp", ""),
        (
            "fill the modern CV with my time at the bank and email it to me",
            "t-cv-modern",
            "my time at the bank",
        ),
    ],
)
def test_a_mistyped_name_and_what_to_write_about(
    home: Path, message: str, template: str, brief: str
) -> None:
    plan = make(home).plan(message)

    assert (plan.template_id, plan.brief) == (template, brief)


# --- folders and files ----------------------------------------------------------------------


def test_a_typed_path_is_the_folder_spaces_and_all(home: Path) -> None:
    scans = home / "My Scans"
    scans.mkdir()

    plan = make(home).plan(f"import {scans} please")

    assert (plan.intent, plan.folder) == (Intent.IMPORT, scans)


def test_a_folder_that_is_not_on_disk_is_not_given(home: Path, tmp_path: Path) -> None:
    (home / "Downloads").rmdir()
    assistant = make(home)

    assert assistant.plan("import my downloads").folder is None
    assert assistant.plan(f"import {tmp_path / 'nowhere'}").folder is None


def test_a_file_typed_with_its_folder_is_given(home: Path) -> None:
    memo = home / "Documents" / "board memo.docx"
    memo.write_bytes(b"")

    plan = make(home).plan(f"restyle {memo} in our house style")

    assert (plan.intent, plan.files) == (Intent.RESTYLE, (memo,))


def test_files_and_a_folder_can_be_imported_together(home: Path) -> None:
    lease = home / "Desktop" / "lease.pdf"
    lease.write_bytes(b"")

    plan = make(home).plan(f"import {lease} and {home / 'Downloads'}")

    assert (plan.folder, plan.files) == (home / "Downloads", (lease,))


# --- follow-ups and undo ----------------------------------------------------------------------


def said(*turns: str) -> list[ChatMessage]:
    """A conversation: the user first, then the assistant, by turns."""
    return [
        {"role": "user" if n % 2 == 0 else "assistant", "content": text}
        for n, text in enumerate(turns)
    ]


def test_a_short_follow_up_completes_the_request_before_it(home: Path) -> None:
    assistant = make(home)
    history = said("export the contracts", "Which format would you like?")

    plan = assistant.plan("as jsonl", history)

    assert (plan.intent, plan.category, plan.format, plan.said) == (
        Intent.EXPORT,
        "Contract",
        "jsonl",
        "as jsonl",
    )


def test_a_follow_up_can_choose_between_the_offered_templates(home: Path) -> None:
    plan = make(home).plan("the modern one", said("fill my CV", "Which one: CV (modern)?"))

    assert (plan.intent, plan.template_id) == (Intent.WRITE_DOCUMENT, "t-cv-modern")


@pytest.mark.parametrize("message", ["thanks", "great", "and what does it say about rent?"])
def test_a_reply_that_adds_nothing_is_not_the_request_again(home: Path, message: str) -> None:
    model = reply(intent="export")

    plan = make(home, model).plan(message, said("export the contracts as csv", "Done."))

    assert plan.intent is Intent.ASK
    assert model.structured == []


def test_undo_that_just_after_organizing_undoes_it(home: Path) -> None:
    history = said("organize my documents by year", "Filed 12 documents into 5 folders.")

    assert make(home).plan("undo that", history).intent is Intent.UNDO_ORGANIZE
    assert make(home).plan("تراجع", history).intent is Intent.UNDO_ORGANIZE
    assert make(home).plan("undo that").intent is Intent.ASK  # nothing to undo, no model


# --- the model --------------------------------------------------------------------------------


def test_the_model_reads_a_request_the_rules_cannot_place(home: Path) -> None:
    model = reply(intent="import", folder="downloads")
    message = "could you get the stuff in my downloads into the app?"

    plan = make(home, model).plan(message, said("hi", "Hello! How can I help?"))

    assert (plan.intent, plan.folder, plan.said) == (Intent.IMPORT, home / "Downloads", message)
    assert len(model.structured) == 1
    prompt = model.structured[0][-1]["content"]
    assert message in prompt
    assert "- FYP proposal (Proposal)" in prompt
    assert "Contract, Invoice" in prompt
    assert "assistant: Hello! How can I help?" in prompt


def test_without_a_model_such_a_request_goes_to_the_chat(home: Path) -> None:
    plan = make(home).plan("could you get the stuff in my downloads into the app?")

    assert plan.intent is Intent.ASK


#: A request the rules cannot place, so the model is asked.
VAGUE = "please sort out that thing we talked about"
#: What "that thing" was: an action the model reads only holds up when the message or
#: the conversation says something of it (_plausible).
TALKED: list[ChatMessage] = [
    {
        "role": "user",
        "content": "later I want to export the data, switch the app to arabic and go dark",
    },
    {"role": "assistant", "content": "Sure, tell me when."},
]


@pytest.mark.parametrize(
    ("message", "said_by_model", "intent", "details"),
    [
        (
            VAGUE,
            {"intent": "export", "category": "Recipes", "format": "xlsx", "scope": "category"},
            Intent.EXPORT,
            {"category": None, "format": None, "scope": "all"},
        ),
        (
            "please sort out the invoices thing, only what matters",
            {"intent": "export", "format": "jsonl", "with_text": False},
            Intent.EXPORT,
            {"category": "Invoice", "format": "jsonl", "scope": "category", "with_text": False},
        ),
        # Nothing in the message leaves anything out: the text stays in.
        (VAGUE, {"intent": "export", "with_text": False}, Intent.EXPORT, {"with_text": True}),
        (
            VAGUE,
            {"intent": "write_document", "template": "No such template"},
            Intent.WRITE_DOCUMENT,
            {"template": None, "options": ALL_TEMPLATES},
        ),
        (
            VAGUE,
            {"intent": "fill_from_list", "template": "Course certificate"},
            Intent.FILL_FROM_LIST,
            {"template": "Course certificate"},
        ),
        (VAGUE, {"intent": "import", "folder": "Z:\\nowhere"}, Intent.IMPORT, {"folder": None}),
        (VAGUE, {"intent": "import", "folder": "desktop"}, Intent.IMPORT, {"folder": "Desktop"}),
        (
            VAGUE,
            {"intent": "setting", "setting": "theme", "value": "ar"},
            Intent.SETTING,
            {"setting": None, "value": None},
        ),
        (
            "please sort out the Arabic thing",
            {"intent": "setting", "setting": "language", "value": "ar"},
            Intent.SETTING,
            {"setting": "language", "value": "ar"},
        ),
        # A language the message never named.
        (
            VAGUE,
            {"intent": "setting", "setting": "language", "value": "ar"},
            Intent.SETTING,
            {"setting": None, "value": None},
        ),
        (VAGUE, {"intent": "open_screen", "screen": ""}, Intent.ASK, {}),
        (
            VAGUE,
            {"intent": "open_screen", "screen": "entities"},
            Intent.OPEN_SCREEN,
            {"screen": "entities"},
        ),
        (
            VAGUE,
            {"intent": "open_document", "document": "the loan offer"},
            Intent.OPEN_DOCUMENT,
            {"document": "Bank loan offer"},
        ),
        (
            "please sort out the bank loan thing",
            {"intent": "search", "query": "bank loan"},
            Intent.SEARCH,
            {"query": "bank loan"},
        ),
        # A query in other words than the message's: the message is searched for.
        (VAGUE, {"intent": "search", "query": "tax"}, Intent.SEARCH, {"query": VAGUE}),
        (
            "please sort it out, and don't keep the old copies",
            {"intent": "organize", "move": True},
            Intent.ORGANIZE,
            {"move": True},
        ),
        # Nothing in the message says move: copied, the default.
        (VAGUE, {"intent": "organize", "move": True}, Intent.ORGANIZE, {"move": False}),
        (
            "please sort out a layout for job offers",
            {"intent": "design_template", "description": "job offers"},
            Intent.DESIGN_TEMPLATE,
            {"description": "job offers"},
        ),
        # A description in other words than the message's (a prompt example's).
        (
            VAGUE,
            {"intent": "design_template", "description": "محاضر الاجتماعات"},
            Intent.DESIGN_TEMPLATE,
            {"description": VAGUE},
        ),
    ],
)
def test_what_the_model_says_is_checked(
    home: Path,
    message: str,
    said_by_model: dict[str, object],
    intent: Intent,
    details: dict[str, object],
) -> None:
    model = reply(**said_by_model)

    plan = make(home, model).plan(message, TALKED)

    assert len(model.structured) == 1
    assert plan.intent is intent
    check(plan, home, details)


@pytest.mark.parametrize(
    "model",
    [
        BrokenModel(),
        FakeChatModel(structured_reply="this is not JSON"),
        FakeChatModel(structured_reply='["import"]'),
        FakeChatModel(structured_reply='{"intent": "dance"}'),
    ],
    ids=["raises", "not-json", "not-an-object", "unknown-intent"],
)
def test_when_the_model_fails_the_request_goes_to_the_chat(
    home: Path, model: FakeChatModel
) -> None:
    plan = make(home, model).plan("could you get the stuff in my downloads into the app?")

    assert len(model.structured) == 1
    assert plan.intent is Intent.ASK


def test_the_model_names_a_template_the_rules_could_not(home: Path) -> None:
    model = reply(intent="write_document", template="FYP proposal")

    plan = make(home, model).plan("fill in the form for my graduation")

    assert (plan.intent, plan.template_id, plan.template_name) == (
        Intent.WRITE_DOCUMENT,
        "t-fyp",
        "FYP proposal",
    )
    assert len(model.structured) == 1


def test_when_the_model_cannot_name_the_template_all_are_offered(home: Path) -> None:
    for model in (BrokenModel(), reply(intent="write_document", template="")):
        plan = make(home, model).plan("fill in the form for my graduation")

        assert (plan.intent, plan.template_id, plan.options) == (
            Intent.WRITE_DOCUMENT,
            None,
            ALL_TEMPLATES,
        )


def test_between_matching_templates_the_person_chooses_not_the_model(home: Path) -> None:
    model = reply(intent="write_document", template="CV (classic)")

    plan = make(home, model).plan("fill my CV")

    assert (plan.template_id, plan.options) == (None, CVS)
    assert model.structured == []


def test_the_model_names_a_category_said_in_other_words(home: Path) -> None:
    model = reply(intent="export", category="Contract")

    plan = make(home, model).plan("export the leases as csv")

    assert (plan.intent, plan.category, plan.scope, plan.format) == (
        Intent.EXPORT,
        "Contract",
        "category",
        "csv",
    )


def test_the_model_keeps_to_its_detail_when_asked_for_one(home: Path) -> None:
    """Asked which category, a reply that also says "move" and another intent changes
    nothing else: the rules' reading stands."""
    model = reply(intent="import", category="Contract", move=True, with_text=False)

    plan = make(home, model).plan("organize the leases")

    assert (plan.intent, plan.category, plan.move) == (Intent.ORGANIZE, "Contract", False)


def test_a_bare_undo_with_nothing_before_it_is_the_models_to_read(home: Path) -> None:
    model = reply(intent="undo_organize")

    plan = make(home, model).plan("undo")

    assert plan.intent is Intent.UNDO_ORGANIZE
    assert len(model.structured) == 1


# --- the menus' own words, templates added, documents started (2026-11 e2e) -------------


@pytest.mark.parametrize(
    ("message", "screen"),
    [
        ("Open People & places", "entities"),
        ("Open Settings & health", "settings"),
        ("Open house style", "house_style"),
        ("Open my saved details", "saved_details"),
        ("Show the documents that need review", "needs_review"),
        ("Open Template library", "templates"),
        ("Go to library overview", "overview"),
    ],
)
def test_a_screen_is_known_by_its_menu_name(home: Path, message: str, screen: str) -> None:
    plan = make(home).plan(message)
    assert (plan.intent, plan.screen) == (Intent.OPEN_SCREEN, screen)


@pytest.mark.parametrize(
    "message",
    [
        "Import a template",
        "Add a template",
        "add my CV as a template",
        "turn my offer letter into a template",
        "save this form as a template",
        "I'd like my company's quote form to become one of my templates",
        "احفظ هذا الملف كقالب",
    ],
)
def test_adding_a_template_is_not_an_import(home: Path, message: str) -> None:
    assert make(home).plan(message).intent is Intent.ADD_TEMPLATE


def test_a_document_started_from_a_template_is_opened_by_name(home: Path) -> None:
    assistant = Assistant(
        None, lambda: [], lambda: DOCUMENTS, lambda: [], home, projects=lambda: [("p1", "My CV")]
    )
    plan = assistant.plan("Open my CV")
    assert (plan.intent, plan.project_id, plan.document_title) == (
        Intent.OPEN_DOCUMENT,
        "p1",
        "My CV",
    )
    assert plan.document_id is None


def test_files_from_a_folder_called_templates_are_an_import(home: Path) -> None:
    assert make(home).plan("Import files from the templates folder").intent is Intent.IMPORT


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("export the CV template", Intent.EXTRACT_TEMPLATE),
        ("make me a template for meeting minutes", Intent.DESIGN_TEMPLATE),
        ("which templates do I have?", Intent.LIST_TEMPLATES),
    ],
)
def test_other_template_requests_are_not_adding_one(
    home: Path, message: str, intent: Intent
) -> None:
    assert make(home).plan(message).intent is intent


# --- a file handed back in the chat -------------------------------------------------------

PROJECTS = [("p-intern", "Template_InternshipReport_2026"), ("p-cv", "My CV")]
WROTE: list[ChatMessage] = [
    {"role": "user", "content": "make a mobile app for gym and fill this template"},
    {
        "role": "assistant",
        "content": "Shall I write a first draft from Template_InternshipReport_2026.docx about "
        "a mobile app for gym?",
    },
]


def sender(home: Path) -> Assistant:
    return Assistant(
        None,
        lambda: TEMPLATES,
        lambda: DOCUMENTS,
        lambda: CATEGORIES,
        home,
        projects=lambda: PROJECTS,
    )


@pytest.mark.parametrize(
    ("message", "history", "document", "project", "file_format"),
    [
        ("send me the lease", [], "d-lease", None, None),
        ("send me the lease as pdf", [], "d-lease", None, "pdf"),
        ("can you send me a copy of the lease agreement in word", [], "d-lease", None, "docx"),
        ("download the bank loan offer", [], "d-loan", None, None),
        ("attach the board minutes here", [], "d-board", None, None),
        ("give me my CV as a PDF", [], None, "p-cv", "pdf"),
        ("resend it to me", WROTE, None, "p-intern", None),
        ("send it to me so i can download it", WROTE, None, "p-intern", None),
        ("give me the filled one", WROTE, None, "p-intern", None),
        # Another format, said as converting.
        ("convert the lease to pdf", [], "d-lease", None, "pdf"),
        ("make a pdf of the board minutes", [], "d-board", None, "pdf"),
        ("export the bank loan offer as pdf", [], "d-loan", None, "pdf"),
        ("save my CV as word", [], None, "p-cv", "docx"),
    ],
)
def test_a_document_is_sent_back_as_a_file(
    home: Path,
    message: str,
    history: list[ChatMessage],
    document: str | None,
    project: str | None,
    file_format: str | None,
) -> None:
    plan = sender(home).plan(message, history)

    assert plan.intent is Intent.SEND_FILE
    assert (plan.document_id, plan.project_id, plan.file_format) == (document, project, file_format)


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("give me a summary of the lease", Intent.ASK),
        ("who sent the bank loan offer?", Intent.ASK),
        ("download everything as csv", Intent.EXPORT),
        ("export the contracts as csv", Intent.EXPORT),
        ("convert to dark mode", Intent.SETTING),
        ("what does the lease say about pdf copies?", Intent.ASK),
        ("send it to me", Intent.ASK),  # nothing named, nothing before it
    ],
)
def test_what_only_sounds_like_sending_a_file(home: Path, message: str, intent: Intent) -> None:
    assert sender(home).plan(message).intent is intent


def test_a_new_one_asked_for_is_not_a_file_to_send(home: Path) -> None:
    assert sender(home).plan("give me a CV").intent is not Intent.SEND_FILE


# --- one document rewritten into a clean structure ---------------------------------------


@pytest.mark.parametrize(
    ("message", "document", "level"),
    [
        ("reorganize the lease into clear numbered sections", "d-lease", "sections"),
        ("clean up the board minutes", "d-board", "tidy"),
        ("rewrite the lease with numbered clauses", "d-lease", "sections"),
        ("can you restructure the board minutes so they are easier to read", "d-board", "tidy"),
        ("format the bank loan offer nicely", "d-loan", "tidy"),
        ("أعد صياغة محضر اجتماع مجلس الإدارة", "d-ar", "tidy"),
    ],
)
def test_one_document_is_rewritten_into_a_clean_structure(
    home: Path, message: str, document: str, level: str
) -> None:
    plan = make(home).plan(message)

    assert (plan.intent, plan.document_id, plan.level) == (
        Intent.REWRITE_DOCUMENT,
        document,
        level,
    )


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("organize my documents by year", Intent.ORGANIZE),
        ("reorganize my files", Intent.ORGANIZE),
        ("organize the contracts", Intent.ORGANIZE),
        ("clean up my library", Intent.ORGANIZE),
        ("how do I rewrite the lease?", Intent.ASK),
    ],
)
def test_several_documents_are_organized_not_rewritten(
    home: Path, message: str, intent: Intent
) -> None:
    assert make(home).plan(message).intent is intent


# --- making a new document ---------------------------------------------------------------

NOTES = (
    ": revenue $14.2M (+22%), Beirut 6.0 and North 1.9 ($M), 38 trucks, on-time 96.4%, "
    "three new hubs in Tripoli, Zahle and Saida for $4.6M, payback 31 months, risks: fuel, "
    "hiring 64 people, the Saida lease, currency. The board meets on 10 March."
)


@pytest.mark.parametrize(
    ("message", "made_as"),
    [
        ("make a 10-slide presentation about the gym app launch", "pptx"),
        ("I need a pitch deck for our investors", "pptx"),
        ("prepare slides for the board on our Q3 results", "pptx"),
        ("can you make a presentation on our 2025 results?", "pptx"),
        ("اعمللي عرض تقديمي عن المشروع", "pptx"),
        ("write a report about our 2025 results" + NOTES, "docx"),
        ("make a one-page PDF fact sheet for donors" + NOTES, "pdf"),
    ],
)
def test_a_new_document_is_made_from_what_the_message_says(
    home: Path, message: str, made_as: str
) -> None:
    plan = make(home).plan(message)

    assert plan.intent is Intent.MAKE_DOCUMENT
    assert plan.make_format == made_as
    assert plan.brief == message


@pytest.mark.parametrize(
    "message",
    [
        "turn the kickoff slides into a proper project plan document",
        "show me the kickoff slides",
        "make me a template for meeting minutes",
        "write a report about Q3 sales",  # no notes: a template's report, or a question
        "what's the main theme of the kickoff presentation?",
    ],
)
def test_existing_documents_templates_and_short_requests_are_not_made_anew(
    home: Path, message: str
) -> None:
    assert make(home).plan(message).intent is not Intent.MAKE_DOCUMENT


# --- reading documents together ------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "topic"),
    [
        ("how do my Cedar Logistics documents relate?", "cedar logistics"),
        ("check the GymBuddy files for contradictions", "gymbuddy"),
        ("what do the Atlas Markets reports have in common?", "atlas markets"),
        ("analyse the documents about the Zahle hub and show the correlation", "zahle hub"),
    ],
)
def test_a_set_of_documents_is_read_together(home: Path, message: str, topic: str) -> None:
    plan = make(home).plan(message)

    assert plan.intent is Intent.CORRELATE
    assert plan.query.lower() == topic


@pytest.mark.parametrize(
    "message",
    [
        "how does the lease relate to Rami's contract?",
        "which documents mention Sara Khalil?",
        "compare the termination terms in Rami's contract and the lease",
    ],
)
def test_one_documents_content_is_not_a_reading_together(home: Path, message: str) -> None:
    assert make(home).plan(message).intent is not Intent.CORRELATE
