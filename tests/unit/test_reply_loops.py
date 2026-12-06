"""A reply that goes round in a circle is stopped where it began to: asked for every
sit-in, the model wrote the same nine paragraphs ten times, for thirty-nine minutes
(Ali's test of the archive, 2026-11-11)."""

from __future__ import annotations

import json

from offline_analyzer.llm.loops import Repeats, without_circle
from offline_analyzer.llm.ollama import _streamed

A = "اعتصام لجنة الأساتذة المتعاقدين في النبطية في 13 كانون الثاني 2009، عدد الأسماء 61 [6]."
B = "وقفة احتجاجية رابطة المتقاعدين في حلبا في 27 حزيران 2009، عدد الأسماء 123 [2]."
C = "اعتصام حملة الكهرباء للجميع في صور في 25 تشرين الثاني 2012، عدد الأسماء 67 [9]."


def _fed(text: str, size: int = 7) -> Repeats:
    watch = Repeats()
    for at in range(0, len(text), size):
        if watch.feed(text[at : at + size]):
            break
    return watch


def test_the_third_coming_of_a_line_stops_the_reply_and_one_round_is_kept() -> None:
    round_ = f"{A}\n\n{B}\n\n{C}\n\n"

    watch = _fed("المقدمة.\n\n" + round_ * 6)

    assert watch.looping
    assert watch.kept() == ("المقدمة.\n\n" + round_).rstrip()


def test_an_answer_that_says_a_thing_twice_is_left_alone() -> None:
    text = f"{A}\n{B}\n{A}\n{C}\n"

    assert not _fed(text).looping
    assert without_circle(text) == text


def test_short_lines_and_table_rules_may_repeat() -> None:
    text = "- نعم\n" * 12 + "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n" * 5

    assert not _fed(text).looping


def test_a_numbered_list_counting_on_is_still_a_circle() -> None:
    text = "".join(f"{n}. {A}\n" for n in range(1, 9))

    watch = _fed(text)

    assert watch.looping and watch.kept() == f"1. {A}"


def test_one_endless_line_is_cut_after_its_first_round() -> None:
    sentence = (
        "وقد تركزت الكلمات على ارتفاع سعر الوقود والمطالبة بلقاء رئيس البلدية في أقرب وقت ممكن. "
    )
    watch = _fed("بداية الجواب. " + sentence * 40)

    assert watch.looping
    assert watch.kept() == ("بداية الجواب. " + sentence).rstrip()


def test_what_the_rounds_before_said_counts() -> None:
    """A carried-on answer: the circle is told from all of it, not from this round."""
    watch = Repeats(f"{A}\n{B}\n{A}\n{B}\n")

    assert not watch.looping
    assert watch.feed(f"{A}\n")
    assert watch.kept() == f"{A}\n{B}"


def test_the_stream_is_left_as_soon_as_the_reply_goes_round() -> None:
    round_ = f"{A}\n{B}\n{C}\n"
    events = [
        json.dumps({"message": {"content": piece}}).encode()
        for piece in (round_ * 20).splitlines(keepends=True)
    ]
    read: list[bytes] = []

    def lines():  # type: ignore[no-untyped-def]
        for event in events:
            read.append(event)
            yield event

    heard: list[str] = []
    text, stopped = _streamed(lines(), heard.append)

    assert stopped == "loop"
    assert text == round_.rstrip()
    assert len(read) == 7  # two rounds and the line that came a third time: no more read
