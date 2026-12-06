"""Values written as a document writes them (Ali, 2026-11-09, chat "Create a cv inpo":
"Ali darwish is a proper name, the job title should be capitalized, the address should look
prettier"; "fill random content" asked what kind of content; "fix proper names and errors
on top" said it was already like that)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder import library, store, tidy
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import DocumentBuilder
from tests.builder_support import ScriptedModel

DETAILS = (
    "My details:\n- Full name: Ali darwish\n- Headline: software engineer\n"
    "- Email: Ali@Example.com\n- Phone: 71555136\n- Location: beirut lebanon\n"
    "- Links: no links"
)


@pytest.mark.parametrize(
    ("field", "typed", "written"),
    [
        ("full_name", "Ali darwish", "Ali Darwish"),
        ("full_name", "ALI DARWISH", "ALI DARWISH"),  # capitals typed on purpose: kept
        ("full_name", "mohamad al-hassan", "Mohamad Al-Hassan"),
        ("full_name", "sean o'neil", "Sean O'Neil"),
        ("full_name", "Lina McDonald", "Lina McDonald"),
        ("full_name", "علي رحوي", "علي رحوي"),
        ("headline", "software engineer", "Software Engineer"),
        ("headline", "vp of sales", "VP of Sales"),
        ("headline", "senior ui/ux designer", "Senior UI/UX Designer"),
        ("headline", "iOS developer", "iOS developer"),  # typed with capitals: kept
        ("experience.title", "phd researcher", "PhD Researcher"),
        ("location", "beirut lebanon", "Beirut, Lebanon"),
        ("location", "new york usa", "New York, USA"),
        ("location", "Achrafieh, Lebanon", "Achrafieh, Lebanon"),
        ("email", "Ali@Example.com", "ali@example.com"),
        ("phone", "71555136", "71555136"),
        ("links", "no links", None),
        ("links", "none", None),
        ("links", "n/a", None),
        ("project", "the inventory app", "the inventory app"),  # not a name
    ],
)
def test_a_value_is_written_as_a_document_writes_it(field: str, typed: str, written: Any) -> None:
    assert tidy.value_for(field, typed) == written


def test_groups_are_tidied_row_by_row() -> None:
    found = tidy.values(
        {
            "full_name": "ali darwish",
            "links": "none",
            "experience": [
                {"title": "data analyst", "company": "byblos bank", "location": "jounieh lebanon"}
            ],
            "skills": ["Python", "no"],
        }
    )
    assert found["full_name"] == "Ali Darwish" and "links" not in found
    assert found["experience"][0] == {
        "title": "Data Analyst",
        "company": "Byblos Bank",
        "location": "Jounieh, Lebanon",
    }
    assert found["skills"] == ["Python"]


def _empty_cv(tmp_path: Path, model: ScriptedModel | None = None) -> tuple[DocumentBuilder, Path]:
    """A CV made with nothing given, as "create a cv" made it."""
    builder = DocumentBuilder(model, counter=EstimatedPages())
    state = library.load("cv")
    state.role = "document"
    path = tmp_path / "CV.docx"
    builder._saved(path, store.Record(state), "")
    return builder, path


def test_the_details_box_answers_are_tidied_and_a_no_is_left_out(tmp_path: Path) -> None:
    builder, path = _empty_cv(tmp_path)
    result = builder.edit(path, DETAILS)
    assert result.changed
    header = builder.state(path).header
    assert header.title == "Ali Darwish"
    assert header.subtitle == "Software Engineer"
    assert header.details == ["ali@example.com", "71555136", "Beirut, Lebanon"]
    assert "Links: left out" in result.done


def test_fix_the_proper_names_tidies_what_is_on_top(tmp_path: Path) -> None:
    builder, path = _empty_cv(tmp_path)
    state = builder.state(path)
    state.header.title, state.header.subtitle = "Ali darwish", "software engineer"
    state.header.details = ["ali@example.com", "71555136", "beirut lebanon", "no links"]
    builder._saved(path, store.Record(state), "")
    result = builder.edit(path, "fix proper names and errors on top")
    assert result.changed
    header = builder.state(path).header
    assert (header.title, header.subtitle) == ("Ali Darwish", "Software Engineer")
    assert header.details == ["ali@example.com", "71555136", "Beirut, Lebanon"]
    again = builder.edit(path, "capitalize the job title")
    assert not again.changed and "already" in again.reply


@pytest.mark.parametrize(
    "request_",
    ["fix the address so it looks prettier", "the job title should be capitalized"],
)
def test_other_ways_of_asking_tidy_too(tmp_path: Path, request_: str) -> None:
    builder, path = _empty_cv(tmp_path)
    state = builder.state(path)
    state.header.subtitle = "software engineer"
    state.header.details = ["beirut lebanon"]
    builder._saved(path, store.Record(state), "")
    assert builder.edit(path, request_).changed


def test_a_correction_with_its_value_is_not_a_tidy(tmp_path: Path) -> None:
    from offline_analyzer.builder.service import _A_NEW_VALUE, _TIDY_ASKED

    asked = "correct the name to Lina Haddad"
    assert not (_TIDY_ASKED.search(asked) and not _A_NEW_VALUE.search(asked))
    assert not _TIDY_ASKED.search("capitalize the headings")


NOTES = (
    "Ali Darwish, Software Engineer in Beirut, Lebanon. Summary: Software engineer who builds "
    "web applications in Python and React for retail clients. Experience: Software Engineer at "
    "Cedar Labs, Beirut, 2021 - Present: built an ordering app used by 40 stores; cut page "
    "load time by 35%. Junior Developer at Byblos Soft, 2019 - 2021: wrote billing services "
    "in Python. Education: BSc Computer Science, Antonine University, 2019. Skills: Python, "
    "React, SQL. Languages: Arabic, English."
)


def _sample_model(prompt: str) -> Any:
    if "NOTES" in prompt:
        return {"notes": NOTES}
    return {
        "summary": (
            "Software engineer who builds web applications in Python and React for retail clients."
        ),
        "experience": [
            {
                "title": "Software Engineer",
                "company": "Cedar Labs",
                "location": "Beirut",
                "dates": "2021 - Present",
                "achievements": ["built an ordering app used by 40 stores"],
            }
        ],
        "skills": ["Python", "React", "SQL"],
    }


def test_fill_random_content_fills_the_empty_parts_without_asking(tmp_path: Path) -> None:
    model = ScriptedModel(_sample_model)
    builder, path = _empty_cv(tmp_path, model)
    builder.edit(path, DETAILS)
    result = builder.edit(path, "fill random content")
    assert result.changed, result.reply
    assert "made-up" in result.reply and not result.question
    state = builder.state(path)
    assert state.header.title == "Ali Darwish"  # the person's own details kept
    assert "summary" not in state.placeholders()
    experience = next(s for s in state.sections if s.repeat is None and s.entries)
    assert experience.entries[0].org == "Cedar Labs"
    assert "Ali Darwish" in model.prompts[0]  # the sample is written around them


@pytest.mark.parametrize(
    "message",
    [
        "fill random content",
        "fix proper names and errors on top",
        "make the address look prettier",
        "the job title should be capitalized",
        "fill it with fake info",
    ],
)
def test_said_with_a_cv_open_it_goes_to_the_cv(tmp_path: Path, message: str) -> None:
    from offline_analyzer.services.assistant import Assistant, Intent

    cv = tmp_path / "CV (5).docx"
    cv.write_bytes(b"x")
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])  # type: ignore[arg-type]
    assistant.set_artifacts(lambda: [("CV (5)", cv)])
    assert assistant.plan(message, current=str(cv)).intent is Intent.CHANGE_ARTIFACT


# --- proper names of tools, months and dates (2026-11-09, the certificate) -----------------


@pytest.mark.parametrize(
    ("typed", "written"),
    [
        (
            "making an e commerce website using typescript node next and react",
            "making an e-commerce website using TypeScript, Node.js, Next.js and React",
        ),
        ("Built with react and node", "Built with React and Node.js"),
        ("python, django and postgresql", "Python, Django and PostgreSQL"),
        ("excel, power bi and sql", "Excel, Power BI and SQL"),
        ("see you next week", "see you next week"),
        ("we react to changes", "we react to changes"),
        ("I excel at teamwork", "I excel at teamwork"),
        ("with express shipping", "with express shipping"),
        ("TypeScript and React", "TypeScript and React"),
    ],
)
def test_tools_are_written_by_their_proper_names(typed: str, written: str) -> None:
    assert tidy.proper_words(typed) == written


def test_a_skill_alone_is_a_tool_and_fields_are_written_as_documents_write_them() -> None:
    found = tidy.values(
        {
            "skills": ["node", "next js", "teamwork"],
            "date": "from january 2026 to march 2026",
            "certificate_type": "completion",
            "signer_name": "ali darwish",
            "signer_title": "software lead",
            "organization": "cog developers",
        }
    )
    assert found["skills"] == ["Node.js", "Next.js", "teamwork"]
    assert found["date"] == "January \u2013 March 2026"
    assert (found["certificate_type"], found["signer_title"]) == ("Completion", "Software Lead")
    assert (found["signer_name"], found["organization"]) == ("Ali Darwish", "Cog Developers")
    assert tidy.value_for("date", "january 2025 to march 2026") == "January 2025 \u2013 March 2026"
    assert tidy.value_for("date", "9 may 2026") == "9 May 2026"


def test_a_period_is_not_awarded_on() -> None:
    period = "Awarded on January \u2013 March 2026 by Cog Developers"
    assert tidy.after_fill(period) == "Awarded January \u2013 March 2026 by Cog Developers"
    assert tidy.after_fill("Awarded on 9 May 2026 by X") == "Awarded on 9 May 2026 by X"


def test_a_line_written_with_proper_tool_names_is_kept() -> None:
    from offline_analyzer.builder.fill import Sources

    sources = Sources("an intern who made a website using typescript node next and react")
    assert sources.written_from("For building a website with TypeScript, Node.js and Next.js.")
    assert not sources.written_from("For building a website with Angular at Google.")


def test_a_certificate_asked_to_thank_them_does(tmp_path: Path) -> None:
    def model(prompt: str) -> Any:
        return {
            "recipient_name": "John Doe",
            "achievement": "For building an e-commerce website with TypeScript and React.",
        }

    builder = DocumentBuilder(ScriptedModel(model))
    made = builder.make_document(
        "a certificate for an intern named john doe who made an e commerce website using "
        "typescript and react, and thank him",
        tmp_path,
    )
    line = builder.state(made.path).section("achievement").paragraphs[0]  # type: ignore[union-attr]
    assert line.endswith("Thank you for your dedication and hard work.")


def test_my_own_info_leaves_out_only_the_line_that_is_the_name(tmp_path: Path) -> None:
    from offline_analyzer.builder.service import _person_left_out

    template = library.load("cv")
    document = template.model_copy(deep=True)
    document.header.title = "Data Analyst"  # the model put the headline where the name goes
    document.header.subtitle = "Data Analyst with 8 years of experience"
    _person_left_out(document, template)
    assert document.header.title == "{{full_name}}"
    assert document.header.subtitle == "Data Analyst with 8 years of experience"
