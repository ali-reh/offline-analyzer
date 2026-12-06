"""The chat's assistant with the app's real chat model: requests said in other words,
in English and Arabic, which the rules cannot place, read into the right intent.

    pytest -m integration tests/integration/test_assistant_model.py -s

The model is the one the app chats with on this machine (chat.model, else
llm.ollama_model, with config/local.toml read). Another one:
OA_CHAT__MODEL=qwen3:14b pytest -m integration ...
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.config.settings import IGNORE_LOCAL_CONFIG, Settings
from offline_analyzer.core.ports import ChatMessage, LanguageModel
from offline_analyzer.llm.factory import build_language_model
from offline_analyzer.services.assistant import Assistant, Intent

pytestmark = pytest.mark.integration

TEMPLATES = [
    ("t-fyp", "FYP proposal", "Proposal"),
    ("t-cv", "CV (modern)", "CV"),
    ("t-cert", "Course certificate", "Certificate"),
    ("t-intern", "Internship report", "Report"),
]
DOCUMENTS = [
    ("d-board", "Board minutes March 2024"),
    ("d-lease", "Lease agreement - Sara Khalil"),
    ("d-loan", "Bank loan offer"),
]
CATEGORIES = ["Contract", "Invoice", "Report", "Letter"]


class Counting:
    """The model with its calls counted: every message here has to reach it."""

    def __init__(self, model: LanguageModel) -> None:
        self.model = model
        self.name = model.name
        self.calls = 0

    def chat(self, messages: Sequence[ChatMessage], **options: Any) -> str:
        self.calls += 1
        return self.model.chat(messages, **options)

    def complete(self, prompt: str, **options: Any) -> str:
        return self.model.complete(prompt, **options)

    def count_tokens(self, text: str) -> int:
        return self.model.count_tokens(text)


@pytest.fixture(scope="module")
def model() -> LanguageModel:
    # The machine's own config: the rest of the suite leaves local.toml out
    # (tests/conftest.py), and it is where this machine names its chat model.
    patch = pytest.MonkeyPatch()
    patch.delenv(IGNORE_LOCAL_CONFIG, raising=False)
    try:
        real = Settings()
    finally:
        patch.undo()
    name = real.chat.model or real.llm.ollama_model
    try:
        with urllib.request.urlopen(f"{real.llm.ollama_url}/api/tags", timeout=3) as reply:
            have = {m["name"] for m in json.loads(reply.read())["models"]}
    except OSError:
        have = set()
    if real.llm.backend != "ollama" or name not in have:
        pytest.skip(f"Ollama with {name} is not available")
    llm = real.llm.model_copy(update={"ollama_model": name})
    return build_language_model(real.model_copy(update={"llm": llm}))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    for name in ("Downloads", "Desktop", "Documents"):
        (tmp_path / name).mkdir()
    (tmp_path / "Desktop" / "report.docx").write_bytes(b"")
    return tmp_path


ORGANIZED: list[ChatMessage] = [
    {"role": "user", "content": "organize my documents by year"},
    {"role": "assistant", "content": "Done: 14 documents filed into 6 folders by year."},
]


@pytest.mark.parametrize(
    ("message", "history", "intent", "details"),
    [
        (
            "could you get the stuff in my downloads into the app?",
            [],
            Intent.IMPORT,
            {"folder": "Downloads"},
        ),
        (
            "I'd like each paper filed away in a folder for its year",
            [],
            Intent.ORGANIZE,
            {"move": False},
        ),
        (
            "please make everything easier on the eyes at night",
            [],
            Intent.SETTING,
            {"setting": "theme", "value": "dark"},
        ),
        # "could you hand me an empty copy of my certificate layout ..." and "can you get my
        # report.docx looking like our company's documents?" are read by the rules now
        # (2026-11-09): tests/unit/test_arabic_open_document.py.
        (
            "help me give every student on the class roster their own certificate",
            [],
            Intent.FILL_FROM_LIST,
            {"template_id": "t-cert"},
        ),
        (
            "could you hold on to my offer letter form so I can fill it in again next time?",
            [],
            Intent.ADD_TEMPLATE,
            {},
        ),
        (
            "ممكن أخلي البرنامج يظهر بالأسود؟",
            [],
            Intent.SETTING,
            {"setting": "theme", "value": "dark"},
        ),
        (
            "ممكن تجيب الملفات اللي على سطح المكتب لهون؟",
            [],
            Intent.IMPORT,
            {"folder": "Desktop"},
        ),
        ("بدي كل ملف يروح على مجلد سنته", [], Intent.ORGANIZE, {}),
        ("please return everything to where it was before", ORGANIZED, Intent.UNDO_ORGANIZE, {}),
        (
            "could you come up with a reusable layout for our meeting minutes?",
            [],
            Intent.DESIGN_TEMPLATE,
            {},
        ),
        # The rules know it is a document to fill, not which template: the model names it.
        ("املأ النموذج الخاص بمشروع تخرجي", [], Intent.WRITE_DOCUMENT, {"template_id": "t-fyp"}),
        (
            "write up the paperwork for my final year project",
            [],
            Intent.WRITE_DOCUMENT,
            {"template_id": "t-fyp"},
        ),
        (
            "take me to where all the people and companies are listed",
            [],
            Intent.OPEN_SCREEN,
            {"screen": "entities"},
        ),
        (
            "pull together everything I have that talks about the bank loan",
            [],
            Intent.SEARCH,
            {"query": "bank loan"},
        ),
        (
            "أبغى نسخة من كل بيانات المكتبة على شكل ملف إكسل",
            [],
            Intent.EXPORT,
            {"format": "csv", "with_text": True},
        ),
        ("could you go through the lease and tell me if pets are allowed", [], Intent.ASK, {}),
        ("ممكن تقرأ عقد الإيجار وتقول لي متى ينتهي", [], Intent.ASK, {}),
    ],
)
def test_a_request_in_other_words_is_read_by_the_model(
    model: LanguageModel,
    home: Path,
    message: str,
    history: list[ChatMessage],
    intent: Intent,
    details: dict[str, object],
) -> None:
    counting = Counting(model)
    assistant = Assistant(counting, lambda: TEMPLATES, lambda: DOCUMENTS, lambda: CATEGORIES, home)

    began = time.perf_counter()
    plan = assistant.plan(message, history)
    took = time.perf_counter() - began

    shown = {k: v for k, v in vars(plan).items() if k != "said" and v not in (None, "", ())}
    print(f"\n{model.name}: {message!r} -> {shown} ({counting.calls} call, {took:.1f} s)")
    assert counting.calls == 1  # the rules alone could not have read it
    assert plan.intent is intent
    for key, wanted in details.items():
        if key == "folder":
            assert plan.folder == home / str(wanted)
        elif key == "files":
            assert plan.files == (home / str(wanted),)
        elif key == "query":
            assert str(wanted) in plan.query.casefold()
        else:
            assert getattr(plan, key) == wanted, key
