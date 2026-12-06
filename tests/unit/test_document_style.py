"""Styled or plain, asked before a document is made (Ali, 2026-11-05: "before creating
any document the model should ask the user ... keep normal styling, just ask if the
model should style or keep it unstyled before starting")."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from docx import Document as DocxDocument

from offline_analyzer.authoring.spec import Block, DocumentSpec
from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.evaluation import requests as evaluation
from offline_analyzer.services.assistant import Intent, style_said
from offline_analyzer.services.document_maker import Made
from offline_analyzer.services.file_delivery import FileDelivery, kept_style

QUESTION = (
    "Should I style it, or keep it plain? Styled gets a designed layout; plain keeps "
    "Word's own simple look."
)
ASKED = "create a word document greeting someone named ali"


@pytest.fixture
def assistant(tmp_path: Path):  # type: ignore[no-untyped-def]
    return evaluation.make_assistant(None, tmp_path)


def _after_question(assistant, message: str, current: str | None = None):  # type: ignore[no-untyped-def]
    history = [{"role": "user", "content": ASKED}, {"role": "assistant", "content": QUESTION}]
    return assistant.plan(message, history, current=current)


@pytest.mark.parametrize(
    ("said", "style"),
    [
        ("create a plain word document about our trip", "plain"),
        ("write a cover letter in my house style", "house"),
        ("make a styled presentation about solar energy", "styled"),
        ("create an unstyled report on the move", "plain"),
        ("create a word document greeting someone named ali", None),  # not said: asked
    ],
)
def test_the_look_said_in_the_request(assistant, said: str, style: str | None) -> None:  # type: ignore[no-untyped-def]
    assert assistant.plan(said).style == style
    assert style_said(said) == style


@pytest.mark.parametrize(
    ("answer", "style"),
    [
        ("Plain, no styling", "plain"),
        ("Styled", "styled"),
        ("In my house style", "house"),
        ("yes", "styled"),
        ("keep it simple", "plain"),
    ],
)
def test_the_answer_makes_the_document_asked_for(assistant, answer: str, style: str) -> None:  # type: ignore[no-untyped-def]
    plan = _after_question(assistant, answer)

    assert (plan.intent, plan.style, plan.make_format) == (Intent.MAKE_DOCUMENT, style, "docx")
    assert plan.brief.startswith(ASKED)


def test_a_look_described_goes_with_the_request(assistant) -> None:  # type: ignore[no-untyped-def]
    plan = _after_question(assistant, "blue and modern please")

    assert plan.style == "styled"
    assert plan.brief == f"{ASKED}\n\nHow it should look: blue and modern please"


def test_the_answer_is_for_the_new_document_not_the_open_one(assistant) -> None:  # type: ignore[no-untyped-def]
    plan = _after_question(assistant, "plain", current="Greeting.docx")

    assert plan.intent is Intent.MAKE_DOCUMENT and plan.style == "plain"


def test_something_else_said_is_read_as_it_is(assistant) -> None:  # type: ignore[no-untyped-def]
    assert _after_question(assistant, "what does the lease say about rent?").intent is Intent.ASK


# --- drawn in the look chosen -----------------------------------------------------------

SPEC = DocumentSpec(
    format="docx",
    kind="letter",
    title="Hello, Ali!",
    blocks=[
        Block(type="heading", text="Warm greetings", level=1),
        Block(type="paragraph", text="I hope this note finds you well."),
    ],
)


class _Maker:
    """The model's writing, stood in for: the same document every time."""

    def __init__(self) -> None:
        self.revised: list[str] = []

    def make(self, brief: str, *, format: str, skill: str | None = None) -> Made:
        return Made(SPEC.model_copy(update={"format": format}))

    def revise(self, spec: DocumentSpec, request: str) -> Made:
        self.revised.append(request)
        return Made(spec)


@pytest.fixture
def app(settings: Settings) -> Container:
    return build_container(settings)


def _delivery(app: Container, styled: list[Path] | None = None) -> FileDelivery:
    return FileDelivery(
        app.documents,
        None,
        None,
        maker=_Maker(),  # type: ignore[arg-type]
        styler=(lambda path: styled.append(path)) if styled is not None else None,
    )


def _themed(path: Path) -> bool:
    """Whether a Word file carries the design engine's colours on its text."""
    word = DocxDocument(str(path))
    return any(
        run.font.color is not None and run.font.color.rgb is not None
        for paragraph in word.paragraphs
        for run in paragraph.runs
    )


def test_plain_is_words_in_words_own_look(app: Container, tmp_path: Path) -> None:
    made = _delivery(app).make(ASKED, tmp_path, "docx", style="plain")

    texts = [p.text for p in DocxDocument(str(made.path)).paragraphs if p.text.strip()]
    assert "Warm greetings" in texts and "I hope this note finds you well." in texts
    assert not _themed(made.path)
    assert kept_style(made.path) == "plain"


def test_styled_is_the_design_engines(app: Container, tmp_path: Path) -> None:
    made = _delivery(app).make(ASKED, tmp_path, "docx", style="styled")

    assert _themed(made.path) and kept_style(made.path) == "styled"


def test_house_style_is_put_on_the_word_file(app: Container, tmp_path: Path) -> None:
    styled: list[Path] = []
    made = _delivery(app, styled).make(ASKED, tmp_path, "docx", style="house")

    assert styled == [made.path] and kept_style(made.path) == "house"


def test_a_change_keeps_the_look_unless_it_asks_for_another(app: Container, tmp_path: Path) -> None:
    delivery = _delivery(app)
    first = delivery.make(ASKED, tmp_path, "docx", style="plain")

    second = delivery.revise(first.path, "add a line about the weekend", tmp_path)
    assert second.path == first.path  # changed in place (Task 28)
    assert kept_style(second.path) == "plain" and not _themed(second.path)

    third = delivery.revise(second.path, "make it styled with blue headings", tmp_path)
    assert third.path == first.path and kept_style(third.path) == "styled"


def test_the_look_is_kept_beside_the_spec() -> None:
    folder = Path(tempfile.mkdtemp())
    assert kept_style(folder / "never made.docx") == "styled"  # nothing kept: the usual


# --- restyled on request: the open document, one from Artifacts, a file ----------------


def _forced(app: Container, styled: list[Path]) -> FileDelivery:
    return FileDelivery(
        app.documents,
        None,
        None,
        maker=_Maker(),  # type: ignore[arg-type]
        house_styler=styled.append,
    )


def test_a_made_document_is_restyled_in_place(app: Container, tmp_path: Path) -> None:
    """One document, one file (Task 28): restyled where it is; "undo" puts it back."""
    styled: list[Path] = []
    delivery = _forced(app, styled)
    first = delivery.make(ASKED, tmp_path, "docx", style="plain")

    second = delivery.restyle_artifact(first.path, tmp_path)

    assert second.path == first.path and styled == [first.path]
    assert kept_style(first.path) == "house"  # and later changes keep it
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == ["Hello, Ali!.docx"]
    delivery.revise(first.path, "undo", tmp_path)
    assert kept_style(first.path) == "plain"


def test_any_word_file_is_copied_and_styled(app: Container, tmp_path: Path) -> None:
    styled: list[Path] = []
    source = tmp_path / "Offer.docx"
    word = DocxDocument()
    word.add_paragraph("We are glad to offer you the role.")
    word.save(str(source))
    before = source.read_bytes()

    made = _forced(app, styled).restyle_artifact(source, tmp_path / "chat")

    assert made.path == tmp_path / "chat" / "Offer (house style).docx" and styled == [made.path]
    assert source.read_bytes() == before


def test_only_word_takes_the_house_style(app: Container, tmp_path: Path) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text("# Notes", encoding="utf-8")
    with pytest.raises(ValueError, match="Only Word documents"):
        _forced(app, []).restyle_artifact(notes, tmp_path)


@pytest.mark.parametrize(
    ("said", "current", "intent"),
    [
        ("convert it into my house styles", "Java v3.docx", Intent.RESTYLE),
        ("convert the document styling into my house styles", "Java v3.docx", Intent.RESTYLE),
        ("use my house style on it", "Java v3.docx", Intent.RESTYLE),
        ("restyle a document", None, Intent.RESTYLE),
        ("make the headings black", "Java v3.docx", Intent.CHANGE_ARTIFACT),
    ],
)
def test_a_restyle_is_read_as_one(
    assistant, said: str, current: str | None, intent: Intent
) -> None:  # type: ignore[no-untyped-def]
    """Ali (2026-11-05): "convert it into my house styles" ran the House style command."""
    assert assistant.plan(said, current=current).intent is intent


def test_changing_the_house_style_itself_is_not_a_restyle(assistant) -> None:  # type: ignore[no-untyped-def]
    for said in ("change my house style to Calibri", "make my house style blue"):
        assert assistant.plan(said).intent is not Intent.RESTYLE, said


# --- the look changed by asking: fonts and colours put on in code ------------------------


def _look_of(path: Path) -> tuple[str | None, str | None, str | None]:
    """(the headings' colour, the text's font, the headings' font) of a Word file."""
    word = DocxDocument(str(path))
    heading = word.styles["Heading 1"]
    colour = heading.font.color.rgb
    return (
        str(colour) if colour is not None else None,
        word.styles["Normal"].font.name,
        heading.font.name,
    )


def test_black_headings_and_a_font_are_put_on_without_the_model(
    app: Container, tmp_path: Path
) -> None:
    """Ali (2026-11-05): "make the headers black and the font times new roman" -- nothing
    changed: the spec has no field for either, and the model only knew themes."""
    maker = _Maker()
    delivery = FileDelivery(app.documents, None, None, maker=maker)  # type: ignore[arg-type]
    first = delivery.make(ASKED, tmp_path, "docx", style="styled")
    assert _look_of(first.path)[0] != "000000"

    second = delivery.revise(
        first.path, "make the headers black and the font times new roman", tmp_path
    )

    assert maker.revised == []  # only the look: no words rewritten
    assert second.path == first.path  # in place (Task 28)
    assert _look_of(second.path) == ("000000", "Times New Roman", "Times New Roman")

    third = delivery.revise(second.path, "add a line about the weekend", tmp_path)
    assert maker.revised == ["add a line about the weekend"]  # words: the model
    assert third.path is not None and _look_of(third.path)[:2] == ("000000", "Times New Roman")


def test_unstyle_it_makes_the_next_version_plain(app: Container, tmp_path: Path) -> None:
    maker = _Maker()
    delivery = FileDelivery(app.documents, None, None, maker=maker)  # type: ignore[arg-type]
    first = delivery.make(ASKED, tmp_path, "docx", style="styled")

    second = delivery.revise(first.path, "unstyle it", tmp_path)

    assert maker.revised == [] and second.path is not None
    assert kept_style(second.path) == "plain" and not _themed(second.path)


def test_the_next_version_is_past_the_last_one_made(app: Container, tmp_path: Path) -> None:
    """A change to v3 while v4 was made meanwhile was saved as "v4 (2)"."""
    from offline_analyzer.services.file_delivery import next_version_path

    (tmp_path / "Proposal v4.docx").write_bytes(b"x")
    assert next_version_path(tmp_path / "Proposal v3.docx", tmp_path).name == "Proposal v5.docx"
    assert next_version_path(tmp_path / "Proposal.docx", tmp_path).name == "Proposal v2.docx"


@pytest.mark.parametrize(
    ("said", "intent"),
    [
        ("unstyle it", Intent.CHANGE_ARTIFACT),
        ("remove the styling", Intent.CHANGE_ARTIFACT),
        ("strip its formatting", Intent.CHANGE_ARTIFACT),
        ("make the headers black and the font times new roman", Intent.CHANGE_ARTIFACT),
        ("what is a plain text file?", Intent.ASK),
        ("create a plain word document about our trip", Intent.WRITE_DOCUMENT),
    ],
)
def test_with_a_document_open(assistant, said: str, intent: Intent) -> None:  # type: ignore[no-untyped-def]
    """ "unstyle it" was answered in words that claimed a restyle (Ali, 2026-11-05)."""
    assert assistant.plan(said, current="Proposal v4.docx").intent is intent
    assert assistant.changes_open_document(said) is (intent is Intent.CHANGE_ARTIFACT)
