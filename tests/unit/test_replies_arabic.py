# ruff: noqa: E501
"""The chat's replies in Arabic for Arabic messages (the night run, 2026-11-09: "Done:
{{phone}} = '+961 ...'. Still missing: headline, location" to an Arabic CV)."""

from __future__ import annotations

from offline_analyzer.services.replies import in_language


def test_a_field_change_and_what_is_missing_are_said_in_arabic() -> None:
    said = in_language(
        "Done: phone set to '+961 71555136'. It is 1 page. Still missing: headline, location.",
        True,
    )
    assert (
        said
        == "تمّ: «الهاتف» أصبح «+961 71555136». عدد الصفحات: 1. ما زال ناقصًا: المسمى المهني، الموقع."
    )


def test_the_change_log_is_framed_in_arabic() -> None:
    assert (
        in_language("Nothing has been changed since it was made.", True)
        == "لم يتغيّر شيء منذ إنشائه."
    )
    assert in_language("The changes so far, newest last:\n2. x", True).startswith(
        "التغييرات حتى الآن"
    )


def test_english_stays_english() -> None:
    text = "Done: phone set to '+961 71555136'."
    assert in_language(text, False) == text


def test_an_arabic_documents_changes_are_listed_in_the_persons_words(tmp_path) -> None:
    import copy

    from tests.builder_support import LINA_VALUES, ScriptedModel, builder

    values = copy.deepcopy(LINA_VALUES)
    values["phone"] = None
    made_by = builder(ScriptedModel([values]))
    made = made_by.make_document("اعمل لي سيرة ذاتية بالعربي لعلي رحوي", tmp_path)
    first = made_by.edit(made.path, "رقم الهاتف +961 71555136")
    second = made_by.edit(first.path or made.path, "خلّي العناوين لونها كحلي")
    assert made_by.changes(second.path or made.path) == (
        "التغييرات حتى الآن، الأحدث في الآخر:\n1. «رقم الهاتف +961 71555136»\n2. «خلّي العناوين لونها كحلي»"
    )


def test_the_builders_change_lines_are_said_in_arabic() -> None:
    said = in_language(
        "Done: Added the section 'التحديات والحلول'; Heading font Calibri -> Arial. Still empty: Date.",
        True,
    )
    assert (
        said
        == "تمّ: أضفت قسم «التحديات والحلول»؛ خط العناوين: Calibri ← Arial. ما زال ناقصًا: التاريخ."
    )


def test_an_arabic_section_is_added_to_a_document_the_model_wrote(tmp_path) -> None:
    """Night run A2 (2026-11-09): «ضيف قسم عن التحديات والحلول» failed ('NoneType' object
    has no attribute 'strip' -- the Arabic topic was caught under another name)."""
    from offline_analyzer.builder import library, store
    from offline_analyzer.builder.arabic import in_arabic
    from offline_analyzer.builder.measure import EstimatedPages
    from offline_analyzer.builder.service import DocumentBuilder
    from tests.builder_support import ScriptedModel

    state = in_arabic(library.load("report"))
    state.role = "document"

    def drafted(prompt: str) -> dict:
        return {
            "section": {
                "title": "التحديات والحلول",
                "kind": "text",
                "paragraphs": ["أبرز التحديات الكلفة."],
            }
        }

    builder = DocumentBuilder(ScriptedModel(drafted), counter=EstimatedPages())
    path = tmp_path / "r.docx"
    builder._saved(path, store.Record(state), "")
    result = builder.edit(path, "ضيف قسم عن التحديات والحلول")
    titles = [s.title for s in builder.state(result.path or path).sections]
    assert result.changed and titles[-2:] == ["التحديات والحلول", "الخاتمة"]


def test_already_so_is_said_in_arabic() -> None:
    """5-after C2 (2026-11-09): «هو كذلك أصلًا: The phone already says '+961 71555136'.»"""
    said = in_language("It is already like that: The phone already says '+961 71555136'.", True)
    assert said == "هو كذلك أصلًا: «الهاتف» فيه «+961 71555136» أصلًا."
