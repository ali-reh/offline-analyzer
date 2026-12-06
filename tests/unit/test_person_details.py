"""The person's own name and details, changed with common sense (Ali, 2026-11-09, chat "Cv
with random content but my own info"):

- "change the name and put ali darwish" renamed the Summary heading;
- "change the email into alidarwish1221@gmail.com" failed with "no value given for {{email}}";
- "email alidarwish1221@gmail.com" was answered "I cannot assist with sending emails";
- "a cv with random content but my own info" came back as Elena Martinez's;
- "change the content to a software engineer's content" swapped words one by one.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder import header_words, store
from offline_analyzer.builder.service import DocumentBuilder, _short
from tests.builder_support import ScriptedModel, built_cv

# --- what is said -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "field", "value"),
    [
        ("change the name and put ali darwish", "name", "Ali Darwish"),
        ("change the name of the person to ali darwish", "name", "Ali Darwish"),
        ("my name is Ali Darwish", "name", "Ali Darwish"),
        ("put ali darwish as the name", "name", "Ali Darwish"),
        ("change the email into alidarwish1221@gmail.com", "email", "alidarwish1221@gmail.com"),
        ("email alidarwish1221@gmail.com", "email", "alidarwish1221@gmail.com"),
        ("alidarwish1221@gmail.com", "email", "alidarwish1221@gmail.com"),
        (
            "the email elena.martinez...... make it alidarwish1221@gmai.com",
            "email",
            "alidarwish1221@gmai.com",
        ),
        ("phone +961 70 123 456", "phone", "+961 70 123 456"),
        ("change my number to 71555136", "phone", "71555136"),
        ("change the address to achrafieh beirut", "location", "Achrafieh Beirut"),
        ("change the job title to software engineer", "headline", "Software Engineer"),
    ],
)
def test_the_persons_details_are_read(said: str, field: str, value: str) -> None:
    found = header_words.said(said)
    assert found is not None and found[:2] == (field, value)


@pytest.mark.parametrize(
    "said",
    [
        "change the name of the summary section to Profile",
        "name the section Profile",
        "make the name bold",
        "the name is wrong",
        "address the letter to the manager",
        "place the chart under the table",
        "set the number of columns to 2",
        "change the name",
        "what is my email?",
        "change the company name to Cedar Labs",
    ],
)
def test_other_things_said_are_not_a_detail(said: str) -> None:
    assert header_words.said(said) is None


# --- made where the document writes them ---------------------------------------------------


def test_change_the_name_changes_the_persons_name_not_a_heading(tmp_path: Path) -> None:
    builder, path = built_cv(tmp_path)
    titles = [s.title for s in builder.state(path).sections]
    result = builder.edit(path, "change the name and put ali darwish")
    assert result.changed
    state = builder.state(path)
    assert state.header.title == "Ali Darwish"
    assert [s.title for s in state.sections] == titles


def test_the_email_is_replaced_and_a_mistyped_domain_written_right(tmp_path: Path) -> None:
    builder, path = built_cv(tmp_path)
    result = builder.edit(path, "the email lina.haddad...... make it alidarwish1221@gmai.com")
    assert result.changed
    details = builder.state(path).header.details
    assert "alidarwish1221@gmail.com" in details and "lina.haddad@example.com" not in details
    assert any("gmail.com" in line and "mistyped" in line for line in result.done)
    again = builder.edit(path, "email alidarwish1221@gmail.com")
    assert not again.changed and "already" in again.reply


def test_the_job_title_changes_the_line_under_the_name_only(tmp_path: Path) -> None:
    builder, path = built_cv(tmp_path)
    jobs = [e.title for e in builder.state(path).sections[1].entries]
    assert builder.edit(path, "change the job title to software engineer").changed
    state = builder.state(path)
    assert state.header.subtitle.startswith("Software Engineer")
    assert [e.title for e in state.sections[1].entries] == jobs


def test_the_phone_and_the_address_are_replaced(tmp_path: Path) -> None:
    builder, path = built_cv(tmp_path)
    builder.edit(path, "phone 71555136")
    builder.edit(path, "change the address to achrafieh, beirut")
    details = builder.state(path).header.details
    assert "71555136" in details and "Achrafieh, Beirut" in details
    assert "+961 70 123 456" not in details and "Beirut, Lebanon" not in details


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("email alidarwish1221@gmail.com", "CHANGE_ARTIFACT"),
        ("change the name and put ali darwish", "CHANGE_ARTIFACT"),
        ("alidarwish1221@gmail.com", "CHANGE_ARTIFACT"),
        ("send an email to alidarwish1221@gmail.com", "ASK"),
    ],
)
def test_said_with_a_cv_open_a_detail_goes_to_the_cv(
    tmp_path: Path, message: str, intent: str
) -> None:
    from offline_analyzer.services.assistant import Assistant

    cv = tmp_path / "CV - Elena Martinez.docx"
    cv.write_bytes(b"x")
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])  # type: ignore[arg-type]
    assistant.set_artifacts(lambda: [("CV - Elena Martinez", cv)])
    assert assistant.plan(message, current=str(cv)).intent.name == intent


# --- made up, but theirs --------------------------------------------------------------------

NOTES = (
    "Headline: Full Stack Developer. Summary: Developer who builds web applications in Python "
    "and React. Experience: Senior Developer at Skyline Systems, Beirut, 2021 - Present: built "
    "an ordering app used by 40 stores; cut page load time by 35%. Education: BSc Computer "
    "Science, American University of Beirut, 2017. Skills: Python, React, SQL. Languages: "
    "English (fluent), Arabic (native)."
)
VALUES = {
    "full_name": "Elena Martinez",  # the model's own invention: never kept
    "headline": "Full Stack Developer",
    "summary": "Developer who builds web applications in Python and React.",
    "experience": [
        {
            "title": "Senior Developer",
            "company": "Skyline Systems",
            "location": "Beirut",
            "dates": "2021 - Present",
            "achievements": ["built an ordering app used by 40 stores"],
        }
    ],
    "skills": ["Python", "React", "SQL"],
}


def _sample_model(prompt: str) -> Any:
    return {"notes": NOTES + " Elena Martinez."} if "NOTES" in prompt else VALUES


def test_a_sample_with_my_own_info_leaves_my_details_to_ask(tmp_path: Path) -> None:
    request = "write me a cv with random content but my own info"
    assert DocumentBuilder.wants_own_details(request)
    assert not DocumentBuilder.wants_own_details("make me a sample cv")
    model = ScriptedModel(_sample_model)
    builder = DocumentBuilder(model)
    made = builder.make_document(request, tmp_path)
    state = builder.state(made.path)
    assert state.header.title == "{{full_name}}"
    assert "Elena" not in " ".join(state.texts())
    assert state.fill is not None and {"full_name", "email", "phone"} <= set(state.fill.missing)
    assert state.section("experience").entries[0].org == "Skyline Systems"  # type: ignore[union-attr]
    assert "left for you" in made.reply
    assert "OUT" in model.prompts[0]  # the notes were asked without a person in them


def test_another_job_rewrites_a_sample_and_keeps_the_person(tmp_path: Path) -> None:
    model = ScriptedModel(_sample_model)
    builder = DocumentBuilder(model)
    made = builder.make_document("a cv with fake content", tmp_path)
    record = store.load(made.path)
    assert record is not None
    record.state.header.title = "Ali Darwish"
    record.state.header.details = ["alidarwish1221@gmail.com", "Beirut, Lebanon"]
    builder._saved(made.path, record, "")
    result = builder.edit(made.path, "change the content to a software engineer's content")
    assert result.changed and "Software Engineer" in result.reply
    header = builder.state(made.path).header
    assert header.title == "Ali Darwish"
    assert header.details == ["alidarwish1221@gmail.com", "Beirut, Lebanon"]  # no {{links}} back
    assert "Ali Darwish" in model.prompts[-2]  # the new notes are written around them


def test_another_job_on_a_real_cv_invents_nothing(tmp_path: Path) -> None:
    from tests.builder_support import LINA_VALUES

    model = ScriptedModel(lambda prompt: LINA_VALUES)
    builder, path = built_cv(tmp_path, model)
    builder.edit(path, "change the content to a software engineer's content")
    assert "invent nothing" in model.prompts[-1]


def test_a_reply_is_cut_at_a_word() -> None:
    line = "Replaced 'elena.martinez@email.com' with 'alidarwish1221@gmail.com' (1 place)"
    assert _short(line) == line
    cut = _short("Line under the title 'Data Analyst with 6 years of experience in healthcare'", 50)
    assert cut.endswith("…") and not cut[:-1].endswith(("(", "'", " "))


# --- chat "Cv writing help" (2026-11-09): phone added not replaced, the email not read ------


@pytest.mark.parametrize(
    ("said", "field", "value"),
    [
        ("alidarwish1221@gmail.com is the new email", "email", "alidarwish1221@gmail.com"),
        ("ali darwish is my name", "name", "Ali Darwish"),
        ("replace the current email with alidarwish1221", "email", "alidarwish1221"),
        ("replace the phone number with -- +961 71555136", "phone", "+961 71555136"),
        (
            "use alidarwish1221@gmail.com instead of the old email",
            "email",
            "alidarwish1221@gmail.com",
        ),
        ("software engineer", "headline", "Software Engineer"),
        ("i am a senior ui/ux designer", "headline", "Senior UI/UX Designer"),
    ],
)
def test_more_ways_of_saying_a_detail(said: str, field: str, value: str) -> None:
    found = header_words.said(said)
    assert found is not None and found[:2] == (field, value)


@pytest.mark.parametrize(
    "said", ["make it the lead", "add the assistant", "the project manager will review it"]
)
def test_an_instruction_is_no_job_title(said: str) -> None:
    assert header_words.said(said) is None


def test_a_number_written_with_a_bracket_is_replaced_and_kept_once(tmp_path: Path) -> None:
    builder, path = built_cv(tmp_path)
    state = builder.state(path)
    state.header.details = ["emily@email.com", "(555) 123-4567", "Portland, Oregon"]
    builder._saved(path, store.Record(state), "")
    builder.edit(path, "replace the phone number with -- +961 71555136")
    assert builder.state(path).header.details == [
        "emily@email.com",
        "+961 71555136",
        "Portland, Oregon",
    ]
    state = builder.state(path)
    state.header.details = ["emily@email.com", "(555) 123-4567", "+961 71555136"]
    builder._saved(path, store.Record(state), "")  # added before, beside the old one
    builder.edit(path, "replace the phone number with +961 71555136")
    assert builder.state(path).header.details == ["emily@email.com", "+961 71555136"]


def test_an_email_without_its_domain_is_asked_for_or_found_in_the_chat(tmp_path: Path) -> None:
    from offline_analyzer.services.assistant import Assistant

    builder, path = built_cv(tmp_path)
    reply = builder.edit(path, "replace the current email with alidarwish1221")
    assert not reply.changed and "@" in reply.reply and "whole" in reply.reply
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])  # type: ignore[arg-type]
    assistant.set_artifacts(lambda: [("CV", path)])
    said = [{"role": "user", "content": "alidarwish1221@gmail.com is the new email"}]
    plan = assistant.plan(
        "replace the current email with alidarwish1221",
        said,  # type: ignore[arg-type]
        current=str(path),
    )
    assert plan.brief == "change the email to alidarwish1221@gmail.com"


def test_a_job_title_alone_with_a_cv_open_is_its_job_title(tmp_path: Path) -> None:
    builder, path = built_cv(tmp_path)
    assert builder.edit(path, "software engineer").changed
    assert builder.state(path).header.subtitle.startswith("Software Engineer")


def test_change_the_role_into_another_job_is_a_new_role() -> None:
    from offline_analyzer.builder.service import _ROLE_CHANGED

    found = _ROLE_CHANGED.search("change the role into a software engineer")
    assert found is not None and found.group("role") == "software engineer"


# --- said in Arabic (2026-11-09, the Arabic test prompts) -----------------------------------


@pytest.mark.parametrize(
    ("said", "field", "value"),
    [
        ("غيّر الاسم لعلي رحوي", "name", "علي رحوي"),
        ("غير الاسم إلى لينا حداد", "name", "لينا حداد"),
        ("اسمي علي رحوي", "name", "علي رحوي"),
        ("الإيميل الجديد alidarwish1221@gmai.com", "email", "alidarwish1221@gmai.com"),
        ("رقم الهاتف +961 71555136", "phone", "+961 71555136"),
        ("المسمى الوظيفي مهندس برمجيات أول", "headline", "مهندس برمجيات أول"),
        ("غير الوظيفة لمطور ويب", "headline", "مطور ويب"),
        ("عنواني بيروت، لبنان", "location", "بيروت، لبنان"),
    ],
)
def test_details_said_in_arabic(said: str, field: str, value: str) -> None:
    found = header_words.said(said)
    assert found is not None and found[:2] == (field, value)


@pytest.mark.parametrize(
    "said",
    [
        "غيّر اسم القسم إلى الخبرات",
        "حط الاسم بالنص وكبّر خطه",  # where the name goes, not a new name (2026-11-09)
        "خلي الاسم بلون أزرق",
        "احذف قسم المهارات",
        "ابعث ايميل على x@y.com",
        "اتصل على الرقم 71555136",
    ],
)
def test_other_things_said_in_arabic_are_not_a_detail(said: str) -> None:
    assert header_words.said(said) is None
