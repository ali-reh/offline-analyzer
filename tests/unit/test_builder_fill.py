"""Suite: FILL -- templates filled from what the person gave, nothing invented (Task 28).

The model is asked only for values; code checks each one against the sources, fills in
what patterns find, expands repeating groups, and leaves out -- never makes up -- what
nobody gave.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder import library, render
from offline_analyzer.builder.fill import Sources, checked, fields_of, filled, schema
from offline_analyzer.builder.ops import unfilled
from offline_analyzer.builder.state import PLACEHOLDER
from tests.builder_support import LINA, LINA_VALUES, ScriptedModel, builder, lina_cv

KEYS = library.names()


# --- the fields ------------------------------------------------------------------------------


@pytest.mark.parametrize("key", KEYS)
def test_every_placeholder_is_a_field(key: str) -> None:
    template = library.load(key)
    fields = fields_of(template)
    names = {f.name for f in fields}
    for placeholder in template.placeholders():
        assert placeholder.split(".", 1)[0] in names


@pytest.mark.parametrize("key", KEYS)
def test_the_schema_asks_for_every_field(key: str) -> None:
    fields = fields_of(library.load(key))
    asked = schema(fields)
    assert set(asked["required"]) == {f.name for f in fields}
    for item in fields:
        kind = asked["properties"][item.name]["type"]
        assert (kind == "array") == item.group


def test_the_cv_groups() -> None:
    fields = {f.name: f for f in fields_of(library.load("cv"))}
    assert fields["experience"].subfields == [
        "title",
        "company",
        "location",
        "dates",
        "achievements",
    ]
    assert fields["experience"].list_subfields == {"achievements"}
    assert fields["skills"].simple_list
    assert fields["summary"].write and not fields["full_name"].write


# --- the check: copied, not invented -----------------------------------------------------------

SOURCE = Sources(LINA)


@pytest.mark.parametrize(
    "value",
    [
        "Lina Haddad", "lina haddad", "lina.haddad@example.com", "+961 70 123 456", "+96170123456",
        "961-70-123-456", "Cedar Retail", "Byblos Bank", "2021 - Present", "2021-present",
        "2018 - 2021", "BSc Computer Science", "American University of Beirut", "Beirut, Lebanon",
        "Power BI", "Google Data Analytics, 2022", "Data Analyst", "Junior Analyst", "Arabic",
        "statistics", "Cut report time from 2 days to 3 hours", "Forecasted demand for 120 stores",
    ],
)  # fmt: skip
def test_a_value_in_the_sources_is_kept(value: str) -> None:
    assert SOURCE.has(value)


@pytest.mark.parametrize(
    "value",
    [
        "Sara Khoury", "lina@gmail.com", "+961 3 999 888", "Microsoft", "2015 - 2018",
        "MSc Data Science", "Harvard University", "Paris, France", "Tableau", "German",
        "Cut report time from 2 days to 1 hour", "Forecasted demand for 300 stores",
        "AWS Certified, 2023", "Senior Vice President", "Kubernetes and Terraform",
    ],
)  # fmt: skip
def test_a_value_not_in_the_sources_is_invented(value: str) -> None:
    assert not SOURCE.has(value)


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("Data analyst who builds Power BI dashboards and automates reports.", True),
        ("Data analyst with dashboards for 120 stores at Cedar Retail.", True),
        ("Data analyst with 10 years of experience.", False),
        ("Data analyst who worked at Google and Amazon.", False),
        ("Analyst who cut reporting time from 2 days to 3 hours.", True),
        ("Analyst who saved $2M a year.", False),
    ],
)
def test_a_written_field_may_only_use_facts_given(text: str, ok: bool) -> None:
    assert SOURCE.written_from(text) is ok


def test_checked_drops_invented_values_and_keeps_given_ones() -> None:
    fields = fields_of(library.load("cv"))
    values = {
        **LINA_VALUES,
        "phone": "+961 3 999 888",  # not given
        "links": "linkedin.com/in/lina",  # not given
        "skills": ["SQL", "Tableau", "Python"],  # Tableau not given
    }
    result = checked(values, fields, SOURCE)
    assert result.values["full_name"] == "Lina Haddad"
    assert result.values["phone"] == "+961 70 123 456"  # found by pattern instead
    assert result.values["links"] is None
    assert result.values["skills"] == ["SQL", "Python"]
    assert any("Tableau" in d for d in result.dropped)


@pytest.mark.parametrize(
    "empty", [None, "", "null", "N/A", "unknown", "[phone]", "{{phone}}", "not given", "-"]
)
def test_an_empty_answer_is_no_value(empty: Any) -> None:
    fields = fields_of(library.load("cv"))
    result = checked({"links": empty}, fields, SOURCE)
    assert result.values["links"] is None


def test_an_invented_job_entry_loses_its_invented_parts() -> None:
    fields = fields_of(library.load("cv"))
    values = {
        "experience": [
            {
                "title": "CTO",
                "company": "Initech",
                "dates": "2010 - 2012",
                "achievements": ["Raised $5M"],
            }
        ]
    }
    result = checked(values, fields, SOURCE)
    assert result.values["experience"] == []


@pytest.mark.parametrize(
    ("source", "key", "found"),
    [
        ("Write to me at omar.saad@mail.com", "email", "omar.saad@mail.com"),
        ("call +44 20 7946 0958 any time", "phone", "+44 20 7946 0958"),
        ("see github.com/omar-saad", "links", "github.com/omar-saad"),
        ("two emails a@b.com and c@d.com", "email", None),
    ],
)
def test_emails_phones_links_found_by_pattern(source: str, key: str, found: str | None) -> None:
    fields = fields_of(library.load("cv"))
    result = checked({}, fields, Sources(source))
    assert result.values.get(key) == found


# --- putting the values in --------------------------------------------------------------------


def test_a_filled_cv_has_every_value_and_no_placeholder() -> None:
    document = lina_cv()
    shown = render.drawn(document)
    texts = " ".join(shown.texts())
    assert not PLACEHOLDER.search(texts)
    for value in (
        "Lina Haddad",
        "Cedar Retail",
        "Byblos Bank",
        "Trained 5 new hires",
        "Power BI",
        "French",
    ):
        assert value in texts


def test_repeating_groups_become_one_entry_each() -> None:
    document = lina_cv()
    experience = document.section("experience")
    assert experience is not None and [e.org for e in experience.entries] == [
        "Cedar Retail",
        "Byblos Bank",
    ]
    assert len(experience.entries[0].bullets) == 3
    skills = document.section("skills")
    assert skills is not None and skills.items == LINA_VALUES["skills"]


def test_what_nobody_gave_is_listed_and_not_drawn() -> None:
    document = lina_cv()
    assert document.fill is not None and "links" in document.fill.missing
    assert "{{links}}" in " ".join(document.texts())  # kept, to fill later
    assert "{{links}}" not in " ".join(render.drawn(document).texts())


def test_a_group_nobody_gave_drops_its_section() -> None:
    values = {**LINA_VALUES, "certifications": []}
    document = filled(library.load("cv"), values)
    assert render.drawn(document).section("certifications") is None
    assert document.fill is not None and "certifications" in document.fill.missing


def test_the_document_is_named_after_its_person() -> None:
    assert lina_cv().name == "CV - Lina Haddad"


@pytest.mark.parametrize("key", KEYS)
def test_every_template_filled_with_nothing_draws_no_placeholder(key: str, tmp_path: Path) -> None:
    document = filled(library.load(key), {})
    path = render.write(document, tmp_path / "d.md")
    assert "{{" not in path.read_text(encoding="utf-8")


def test_an_invoice_works_out_its_amounts_and_total() -> None:
    values = {
        "company_name": "Cedar Web",
        "client_name": "Byblos Bakery",
        "invoice_number": "INV-104",
        "items": [
            {
                "description": "Website design",
                "quantity": "1",
                "unit_price": "$1,200",
                "amount": None,
            },
            {
                "description": "Hosting (months)",
                "quantity": "12",
                "unit_price": "$15",
                "amount": None,
            },
        ],
    }
    document = filled(library.load("invoice"), values)
    table = document.section("items")
    assert table is not None and table.table is not None
    assert [row[3] for row in table.table.rows] == ["$1,200", "$180"]
    assert "$1,380" in " ".join(document.texts())


def test_arabic_values_are_kept_as_written() -> None:
    values = {"full_name": "لينا حداد", "headline": "محللة بيانات", "skills": ["بايثون", "SQL"]}
    document = filled(library.load("cv"), values)
    assert document.header.title == "لينا حداد"


# --- through the builder, with a scripted model ---------------------------------------------------


def test_make_document_fills_the_cv_from_the_request(tmp_path: Path) -> None:
    model = ScriptedModel([LINA_VALUES])
    result = builder(model).make_document(f"create a cv for {LINA}", tmp_path)
    assert result.state.role == "document"
    assert result.state.header.title == "Lina Haddad"
    assert "Skill: filling a template" in model.prompts[-1]
    assert "Lina Haddad" in model.prompts[-1]
    assert not unfilled(render.drawn(result.state))


def test_make_document_reports_what_was_missing(tmp_path: Path) -> None:
    result = builder(ScriptedModel([LINA_VALUES])).make_document(
        f"create a cv for {LINA}", tmp_path
    )
    assert "links" in result.reply


def test_make_document_drops_what_the_model_invented(tmp_path: Path) -> None:
    invented = {**LINA_VALUES, "headline": "Chief Data Officer", "skills": ["SQL", "Rust"]}
    result = builder(ScriptedModel([invented])).make_document(f"create a cv for {LINA}", tmp_path)
    texts = " ".join(result.state.texts())
    assert "Chief Data Officer" not in texts and "Rust" not in texts


def test_fill_a_template_file_makes_a_new_document_and_keeps_the_template(tmp_path: Path) -> None:
    made = builder(ScriptedModel([LINA_VALUES]))
    template = made.create_template("a cv template", tmp_path).path
    result = made.fill(template, [("Request", LINA)], tmp_path)
    assert result.path != template and template.is_file()
    assert made.state(template).role == "template"
    assert result.state.role == "document"


def test_fill_from_an_imported_document(tmp_path: Path) -> None:
    model = ScriptedModel([LINA_VALUES])
    result = builder(model).fill("cv", [("old_cv.docx", LINA)], tmp_path)
    assert "### old_cv.docx" in model.prompts[-1]
    assert result.state.header.title == "Lina Haddad"


def test_a_long_source_is_read_in_parts_and_merged(tmp_path: Path) -> None:
    first = {"full_name": "Lina Haddad", "skills": ["SQL"]}
    second = {"full_name": None, "email": "lina.haddad@example.com", "skills": ["Python", "SQL"]}
    model = ScriptedModel([first, second])
    long_text = LINA + "\n\n" + ("Notes. " * 1650)  # two parts: the CV, the notes
    result = builder(model).fill("cv", [("cv.txt", long_text)], tmp_path)
    assert len(model.prompts) == 2
    skills = result.state.section("skills")
    assert skills is not None and skills.items == ["SQL", "Python"]


def test_without_details_it_asks_for_them(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="details"):
        builder(ScriptedModel([{}])).fill("cv", [("Request", "  ")], tmp_path)


def test_without_a_model_filling_says_so(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="model"):
        builder().fill("cv", [("Request", LINA)], tmp_path)


def test_details_in_arabic_make_an_arabic_document(tmp_path: Path) -> None:
    values = {"full_name": "لينا حداد", "headline": "محللة بيانات", "skills": ["بايثون", "إكسل"]}
    source = "لينا حداد، محللة بيانات. المهارات: بايثون، إكسل"
    result = builder(ScriptedModel([values])).fill("cv", [("Request", source)], tmp_path)
    assert result.state.language == "ar"
    assert "المهارات" in [s.title for s in render.drawn(result.state).sections]


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        (
            "I am applying for the Backend Developer position at Nexa Labs, as I build APIs in Go.",
            True,
        ),
        ("I would welcome the chance to discuss Nexa Labs' goals.", True),
        ("I would welcome the chance to discuss Nexa Labs's goals.", True),
        ("I worked at Google before joining Nexa Labs.", False),
    ],
)
def test_a_word_at_the_end_of_a_sentence_or_with_an_apostrophe_is_the_same_word(
    text: str, ok: bool
) -> None:
    """The cover letter's opening and closing were dropped: "Labs." in the request was
    kept as "labs.", and "Labs'" did not match "labs" (eval run 1, fill-cover-1)."""
    given = Sources(
        "Omar applies for the Backend Developer job at Nexa Labs. He builds APIs in Go."
    )
    assert given.written_from(text) is ok


def test_a_language_someone_speaks_does_not_make_the_document_arabic(tmp_path: Path) -> None:
    """Night run (2026-11-09): "Languages: Arabic, English, French" in an English request
    made the CV Arabic; an Arabic document is named and answered in Arabic."""
    result = builder(ScriptedModel([LINA_VALUES])).make_document(
        f"create a cv for {LINA}", tmp_path
    )
    assert result.state.language != "ar" and result.state.name == "CV - Lina Haddad"
    arabic = builder(ScriptedModel([LINA_VALUES])).make_document(
        f"make an arabic cv for {LINA}", tmp_path
    )
    # Named after the Arabic CV of 2026-11-10 ("سيرة ذاتية"), in Arabic.
    assert arabic.state.name == "سيرة ذاتية - Lina Haddad"
    assert "الروابط" in arabic.reply and "links" not in arabic.reply


def test_arabic_values_written_from_english_sources_are_kept() -> None:
    """Night run D2 (2026-11-09): Arabic minutes from the English minutes_en came out
    empty -- every translated value was dropped as "not in the sources"."""
    sources = Sources(
        "MINUTES OF THE BOARD MEETING. Held in Beirut on 3 March 2024. The board approved "
        "the Beirut office budget of 12000 USD. Ali Haddad was appointed project manager."
    )
    assert sources.has("الموافقة على ميزانية مكتب بيروت بقيمة 12000 دولار")
    assert not sources.has("الموافقة على ميزانية بقيمة 50000 دولار")  # a figure not given
    arabic = Sources("اعمل لي سيرة ذاتية لعلي رحوي، بيعرف typescript")
    assert not arabic.has("Software Engineer at Google")  # Latin from Arabic: still checked


def test_a_tax_rate_is_worked_out_and_the_total_given() -> None:
    """Night run F2 (2026-11-09): «3 ساعات استشارة بـ 50 دولار للساعة وضريبة 11%» -- the
    invoice said "11%" for the tax and left the total empty."""
    values = {
        "client_name": "شركة الأرز",
        "items": [{"description": "استشارة", "quantity": "3", "unit_price": "50", "amount": None}],
        "tax": "11%",
    }
    text = " ".join(filled(library.load("invoice"), values).texts())
    assert "16.50 (11%)" in text and "166.50" in text and "{{total}}" not in text


def test_a_tool_said_plainly_is_kept_under_its_proper_name() -> None:
    """Night run C1 (2026-11-09): «بيعرف typescript و react و node» -- Node.js was dropped
    from the skills as "not in the sources"."""
    sources = Sources("بيعرف typescript و react و node و next")
    assert sources.has("Node.js") and sources.has("Next.js")
    assert not sources.has("Django")


def test_a_short_latin_line_in_an_arabic_document_sits_on_the_right(tmp_path: Path) -> None:
    """Night run C1: an Arabic CV's email and skills sat alone on the left."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    from offline_analyzer.builder.arabic import in_arabic

    state = in_arabic(library.load("cv"))
    state.header.title = "علي رحوي"
    state.header.details = ["alidarwish1221@gmail.com"]
    path = tmp_path / "cv.docx"
    render.write(state, path)
    line = next(p for p in Document(str(path)).paragraphs if p.text == "alidarwish1221@gmail.com")
    assert line.paragraph_format.alignment == WD_ALIGN_PARAGRAPH.RIGHT
