"""The template library service (TF6), on the in-memory repository."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from offline_analyzer.core.errors import TemplateNotFoundError, UnsupportedFileTypeError
from offline_analyzer.core.models import FileType, TemplateField
from offline_analyzer.services.template_service import TemplateService, sha256_of
from tests.fakes import FakeTemplateRepository

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def uploads(tmp_path: Path) -> Path:
    """The fixture templates copied out, as files a person would upload."""
    folder = tmp_path / "uploads"
    folder.mkdir()
    for name in ("cv_modern.docx", "cv_classic.docx", "registration_form.pdf"):
        shutil.copy2(TEMPLATES / name, folder / name)
    return folder


@pytest.fixture
def data(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def service(data: Path) -> TemplateService:
    return TemplateService(FakeTemplateRepository(), lambda: data)


def test_adding_copies_the_file_in_and_leaves_the_upload_as_it_was(
    service: TemplateService, uploads: Path, data: Path
) -> None:
    upload = uploads / "cv_modern.docx"
    before = (sha256_of(upload), upload.stat().st_mtime_ns)

    added = service.add(upload, category="CV")

    template = added.template
    version = template.versions[0]
    assert not added.duplicate
    assert (template.name, template.category, template.file_type) == (
        "cv_modern",
        "CV",
        FileType.DOCX,
    )
    assert version.path == Path("templates") / template.id / "v1.docx"
    assert service.file(version) == data / version.path
    assert sha256_of(service.file(version)) == version.sha256 == before[0]
    assert (sha256_of(upload), upload.stat().st_mtime_ns) == before
    assert version.original_name == "cv_modern.docx"


def test_the_same_file_twice_is_recognised_and_not_stored_again(
    service: TemplateService, uploads: Path, tmp_path: Path, data: Path
) -> None:
    first = service.add(uploads / "cv_modern.docx").template
    renamed = tmp_path / "My CV final.docx"
    shutil.copy2(uploads / "cv_modern.docx", renamed)

    again = service.add(renamed, name="Another")

    assert again.duplicate and again.template.id == first.id
    assert len(service.list_templates()) == 1
    assert len(list((data / "templates").iterdir())) == 1


def test_only_docx_and_pdf_are_templates(service: TemplateService, tmp_path: Path) -> None:
    notes = tmp_path / "notes.txt"
    notes.write_text("Name: ____", encoding="utf-8")

    with pytest.raises(UnsupportedFileTypeError, match="has to be one of"):
        service.add(notes)
    with pytest.raises(FileNotFoundError):
        service.add(tmp_path / "missing.docx")
    pdf = service.add(TEMPLATES / "registration_form.pdf").template
    assert pdf.file_type is FileType.PDF and not pdf.fillable


def test_a_new_version_is_kept_beside_the_old_one(service: TemplateService, uploads: Path) -> None:
    template = service.add(uploads / "cv_modern.docx").template

    second = service.add_version(template.id, uploads / "cv_classic.docx")
    same = service.add_version(template.id, uploads / "cv_modern.docx")

    assert second.number == 2 and second.path.name == "v2.docx"
    assert same.number == 1  # already one of its versions: nothing added
    loaded = service.get(template.id)
    assert [v.number for v in loaded.versions] == [1, 2]
    assert service.file(loaded.versions[0]).exists() and service.file(second).exists()
    with pytest.raises(UnsupportedFileTypeError, match="not a DOCX"):
        service.add_version(template.id, uploads / "registration_form.pdf")


def test_a_duplicate_has_its_own_file_and_fields_and_changes_apart(
    service: TemplateService, uploads: Path
) -> None:
    original = service.add(uploads / "cv_modern.docx", category="CV").template
    repository = service._repository
    repository.save_fields(
        original.versions[0].id, [TemplateField(key="full_name", label="Full name")]
    )

    copy = service.duplicate(original.id)
    service.rename(copy.id, "CV for banks")

    assert copy.name == "cv_modern (copy)" and copy.category == "CV"
    assert copy.versions[0].fields[0].key == "full_name"
    assert service.file(copy.versions[0]) != service.file(original.versions[0])
    assert (
        service.file(copy.versions[0]).read_bytes()
        == service.file(original.versions[0]).read_bytes()
    )
    assert service.get(original.id).name == "cv_modern"


def test_rename_category_and_archive_change_only_the_record(
    service: TemplateService, uploads: Path
) -> None:
    template = service.add(uploads / "cv_modern.docx").template

    assert service.rename(template.id, "  Modern   CV ").name == "Modern CV"
    assert service.set_category(template.id, "CV").category == "CV"
    assert service.set_category(template.id, " ").category is None
    archived = service.archive(template.id)

    assert archived.archived and service.list_templates() == []
    assert [t.id for t in service.list_templates(include_archived=True)] == [template.id]
    assert service.file(archived.versions[0]).exists()  # archived, not deleted
    assert not service.unarchive(template.id).archived
    with pytest.raises(ValueError, match="needs a name"):
        service.rename(template.id, "   ")


def test_a_template_is_found_by_id_prefix_or_name_and_never_guessed(
    service: TemplateService, uploads: Path
) -> None:
    modern = service.add(uploads / "cv_modern.docx", name="Modern CV").template
    classic = service.add(uploads / "cv_classic.docx", name="modern cv").template

    assert service.find(modern.id).id == modern.id
    assert service.find(modern.id[:6]).id == modern.id
    with pytest.raises(TemplateNotFoundError, match="matches 2 templates"):
        service.find("Modern CV")  # the names differ only in case
    service.rename(classic.id, "Classic CV")
    assert service.find("modern cv").id == modern.id
    with pytest.raises(TemplateNotFoundError, match="No template called"):
        service.find("Invoice")
    with pytest.raises(TemplateNotFoundError):
        service.find(modern.id[:3])  # too short to be taken as an id


def test_files_follow_the_data_folder_it_is_pointed_at(uploads: Path, tmp_path: Path) -> None:
    """Settings can switch libraries while the app runs."""
    folder = {"now": tmp_path / "one"}
    service = TemplateService(FakeTemplateRepository(), lambda: folder["now"])
    template = service.add(uploads / "cv_modern.docx").template

    folder["now"] = tmp_path / "two"

    assert service.file(template.versions[0]) == tmp_path / "two" / template.versions[0].path


class _OneField:
    """A field reader that finds one field in every file, and records the files."""

    def __init__(self) -> None:
        self.read_files: list[Path] = []

    def read(self, path: Path) -> list[TemplateField]:
        self.read_files.append(path)
        return [TemplateField(key="full_name", label="Full name")]

    def outline(self, path: Path) -> str:
        return "{{full_name}}"

    def headings(self, path: Path, fields: object) -> dict[str, str]:
        return {}


def test_each_stored_file_has_its_fields_read_once_when_it_comes_in(
    uploads: Path, data: Path
) -> None:
    reader = _OneField()
    service = TemplateService(FakeTemplateRepository(), lambda: data, reader)

    template = service.add(uploads / "cv_modern.docx").template
    second = service.add_version(template.id, uploads / "cv_classic.docx")
    service.add(uploads / "cv_modern.docx")  # already there: nothing read again

    assert template.versions[0].fields[0].key == "full_name"
    assert second.fields[0].key == "full_name"
    assert [path.name for path in reader.read_files] == ["v1.docx", "v2.docx"]
    assert all(path.is_relative_to(data) for path in reader.read_files)  # the copy, not the upload


def test_a_copy_of_the_template_file_is_saved_to_hand_out(tmp_path: Path) -> None:
    import hashlib

    from offline_analyzer.services.template_service import TemplateService
    from tests.fakes import FakeTemplateRepository

    source = Path(__file__).resolve().parents[1] / "fixtures" / "templates" / "cv_modern.docx"
    library = TemplateService(FakeTemplateRepository(), lambda: tmp_path / "data")
    template = library.add(source, name="FYP: proposal").template
    out = tmp_path / "for students"

    first = library.save_copy(template.id, out)
    second = library.save_copy(template.id, out)

    assert first.name == "FYP  proposal.docx" and second.name == "FYP  proposal (2).docx"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert hashlib.sha256(first.read_bytes()).hexdigest() == digest  # the file as it is


def test_a_template_is_extracted_as_a_clean_blank_to_send(tmp_path: Path) -> None:
    """No {{key}} markers left: each blank is its name in brackets, a table has empty
    rows to write in, and the library's copy is not changed."""
    import hashlib

    from offline_analyzer.services.template_service import TemplateService
    from offline_analyzer.templates.docx_fields import DocxFieldReader, paragraph_text
    from offline_analyzer.templates.docx_filler import DocxFiller
    from offline_analyzer.templates.pdf_form import ByFileType
    from tests.fakes import FakeTemplateRepository

    fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
    readers = ByFileType(DocxFieldReader(), DocxFiller())
    library = TemplateService(FakeTemplateRepository(), lambda: tmp_path / "data", readers)
    template = library.add(fixtures / "cv_modern.docx", name="CV").template
    stored = library.file(template.latest)  # type: ignore[arg-type]
    before = hashlib.sha256(stored.read_bytes()).hexdigest()

    blank = library.extract_blank(template.id, tmp_path / "out")

    assert blank.name == "CV - to fill.docx"
    text = "\n".join(paragraph_text(p) for p in _paragraphs(blank))
    assert "{{" not in text
    labels = [f.label for f in template.latest.fields if f.kind.value not in ("list", "table_row")]  # type: ignore[union-attr]
    assert labels and all(f"[{label}]" in text for label in labels)
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == before
    pdf = library.add(fixtures / "registration_form.pdf", name="Form").template
    assert library.extract_blank(pdf.id, tmp_path / "out").suffix == ".pdf"  # copied as it is


def test_blank_values_give_tables_rows_and_keep_lines_to_write_on() -> None:
    from offline_analyzer.core.models import (
        FieldKind,
        FieldLocation,
        FieldPart,
        MarkerStyle,
        TemplateField,
    )
    from offline_analyzer.services.template_service import BLANK_ROWS, blank_values

    def at(style: MarkerStyle) -> list[FieldLocation]:
        return [FieldLocation(part=FieldPart.BODY, marker="m", style=style)]

    values = blank_values(
        [
            TemplateField(key="name", label="Full name", locations=at(MarkerStyle.PLACEHOLDER)),
            TemplateField(key="sign", label="Date", locations=at(MarkerStyle.BLANK_LINE)),
            TemplateField(
                key="jobs",
                label="Jobs",
                kind=FieldKind.TABLE_ROW,
                columns=["role", "year"],
                locations=at(MarkerStyle.PLACEHOLDER_ROW),
            ),
            TemplateField(key="skills", label="Skills", kind=FieldKind.LIST),
        ]
    )

    assert values["name"] == "[Full name]"
    assert values["sign"] is None  # the line to write on stays
    assert values["jobs"] == [{"role": "", "year": ""}] * BLANK_ROWS
    assert values["skills"] == [""]


def _paragraphs(path: Path) -> list:  # type: ignore[type-arg]
    import zipfile

    from lxml import etree

    found = []
    with zipfile.ZipFile(path) as archive:  # the body, headers and footers
        for name in archive.namelist():
            if name.startswith("word/") and name.endswith(".xml"):
                root = etree.fromstring(archive.read(name))
                found += root.iter(
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
                )
    return found
