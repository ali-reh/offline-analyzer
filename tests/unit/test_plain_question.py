"""A question that is only a question is not sent to the model to be read first: that
reading took six seconds of every answer, eighteen of the first (Ali's test of the
archive, 2026-11-11)."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.services.assistant import Intent, Plan, _plain_question


def _asked(message: str) -> Plan:
    return Plan(Intent.ASK, message)


@pytest.mark.parametrize(
    "message",
    [
        "من شارك في التحركات بين 2010 و2015؟",
        "لماذا اعتصم سائقو النقل العام في طرابلس سنة 2011؟ و من هم المشاركين",
        "هل حصل اشكالات في تحركات سنة 2015",
        "وين مذكور منى فادي عقل؟",
        "ممكن شرح مفصل عن الحادثة؟",
        "who took part between 2010 and 2012?",
        "what is the rent in the lease?",
    ],
)
def test_a_question_and_nothing_more_is_plain(message: str) -> None:
    assert _plain_question(_asked(message), message, (), None)


@pytest.mark.parametrize(
    "message",
    [
        "ممكن تعملي تقرير عن التحركات؟",  # asks for a document to be made
        "هل يمكنك تحويل الجواب إلى ملف pdf؟",
        "can you make me a summary of the lease?",
        "can you export that as a word file?",
        "شو غيّرت؟",  # may be about the open document: the model's to read
        "ممكن تسألني كم سؤال قبل ما تبلش؟",
        "اكتب لي رسالة للبلدية",  # not said as a question at all
        "التحركات بين 2010 و2015",
    ],
)
def test_a_message_that_may_ask_for_more_is_left_to_the_model(message: str) -> None:
    assert not _plain_question(_asked(message), message, (), None)


def test_with_a_document_open_or_a_file_sent_the_model_reads_it() -> None:
    message = "من شارك في التحركات بين 2010 و2015؟"

    assert not _plain_question(_asked(message), message, (), "report.docx")
    assert not _plain_question(_asked(message), message, (("cv.pdf", Path("cv.pdf")),), None)


def test_what_the_rules_read_as_something_else_is_not_a_plain_question() -> None:
    message = "where is the lease?"

    assert not _plain_question(Plan(Intent.MAKE_DOCUMENT, message), message, (), None)
