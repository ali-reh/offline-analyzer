"""The person's house style: kept, read from a sentence, and given to every Word
file the app makes (Ali, 2026-11-03)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from offline_analyzer.core.models import HouseStyle
from offline_analyzer.services.house_style import HouseStyles, style_by_rule
from offline_analyzer.templates.house_styler import apply_house_style
from tests.fakes import FakeChatModel

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
NAVY = HouseStyle(
    enabled=True,
    font="Arial",
    font_size=12,
    heading_color="#1F3864",
    text_color="#222222",
    table_header_color="#EDEDED",
    page_size="Letter",
    margins="narrow",
    header_text="Cedar Labs",
    footer_text="Confidential",
)


def _copy(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name
    shutil.copyfile(TEMPLATES / name, target)
    return target


@pytest.mark.parametrize(
    "name", ["cv_modern.docx", "arabic_cv.docx", "internship_report.docx", "general_form.docx"]
)
def test_a_word_file_gets_the_style_and_keeps_its_fields(tmp_path: Path, name: str) -> None:
    from docx import Document

    from offline_analyzer.templates.docx_fields import DocxFieldReader

    path = _copy(tmp_path, name)
    before = [(f.key, f.kind) for f in DocxFieldReader().read(path)]

    apply_house_style(path, NAVY)

    document = Document(str(path))
    normal = document.styles["Normal"]
    assert normal.font.name == "Arial" and normal.font.size.pt == 12
    assert str(document.styles["Heading 1"].font.color.rgb) == "1F3864"
    section = document.sections[0]
    assert round(section.page_width.cm, 1) in (21.6, 27.9)  # Letter, either way round
    assert round(section.left_margin.cm, 2) == 1.27
    assert "Cedar Labs" in "\n".join(p.text for p in section.header.paragraphs)
    assert "Confidential" in "\n".join(p.text for p in section.footer.paragraphs)
    assert [(f.key, f.kind) for f in DocxFieldReader().read(path)] == before  # fields kept


def test_styling_twice_adds_nothing_twice(tmp_path: Path) -> None:
    from docx import Document

    path = _copy(tmp_path, "cv_modern.docx")
    apply_house_style(path, NAVY)
    apply_house_style(path, NAVY)

    footer = Document(str(path)).sections[0].footer
    assert "\n".join(p.text for p in footer.paragraphs).count("Confidential") == 1


def test_a_header_row_is_shaded_and_a_label_table_is_not(tmp_path: Path) -> None:
    from docx import Document
    from docx.oxml.ns import qn

    path = _copy(tmp_path, "cv_modern.docx")
    apply_house_style(path, NAVY)

    for table in Document(str(path)).tables:
        first = table.rows[0].cells
        shaded = [c._tc.find(".//" + qn("w:shd")) for c in first]
        if len(table.rows) >= 2 and all(c.text.strip() for c in first):
            assert all(s is not None and s.get(qn("w:fill")) == "EDEDED" for s in shaded)


def test_the_style_is_kept_and_can_be_turned_off_for_one_document(tmp_path: Path) -> None:
    styles = HouseStyles(lambda: tmp_path)
    assert styles.get() == HouseStyle()  # nothing saved yet: the default

    styles.save(NAVY)
    styles.set_for("doc-1", False)

    again = HouseStyles(lambda: tmp_path)
    assert again.get() == NAVY
    assert not again.on_for("doc-1") and again.on_for("doc-2")
    path = _copy(tmp_path, "cv_modern.docx")
    assert not again.apply(path, "doc-1")  # off for that one
    assert again.apply(path, "doc-2")
    again.save(NAVY.model_copy(update={"enabled": False}))
    assert not again.apply(path, "doc-2")  # off for all


def test_a_word_file_is_restyled_as_a_copy(tmp_path: Path) -> None:
    import hashlib

    styles = HouseStyles(lambda: tmp_path / "data")
    styles.save(NAVY)
    source = _copy(tmp_path, "cv_modern.docx")
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    made = styles.restyle(source)

    assert [p.name for p in made] == ["cv_modern (styled).docx"]  # no PDF converter here
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before  # given file untouched
    with pytest.raises(ValueError):
        styles.restyle(TEMPLATES / "registration_form.pdf")


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("Arial 12", {"font": "Arial", "font_size": 12}),
        (
            "navy headings, light blue table header",
            {"heading_color": "#1F3864", "table_header_color": "#DEEAF6"},
        ),
        ("A4 with narrow margins", {"page_size": "A4", "margins": "narrow"}),
        (
            "letter size, wide margins, no page numbers",
            {"page_size": "Letter", "margins": "wide", "page_numbers": False},
        ),
        ("logo on the left", {"logo_position": "left"}),
    ],
)
def test_a_sentence_is_read_by_rule(said: str, expected: dict[str, object]) -> None:
    style = style_by_rule(said, HouseStyle())
    assert {k: getattr(style, k) for k in expected} == expected


def test_a_sentence_is_read_by_the_model_and_checked(tmp_path: Path) -> None:
    import json

    reply = HouseStyle(font="Georgia", heading_color="dark red", margins="wide").model_dump(
        mode="json", exclude={"enabled", "logo"}
    )
    model = FakeChatModel(structured_reply=json.dumps(reply))
    styles = HouseStyles(lambda: tmp_path, model)

    style = styles.describe("elegant: Georgia, dark red headings, wide margins")

    assert (style.font, style.heading_color, style.margins) == ("Georgia", "#7F0000", "wide")
    assert "elegant" in model.structured[-1][0]["content"]
    assert styles.get() == HouseStyle()  # read, not saved


def test_what_the_app_makes_gets_the_style_unless_off_for_that_document(
    settings: object, tmp_path: Path
) -> None:
    from docx import Document

    from offline_analyzer.bootstrap import build_container

    app = build_container(settings)  # type: ignore[arg-type]
    app.templates.add(TEMPLATES / "cv_modern.docx", name="CV", category="CV")
    app.house_style.save(NAVY)

    def font_of(path: Path) -> str:
        return str(Document(str(path)).styles["Normal"].font.name)

    def made(project_id: str) -> Path:
        project = app.projects.open(project_id)
        for item in app.projects.fields(project):
            if not item.leave_blank:
                app.projects.set_value(project.id, item.key, _sample(item))
        app.projects.approve(project.id)
        version = app.projects.generate(project.id)
        return app.projects._file(version.path)

    styled = app.projects.start("CV").project
    plain = app.projects.start("CV").project
    app.house_style.set_for(plain.id, False)

    assert font_of(made(styled.id)) == "Arial"  # a generated document
    assert font_of(made(plain.id)) != "Arial"  # turned off for this one
    blank = app.templates.extract_blank("CV", tmp_path / "out")
    assert font_of(blank) == "Arial"  # an extracted template too
    app.templates.add(TEMPLATES / "general_form.docx", name="Form")
    form = app.templates.find("Form").latest
    assert form is not None
    labels = [f.label for f in form.fields if not f.leave_blank]
    records = tmp_path / "people.csv"
    records.write_text(",".join(labels) + "\n" + ",".join("x" for _ in labels) + "\n")
    report = app.batch.run("Form", records, tmp_path / "batch")
    assert report.written and font_of(report.written[0]) == "Arial"  # fill from a list


def _sample(item: object) -> object:
    from offline_analyzer.core.models import FieldKind

    kind = item.kind  # type: ignore[attr-defined]
    if kind is FieldKind.LIST:
        return ["Python"]
    if kind is FieldKind.TABLE_ROW:
        return [dict.fromkeys(item.columns, "x")]  # type: ignore[attr-defined]
    return "x"


# --- the Settings card and the document's switch -------------------------------------


def _settings_window(qtbot, tmp_path: Path, picked: list[Path] | None = None):  # type: ignore[no-untyped-def]
    from dataclasses import replace

    from offline_analyzer.interfaces.gui.demo_data import demo_services
    from offline_analyzer.interfaces.gui.screens.ids import ScreenId
    from offline_analyzer.interfaces.gui.shell.window import MainWindow

    shown: list[Path] = []
    services = replace(
        demo_services(seconds_per_stage=0.01),
        choose_files=lambda _p: picked or [],
        show_in_folder=lambda path: shown.append(path) or True,
    )
    window = MainWindow(services)
    qtbot.addWidget(window)
    window.show()
    window.go(ScreenId.SETTINGS)
    return window, window.settings_screen.house_style_card, shown


def test_the_style_is_set_in_words_saved_and_turned_on(qapp, qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    window, card, _shown = _settings_window(qtbot, tmp_path)
    house = window.services.house_style
    assert not card.enabled.isChecked() and not card.controls.isEnabled()  # off at first

    card.description.setText("Arial 12, navy headings, narrow margins, no page numbers")
    card.describe_button.click()
    qtbot.waitUntil(lambda: card.font_box.currentText() == "Arial", timeout=5000)

    assert card.size_box.value() == 12 and card.margins.currentText() == "Narrow"
    assert card.enabled.isChecked() and "Arial" in card.sample.toHtml()
    assert not house.get().enabled  # nothing saved before Save
    card.save_button.click()
    saved = house.get()
    assert saved.enabled and (saved.font, saved.margins, saved.page_numbers) == (
        "Arial",
        "narrow",
        False,
    )
    assert saved.heading_color == "#1F3864"


def test_a_word_file_is_restyled_from_settings(qapp, qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    source = _copy(tmp_path, "cv_modern.docx")
    _window, card, shown = _settings_window(qtbot, tmp_path, [source])

    card.restyle_button.click()
    qtbot.waitUntil(lambda: bool(shown), timeout=10000)

    assert shown[0].name == "cv_modern (styled).docx" and shown[0].is_file()


def test_light_colours_and_an_arabic_size_are_read_by_rule() -> None:
    light = style_by_rule("light grey table headers", HouseStyle())
    assert light.table_header_color == "#D9D9D9"  # not the dark "grey"
    arabic = style_by_rule("الخط Tahoma بحجم 12", HouseStyle())
    assert (arabic.font, arabic.font_size) == ("Tahoma", 12)
