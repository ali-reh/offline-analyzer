"""Templates being worked on are kept, and every template can be changed by asking
(Ali, 2026-11-05: "when I'm working on a template I need it to be saved so I can
continue later ... every template is available for modifications as I tell the model
to remove / add fields")."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind
from offline_analyzer.services.template_drafts import DraftStore
from offline_analyzer.services.template_generation import TemplateGenerator
from offline_analyzer.templates.docx_builder import DocxBuilder
from offline_analyzer.templates.docx_edit import Edits, NewField, edit_template
from offline_analyzer.templates.docx_fields import DocxFieldReader

FIXTURES = Path(__file__).parents[1] / "fixtures" / "templates"
CV: dict[str, Any] = {
    "title": "Junior Designer CV",
    "category": "CV",
    "language": "en",
    "title_fields": [
        {"key": "full_name", "label": "Full name", "kind": "text"},
        {"key": "email", "label": "Email", "kind": "text"},
        {"key": "photo", "label": "Photo", "kind": "text"},
    ],
    "sections": [
        {
            "heading": "Profile",
            "fields": [{"key": "profile", "label": "Profile", "kind": "paragraph"}],
        },
        {"heading": "Skills", "fields": [{"key": "skills", "label": "Skills", "kind": "list"}]},
    ],
}


class _Model:
    """The designer's model, stood in for: the structures it is given for drafts and
    changes, in order, and the edits it is given for a template that came as a file."""

    name = "scripted"

    def __init__(self, *replies: dict[str, Any]) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    def chat(self, messages: Any, **_: Any) -> str:
        self.prompts.append(messages[-1]["content"])
        reply = self.replies.pop(0)
        if "You change a Word template the user brought" in self.prompts[-1]:
            return json.dumps(reply)
        return json.dumps({"questions": [], "structure": reply})


@pytest.fixture
def app(settings: Settings) -> Container:
    return build_container(settings)


def _generator(app: Container, tmp_path: Path, *replies: dict[str, Any]) -> TemplateGenerator:
    return TemplateGenerator(
        _Model(*replies),  # type: ignore[arg-type]
        app.templates,
        DocxFieldReader(),
        DocxBuilder(),
        drafts=DraftStore(tmp_path / "template_drafts"),
    )


def test_a_draft_is_kept_and_opened_again_after_a_restart(app: Container, tmp_path: Path) -> None:
    generator = _generator(app, tmp_path, CV)
    draft = generator.draft("a CV template for a junior designer", "just make it")
    draft.history = ["You: a CV template", "Assistant: here is a first draft"]
    generator.keep(draft)
    later = _generator(app, tmp_path)  # another session, the same library
    [kept] = later.kept()
    assert kept.title == "Junior Designer CV" and kept.template_id is None
    again = later.resume(kept.id)
    assert again.structure == draft.structure and again.history == draft.history
    assert again.found == draft.found and again.path is not None and again.path.is_file()
    later.discard(kept.id)
    assert later.kept() == []


def test_a_changed_draft_stays_the_same_draft(app: Container, tmp_path: Path) -> None:
    smaller = copy.deepcopy(CV)
    smaller["title_fields"] = smaller["title_fields"][:2]
    generator = _generator(app, tmp_path, CV, smaller)
    draft = generator.draft("a CV template for a junior designer", "just make it")
    draft.history = ["You: a CV template"]
    changed = generator.refine(draft, "remove the photo")
    assert changed.id == draft.id and changed.history == draft.history
    generator.keep(changed)
    assert len(generator.kept()) == 1


def test_a_saved_template_is_changed_again_from_its_structure(
    app: Container, tmp_path: Path
) -> None:
    smaller = copy.deepcopy(CV)
    smaller["title_fields"] = smaller["title_fields"][:2]
    generator = _generator(app, tmp_path, CV, smaller)
    draft = generator.draft("a CV template for a junior designer", "just make it")
    generator.keep(draft)
    template = generator.save(draft)
    assert generator.kept() == []  # saved: no longer a draft
    opened = generator.modify(template.id)
    assert opened.structure is not None and opened.template_id == template.id
    assert "photo" in opened.found
    changed = generator.refine(opened, "remove the photo")
    assert "photo" not in changed.found and changed.template_id == template.id
    generator.save(changed)
    versions = app.templates.get(template.id).versions
    assert [v.number for v in versions] == [1, 2]
    latest = max(versions, key=lambda v: v.number)
    kept = app.templates.structure_of(latest)
    assert kept is not None and [f.key for f in kept.title_fields] == ["full_name", "email"]


def test_a_template_that_came_as_a_file_is_changed_in_place(app: Container, tmp_path: Path) -> None:
    added = app.templates.add(FIXTURES / "cv_modern.docx", name="CV modern")
    edits = {
        "remove": ["email"],
        "add": [{"label": "LinkedIn", "kind": "text", "after": "email"}],
        "rename": [],
    }
    generator = _generator(app, tmp_path, edits)
    opened = generator.modify(added.template.id)
    assert opened.structure is None and "email" in opened.found
    changed = generator.refine(opened, "replace the email with my LinkedIn")
    assert "email" not in changed.found and "linkedin" in changed.found
    assert changed.said == "added LinkedIn; removed Email"
    assert "full_name -- Full name" in generator._model.prompts[-1]  # type: ignore[attr-defined]
    generator.save(changed)
    assert len(app.templates.get(added.template.id).versions) == 2


def test_a_split_marker_and_its_label_come_out_and_the_rest_stays(tmp_path: Path) -> None:
    reader = DocxFieldReader()
    source = FIXTURES / "cv_modern.docx"
    fields = reader.read(source)
    out = tmp_path / "cv.docx"
    report = edit_template(source, out, fields, Edits(remove=["phone"]))  # "{{pho" + "ne}}"
    assert report.done == ["removed Phone"]
    keys = [f.key for f in reader.read(out)]
    assert "phone" not in keys and {"email", "city", "full_name"} <= set(keys)
    assert "{{email}} | {{city}}" in reader.outline(out)


def test_brackets_are_renamed_and_controls_removed_and_tables_left(tmp_path: Path) -> None:
    reader = DocxFieldReader()
    classic = FIXTURES / "cv_classic.docx"
    out = tmp_path / "classic.docx"
    edit_template(
        classic, out, reader.read(classic), Edits(rename=[("languages", "Spoken languages")])
    )
    assert "spoken_languages" in [f.key for f in reader.read(out)]
    report_ = FIXTURES / "internship_report.docx"
    edited = tmp_path / "report.docx"
    fields = reader.read(report_)
    table = next(f for f in fields if f.kind is FieldKind.TABLE_ROW)
    report = edit_template(
        report_,
        edited,
        fields,
        Edits(
            remove=["supervisor_email", table.key],
            add=[NewField("Mentor", FieldKind.TEXT, "supervisor_name")],
        ),
    )
    keys = [f.key for f in reader.read(edited)]
    assert "supervisor_email" not in keys and table.key in keys
    assert keys.index("mentor") == keys.index("supervisor_name") + 1
    assert any("in a table" in s for s in report.skipped)


def test_a_field_in_a_sentence_goes_alone_and_its_neighbour_stays(tmp_path: Path) -> None:
    # "... apply for the {{position}} position advertised on {{job_source}}.": cutting
    # back to the line's start took the renamed position field with it.
    reader = DocxFieldReader()
    letter = FIXTURES / "cover_letter.docx"
    out = tmp_path / "letter.docx"
    report = edit_template(
        letter,
        out,
        reader.read(letter),
        Edits(remove=["job_source"], rename=[("position", "Job title")]),
    )
    keys = [f.key for f in reader.read(out)]
    assert "job_title" in keys and "job_source" not in keys
    assert "removed Job source (reword the sentence it was in)" in report.done


# --- a template that came as a file, fitted to fewer pages ----------------------------


def test_each_fit_step_tightens_the_file_and_keeps_its_text(tmp_path: Path) -> None:
    from docx import Document
    from docx.shared import Pt

    from offline_analyzer.templates.docx_fit import tighten

    source = tmp_path / "cv.docx"
    document = Document()
    document.add_heading("Experience", level=1)
    roomy = document.add_paragraph("Lead Engineer: {{role}}")
    roomy.paragraph_format.space_after = Pt(18)
    document.add_paragraph()  # a spacer
    document.add_paragraph("Skills: {{skills}}").runs[0].font.size = Pt(12)
    document.save(str(source))
    spaced, narrow, smaller = tmp_path / "a.docx", tmp_path / "b.docx", tmp_path / "c.docx"
    assert tighten(source, spaced, "spacing")
    tight = Document(str(spaced))
    assert len(tight.paragraphs) == 3  # the spacer is gone, every line kept
    assert tight.paragraphs[1].paragraph_format.space_after.pt == 3
    assert tighten(spaced, narrow, "narrow")
    assert round(Document(str(narrow)).sections[0].left_margin.cm, 2) == 1.27
    assert not tighten(narrow, tmp_path / "again.docx", "narrow")  # nothing left to do
    assert tighten(narrow, smaller, "smaller")
    assert Document(str(smaller)).paragraphs[2].runs[0].font.size.pt == 11
    assert [p.text for p in Document(str(smaller)).paragraphs] == [
        "Experience",
        "Lead Engineer: {{role}}",
        "Skills: {{skills}}",
    ]


class _Pages:
    def unavailable(self) -> str | None:
        return None


def test_a_file_template_asked_for_one_page_is_fitted_without_the_model(
    app: Container, tmp_path: Path
) -> None:
    from docx import Document

    added = app.templates.add(FIXTURES / "cv_modern.docx", name="CV modern")

    def pages_of(path: Path, _style: Any, **_: Any) -> tuple[int, float]:
        narrow = Document(str(path)).sections[0].left_margin.cm < 1.5
        return (1, 0.7) if narrow else (2, 0.3)

    model = _Model()  # no replies: a call would fail the test
    generator = TemplateGenerator(
        model,  # type: ignore[arg-type]
        app.templates,
        DocxFieldReader(),
        DocxBuilder(),
        converter=_Pages(),
        renderer=object(),
    )
    generator.measure = pages_of  # type: ignore[method-assign]
    opened = generator.modify(added.template.id)
    fitted = generator.refine(opened, "the cv is 2 pages, make it a single page")
    assert model.prompts == [] and fitted.found == opened.found
    assert fitted.said == "fits on 1 page: tighter spacing, moderate margins, narrow margins"
    assert fitted.limit == 1


def test_only_the_changes_asked_for_are_taken_from_the_model(
    app: Container, tmp_path: Path
) -> None:
    added = app.templates.add(FIXTURES / "cv_modern.docx", name="CV modern")
    # Asked to remove the phone, the model also adds sections no one asked for.
    reply = {
        "remove": ["phone"],
        "add": [{"label": "Education", "kind": "paragraph", "after": ""}],
        "rename": [],
    }
    generator = _generator(app, tmp_path, reply)
    opened = generator.modify(added.template.id)
    changed = generator.refine(opened, "remove the phone")
    assert "phone" not in changed.found and "education_2" not in changed.found
    assert changed.said == "removed Phone"
    with pytest.raises(ValueError, match="which field to add, remove or rename"):
        generator.refine(changed, "looks good")
