# ruff: noqa: RUF001
"""The difference worked out when the answer gave both figures and stopped
(services/difference.py; the history benchmark, 2026-11-11)."""

from __future__ import annotations

from offline_analyzer.services.difference import with_difference

ASKED = "كم زاد عدد المدارس الرسمية ببيروت بين سنة 1886 وسنة 1914؟"


def test_the_two_figures_are_subtracted_and_marked_as_calculated() -> None:
    reply = "زاد عدد المدارس الرسمية ببيروت من 153 مدرسة في سنة 1886 إلى 359 مدرسة في سنة 1914 [1]."

    out = with_difference(ASKED, reply, "ar")

    assert out.startswith(reply)
    assert "359 − 153 = 206" in out
    assert "محسوب" in out


def test_arabic_indic_digits_and_thousands() -> None:
    reply = "ارتفعت الإيرادات من ٤٬٩٢٩٬٠٠٠ جنيه سنة ١٨٦٢ إلى ١٠٬٧٧٢٬٦١١ جنيها سنة ١٨٧٦ [2]."

    out = with_difference("بكم زادت إيرادات الحكومة المصرية؟", reply, "ar")

    assert "10,772,611 − 4,929,000 = 5,843,611" in out


def test_english() -> None:
    out = with_difference(
        "How much did the number of schools increase?", "It rose from 153 to 359 [1].", "en"
    )

    assert out.endswith("The difference: 359 − 153 = 206 (calculated, not stated in the document).")


def test_years_are_not_subtracted() -> None:
    reply = "زاد العدد من سنة 1886 إلى سنة 1914 زيادة كبيرة [1]."

    assert with_difference(ASKED, reply, "ar") == reply


def test_a_difference_already_given_is_not_repeated() -> None:
    reply = "زاد من 153 إلى 359، أي بزيادة 206 مدارس [1]."

    assert with_difference(ASKED, reply, "ar") == reply


def test_only_when_the_question_asks_how_much_it_changed() -> None:
    reply = "ارتفع العدد من 153 إلى 359 [1]."

    assert with_difference("ما عدد المدارس الرسمية ببيروت سنة 1914؟", reply, "ar") == reply


def test_two_ranges_are_left_alone() -> None:
    reply = "زاد من 153 إلى 359 [1]، وزاد عدد التلاميذ من 4000 إلى 9000 [2]."

    assert with_difference(ASKED, reply, "ar") == reply
