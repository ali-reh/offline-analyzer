"""Suite: IN-PLACE REPLACEMENT -- one document, one file, one id (Task 28).

However many times a document is changed, there is one file, at the same path, with
the same id; no "v2", "copy" or "final". A format change moves the one file; an export
makes a copy outside and leaves the document alone; a change that fails leaves it as
it was.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.builder import library, render, store
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.builder.store import Record, save
from offline_analyzer.services.file_delivery import FileDelivery, MadeFile
from tests.builder_support import builder

KEYS = library.names()
TEXT_FORMATS = ("docx", "md", "html", "txt")
EDITS = [
    "make the font Georgia",
    "font size 11",
    "tighter spacing",
    "margins 1.5 cm",
    "use dashes for bullets",
]


def _files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


def _made(key: str, folder: Path, fmt: str = "docx") -> tuple[DocumentBuilder, Path]:
    made = builder()
    result = made.create_template(f"a {key.replace('_', ' ')} template", folder, fmt)
    return made, result.path


@pytest.mark.parametrize("fmt", TEXT_FORMATS)
@pytest.mark.parametrize("key", KEYS)
def test_five_edits_one_file(key: str, fmt: str, tmp_path: Path) -> None:
    made, path = _made(key, tmp_path, fmt)
    first_id = made.state(path).id
    changed = 0
    for request in EDITS:
        result = made.edit(path, request)
        assert result.path == path
        changed += result.changed
    assert _files(tmp_path) == [path.name]
    assert made.state(path).id == first_id
    assert len(store.load(path).history) == changed  # type: ignore[union-attr]


@pytest.mark.parametrize("key", KEYS)
def test_no_version_names_ever(key: str, tmp_path: Path) -> None:
    made, path = _made(key, tmp_path)
    for request in EDITS * 2:
        made.edit(path, request)
    assert not any(
        word in name.casefold()
        for name in _files(tmp_path)
        for word in (" v2", "copy", "final", "(2)")
    )


@pytest.mark.parametrize("key", KEYS)
def test_a_format_change_keeps_one_file(key: str, tmp_path: Path) -> None:
    made, path = _made(key, tmp_path)
    document_id = made.state(path).id
    as_md = made.convert(path, "md").path
    assert _files(tmp_path) == [as_md.name] and as_md.suffix == ".md"
    back = made.convert(as_md, "docx").path
    assert _files(tmp_path) == [back.name]
    assert made.state(back).id == document_id
    assert not store.is_built(as_md)


@pytest.mark.parametrize("key", KEYS)
def test_an_export_is_a_copy_elsewhere(key: str, tmp_path: Path) -> None:
    folder, downloads = tmp_path / "chat", tmp_path / "Downloads"
    made, path = _made(key, folder)
    before = path.read_bytes()
    copy = made.export(path, "md", downloads)
    assert copy.parent == downloads and copy.is_file()
    assert path.read_bytes() == before and _files(folder) == [path.name]


@pytest.mark.parametrize("key", KEYS)
def test_a_change_that_cannot_be_done_leaves_the_file(key: str, tmp_path: Path) -> None:
    made, path = _made(key, tmp_path)
    before = path.read_bytes()
    result = made.edit(path, "make it sound more confident")  # needs the model; there is none
    assert not result.changed
    assert path.read_bytes() == before and len(store.load(path).history) == 0  # type: ignore[union-attr]


@pytest.mark.parametrize("key", KEYS)
def test_delivery_revise_returns_the_same_file(key: str, tmp_path: Path) -> None:
    made, path = _made(key, tmp_path)
    delivery = FileDelivery(None, None, None, builder=made)  # type: ignore[arg-type]
    # Verdana: a font no template of 2026-11-10 has already (the article is in Georgia).
    result = delivery.revise(path, "make the font Verdana", tmp_path)
    assert isinstance(result, MadeFile) and result.path == path
    assert _files(tmp_path) == [path.name]


@pytest.mark.parametrize("key", KEYS)
def test_a_file_open_elsewhere_is_said_and_kept(
    key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made, path = _made(key, tmp_path)
    before = made.state(path)

    def locked(source: object, target: object) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(render.os, "replace", locked)
    with pytest.raises(PermissionError, match="open in another program"):
        made.edit(path, "make the font Verdana")  # a real change for every template
    monkeypatch.undo()
    assert store.load(path).state.typography == before.typography  # type: ignore[union-attr]


def test_filling_a_template_is_a_new_document_not_a_copy_of_it(tmp_path: Path) -> None:
    from tests.builder_support import LINA, LINA_VALUES, ScriptedModel

    made = DocumentBuilder(ScriptedModel([LINA_VALUES]), counter=EstimatedPages())  # type: ignore[arg-type]
    template = made.create_template("a cv template", tmp_path).path
    document = made.fill(template, [("Request", LINA)], tmp_path).path
    assert _files(tmp_path) == sorted([template.name, document.name])
    assert made.state(template).id != made.state(document).id


def test_two_documents_of_one_name_get_their_own_files(tmp_path: Path) -> None:
    made = builder()
    first = made.create_template("a cv template", tmp_path).path
    second = made.create_template("a cv template", tmp_path).path
    assert first != second and _files(tmp_path) == sorted([first.name, second.name])


# --- a document the maker made: changed in place too ---------------------------------------------


class _Maker:
    """The maker's revise, scripted: the spec back with one heading changed."""

    def revise(self, spec: object, request: str) -> object:
        from offline_analyzer.services.document_maker import Made

        changed = spec.model_copy(deep=True)  # type: ignore[attr-defined]
        changed.blocks[0].text = "Changed heading"
        return Made(changed)

    def skill_for(self, brief: str, **_: object) -> tuple[None, str, bool]:
        return None, "docx", False


def _maker_document(folder: Path) -> tuple[FileDelivery, Path]:
    from offline_analyzer.authoring.spec import Block, DocumentSpec

    spec = DocumentSpec(
        title="Quarterly update",
        kind="report",
        blocks=[
            Block(type="heading", text="Summary"),
            Block(type="paragraph", text="Sales rose."),
            Block(type="paragraph", text="Costs fell."),
        ],
    )
    delivery = FileDelivery(None, None, None, maker=_Maker())  # type: ignore[arg-type]
    folder.mkdir(parents=True, exist_ok=True)
    made = delivery._drawn(spec, folder / "Quarterly update.docx", "plain")
    return delivery, made.path


@pytest.mark.parametrize(
    "request_text",
    [
        "change the summary heading",
        "make the title blue",
        "make it plain",
        "rename the first heading",
    ],
)
def test_a_maker_document_changes_in_place(request_text: str, tmp_path: Path) -> None:
    delivery, path = _maker_document(tmp_path)
    result = delivery.revise(path, request_text, tmp_path)
    assert isinstance(result, MadeFile) and result.path == path
    assert _files(tmp_path) == [path.name]


def test_a_maker_document_change_can_be_undone(tmp_path: Path) -> None:
    from offline_analyzer.services.file_delivery import kept_spec

    delivery, path = _maker_document(tmp_path)
    delivery.revise(path, "change the summary heading", tmp_path)
    assert kept_spec(path).blocks[0].text == "Changed heading"  # type: ignore[union-attr]
    undone = delivery.revise(path, "undo", tmp_path)
    assert isinstance(undone, MadeFile) and undone.path == path
    assert kept_spec(path).blocks[0].text == "Summary"  # type: ignore[union-attr]
    assert _files(tmp_path) == [path.name]


def test_a_maker_document_says_what_changed(tmp_path: Path) -> None:
    delivery, path = _maker_document(tmp_path)
    delivery.revise(path, "change the summary heading", tmp_path)
    said = delivery.revise(path, "what did you change?", tmp_path)
    assert "change the summary heading" in getattr(said, "question", "")


def test_a_saved_state_is_what_the_file_shows(tmp_path: Path) -> None:
    path = tmp_path / "CV.docx"
    state = library.load("cv")
    save(path, Record(state))
    render.write(state, path)
    from offline_analyzer.builder.service import verify

    assert verify(path, state) == []
    other = state.model_copy(deep=True)
    other.typography.body_size = 14
    assert verify(path, other)  # the state kept and the file both disagree


def test_a_renamed_document_keeps_its_state_and_history(tmp_path: Path) -> None:
    from offline_analyzer.services.file_delivery import move_made

    made, path = _made("cv", tmp_path)
    made.edit(path, "make the font Georgia")
    renamed = path.with_name("My CV.docx")
    path.rename(renamed)
    move_made(path, renamed)
    assert made.handles(renamed) and not made.handles(path)
    made.edit(renamed, "font size 12")
    made.edit(renamed, "undo")
    assert made.state(renamed).typography.body_font == "Georgia"
    assert _files(tmp_path) == ["My CV.docx"]


def test_a_renamed_maker_document_keeps_its_spec(tmp_path: Path) -> None:
    from offline_analyzer.services.file_delivery import kept_spec, move_made

    delivery, path = _maker_document(tmp_path)
    renamed = path.with_name("Q3 update.docx")
    path.rename(renamed)
    move_made(path, renamed)
    assert kept_spec(renamed) is not None
    result = delivery.revise(renamed, "change the summary heading", tmp_path)
    assert isinstance(result, MadeFile) and result.path == renamed
