"""Documents handed back in the chat (services/file_delivery.py): always a copy, never
over a file already there, as a PDF when asked, and a document written from a template
only once it is approved -- or approved by the click that sends it."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from docx import Document as DocxDocument

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Document,
    DocumentRewrite,
    DocumentStatus,
    FieldKind,
    FileType,
    RewriteLevel,
    RewriteReport,
)
from offline_analyzer.services.file_delivery import FileDelivery

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


class _Pdf:
    """A converter that writes a PDF of whatever it is given (LibreOffice's place)."""

    def __init__(self) -> None:
        self.converted: list[Path] = []

    def unavailable(self) -> str | None:
        return None

    def to_pdf(self, source: Path, target: Path) -> None:
        self.converted.append(source)
        target.write_bytes(b"%PDF-1.4 " + source.read_bytes()[:10])


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _library_file(app: Container, path: Path, title: str) -> str:
    document = Document(
        path=path,
        sha256=title,
        file_type=FileType.DOCX if path.suffix == ".docx" else FileType.PDF,
        size_bytes=path.stat().st_size,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        title=title,
        status=DocumentStatus.SUMMARIZED,
    )
    return app.documents.upsert(document).id


def _filled(app: Container) -> str:
    project = app.projects.start("CV").project
    for item in app.projects.fields(project):
        if item.leave_blank:
            continue
        value: object = (
            ["Python"]
            if item.kind is FieldKind.LIST
            else [{c: f"{c} 1" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.label} 1"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    return project.id


def test_a_library_document_is_sent_as_a_copy_never_over_another(
    app: Container, tmp_path: Path
) -> None:
    lease = tmp_path / "lease.docx"
    lease.write_bytes(b"the lease")
    document_id = _library_file(app, lease, "Lease: Sara/Khalil")
    out = tmp_path / "Downloads"
    delivery = FileDelivery(app.documents, app.projects, None)

    first = delivery.document(document_id, out, None)
    second = delivery.document(document_id, out, None)

    assert (first.name, second.name) == ("Lease_ Sara_Khalil.docx", "Lease_ Sara_Khalil (2).docx")
    assert first.read_bytes() == b"the lease" and lease.read_bytes() == b"the lease"


def test_a_word_or_powerpoint_file_is_sent_as_a_pdf_when_asked(
    app: Container, tmp_path: Path
) -> None:
    slides = tmp_path / "kickoff.pptx"
    slides.write_bytes(b"slides")
    document_id = _library_file(app, slides, "Project kickoff slides")
    converter = _Pdf()

    sent = FileDelivery(app.documents, app.projects, converter).document(
        document_id, tmp_path / "out", "pdf"
    )

    assert sent.name == "Project kickoff slides.pdf" and converter.converted == [slides]


def test_what_cannot_be_made_says_why(app: Container, tmp_path: Path) -> None:
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"%PDF")
    document_id = _library_file(app, scan, "Scan")
    gone = _library_file(app, tmp_path / "scan.pdf", "Gone")
    scan_copy = tmp_path / "other.docx"
    scan_copy.write_bytes(b"x")
    word = _library_file(app, scan_copy, "Word file")
    delivery = FileDelivery(app.documents, app.projects, None)

    # A PDF goes as Word from its words: a scan read to no words has none to give.
    with pytest.raises(ValueError, match="has no text that can be read"):
        delivery.document(document_id, tmp_path / "out", "docx")
    with pytest.raises(ValueError, match="A PDF cannot be made on this computer"):
        delivery.document(word, tmp_path / "out", "pdf")
    scan.unlink()
    with pytest.raises(FileNotFoundError, match="not at"):
        delivery.document(gone, tmp_path / "out", None)


def test_a_written_document_goes_once_approved_or_approved_by_the_click(
    app: Container, tmp_path: Path
) -> None:
    delivery = FileDelivery(app.documents, app.projects, None)
    started = app.projects.start("CV").project.id
    ready = _filled(app)

    assert delivery.project(started).state == "open"
    assert delivery.project(ready).state == "ready"
    with pytest.raises(ValueError, match="not approved yet"):
        delivery.project_file(ready, tmp_path, None)

    sent = delivery.project_file(ready, tmp_path, None, approve=True)

    assert sent.suffix == ".docx" and sent.parent == tmp_path
    assert delivery.project(ready) == delivery.project(ready).__class__("CV", "current", "Draft 1")
    again = delivery.project_file(ready, tmp_path, None)  # current: no second version
    assert again.name != sent.name and len(app.projects.versions(ready)) == 1


def test_a_document_changed_since_can_still_go_as_it_was(app: Container, tmp_path: Path) -> None:
    delivery = FileDelivery(app.documents, app.projects, None)
    project_id = _filled(app)
    delivery.project_file(project_id, tmp_path, None, approve=True)
    key = next(f.key for f in app.projects.fields(app.projects.open(project_id)))
    app.projects.set_value(project_id, key, "Changed")

    assert delivery.project(project_id).state == "ready"
    sent = delivery.project_file(project_id, tmp_path / "old", None, as_it_was=True)

    assert sent.is_file() and len(app.projects.versions(project_id)) == 1


class _Rewriter:
    """RewriteService with its model's answer scripted."""

    def __init__(self, text: str, invented: list[str] | None = None) -> None:
        self.text, self.invented = text, invented or []
        self.levels: list[RewriteLevel] = []

    def rewrite(self, document: Document, level: RewriteLevel) -> RewriteReport:
        self.levels.append(level)
        return RewriteReport(
            rewrite=DocumentRewrite(
                document_id=document.id, structured_text=self.text, level=level, model="m"
            ),
            invented=self.invented,
        )


def test_a_document_rewritten_comes_back_as_a_new_word_file(app: Container, tmp_path: Path) -> None:
    lease = tmp_path / "lease.pdf"
    lease.write_bytes(b"%PDF the lease")
    document_id = _library_file(app, lease, "Lease agreement.pdf")
    rewriter = _Rewriter("## 1. Rent\n\n1,200 USD a month.", invented=["Pets are allowed."])
    styled: list[Path] = []
    delivery = FileDelivery(
        app.documents,
        app.projects,
        None,
        rewriter=rewriter,  # type: ignore[arg-type]
        styler=styled.append,
    )

    made = delivery.rewrite(document_id, tmp_path / "out", RewriteLevel.SECTIONS)

    assert made.path.name == "Lease agreement (rewritten).docx" and styled == [made.path]
    assert made.left_out == ("Pets are allowed.",) and rewriter.levels == [RewriteLevel.SECTIONS]
    text = [p.text for p in DocxDocument(str(made.path)).paragraphs if p.text]
    assert text == ["Lease agreement", "1. Rent", "1,200 USD a month."]
    assert lease.read_bytes() == b"%PDF the lease"  # the original is not changed


def test_without_a_model_nothing_is_rewritten(app: Container, tmp_path: Path) -> None:
    delivery = FileDelivery(app.documents, app.projects, None)

    assert not delivery.can_rewrite
    with pytest.raises(ValueError, match="needs the assistant's model"):
        delivery.rewrite("any", tmp_path, RewriteLevel.TIDY)
