"""A list over a period, or of the rows that hold a name, is read from every row of the
documents' tables: the model says which table and column, the program reads the rows
(services/records.py; Ali, 2026-11-11: "each question can return thousands of names")."""

# ruff: noqa: RUF001
from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    ChatTrace,
    Chunk,
    ContextChunk,
    ExtractedPage,
    SearchFilters,
)
from offline_analyzer.search.filters import where_clause
from offline_analyzer.search.retrieval import _taking_turns
from offline_analyzer.services.chat_router import asks_where_named
from offline_analyzer.services.chat_service import ChatService
from offline_analyzer.services.records import LISTED_IN_CHAT, RecordAnswers, tables_in
from offline_analyzer.storage.sqlite.record_repository import SqliteRecordStore
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository
from tests.fakes import FakeChatModel
from tests.unit.test_chat_router import RoutingFakeModel, make_document
from tests.unit.test_chat_service import FakeRetriever

_LIST = "الرقم | الاسم | الصفة | مكان السكن"
_DOCUMENTS = {
    "d1": (
        "كشف المشاركين مسيرة لجنة المزارعين في بعلبك 12 آذار 2010",
        f"التاريخ: 12 آذار 2010\nالتحرك: مسيرة في بعلبك\n{_LIST}\n"
        "1 | سامر خليل الحلبي | منظم | بعلبك\n2 | ليلى نادر شاهين | مشارك | بعلبك\n"
        "3 | وليد فادي نصار | خطيب | زحلة",
    ),
    "d2": (
        "كشف المشاركين اعتصام رابطة المتقاعدين في صيدا 5 أيار 2011",
        f"التاريخ: 5 أيار 2011\nالتحرك: اعتصام في صيدا\n{_LIST}\n"
        "1 | رنا طارق بدران | منظم | صيدا\n2 | سامر خليل الحلبي | مشارك | بعلبك\n"
        "3 | ليلى نادر شاهين | مشارك | بعلبك",
    ),
    "d3": (
        "كشف المشاركين مسيرة في صيدا 9 حزيران 2014",
        f"التاريخ: 9 حزيران 2014\n{_LIST}\n1 | هبة مروان فرحات | منظم | صيدا\n"
        "2 | سامر خليل الحلبي | مشارك | بعلبك",
    ),
    "d4": (
        "إشعار بتنظيم مسيرة 8 آذار 2010",
        "التاريخ: 8 آذار 2010\nالاسم | الهاتف\nسامر خليل الحلبي | 03-111111",
    ),
    "d5": (
        "ملخص شهري للتحركات آذار 2010",
        "الفترة: من 1 آذار 2010 إلى 31 آذار 2010\nتاريخ التحرك | المدينة | المنسّق\n"
        "12 آذار 2010 | بعلبك | سامر خليل الحلبي\n20 آذار 2010 | صيدا | رنا طارق بدران",
    ),
    "d6": ("محضر اجتماع 3 شباط 2010", "التاريخ: 3 شباط 2010\nحضر الاجتماع سامر خليل الحلبي."),
}


def _plan(
    table: str, column: str = "", limits: Sequence[str] = (), names: Sequence[str] = ()
) -> str:
    return json.dumps(
        {"table": table, "column": column, "limits": list(limits), "names": list(names)},
        ensure_ascii=False,
    )


def _library(
    settings: Settings, reply: str, documents: dict[str, tuple[str, str]] | None = None
) -> tuple[RecordAnswers, RoutingFakeModel]:
    database = build_container(settings).database
    store = SqliteDocumentRepository(database)
    for document_id, (title, text) in (documents or _DOCUMENTS).items():
        store.upsert(make_document(document_id, title))
        store.save_pages(document_id, [ExtractedPage(number=1, text=text)])
        store.save_chunks(
            document_id,
            [
                Chunk(
                    document_id=document_id,
                    index=0,
                    text=text,
                    page_start=1,
                    page_end=1,
                    token_count=10,
                )
            ],
        )
    model = RoutingFakeModel(reply)
    records = RecordAnswers(
        store=SqliteRecordStore(database),
        documents=store,
        model=model,  # type: ignore[arg-type]
        mentions=lambda name: ["d1", "d6"] if "سامر" in name else [],
        asks_where=asks_where_named,
    )
    return records, model


def test_the_tables_of_a_page() -> None:
    text = "عنوان\nالاسم | الصفة\nسامر | منظم\nليلى | مشارك\nسطر | وحيد | هنا\nخاتمة"

    assert tables_in(text) == [[["الاسم", "الصفة"], ["سامر", "منظم"], ["ليلى", "مشارك"]]]
    assert tables_in("a | b\n1 | 2 | 3") == []  # two rows of different widths
    # An empty cell is a cell: the reader writes it as nothing between two bars.
    assert tables_in("a | b |\n1 |  | 3") == [[["a", "b", ""], ["1", "", "3"]]]


def test_who_took_part_in_a_period_is_every_name_of_every_list(settings: Settings) -> None:
    records, model = _library(settings, _plan("T1", "الاسم"))

    answer = records.answer("من شارك في التحركات بين 2010 و2011؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0] == (
        "**4** قيمة مختلفة في عمود «الاسم»: 6 سطرًا من 2 جدولًا في 2 مستندًا، من 2010 إلى 2011."
    )
    assert "1. سامر خليل الحلبي (2): 12 آذار 2010، 5 أيار 2011" in lines
    assert "2. ليلى نادر شاهين (2): 12 آذار 2010، 5 أيار 2011" in lines
    assert "3. رنا طارق بدران (1): 5 أيار 2011" in lines
    assert "هبة مروان فرحات" not in answer.text, "her list is dated 2014"
    assert [c.document_id for c in answer.citations] == ["d1", "d2"]
    assert "[1] [2]" in lines[-1]
    # One model call, shown the kinds of tables and what their columns hold.
    assert len(model.prompts) == 1
    prompt = model.prompts[0]
    assert "T1: 2 tables, 6 rows" in prompt and "columns: " + _LIST in prompt
    assert 'values of "الصفة": منظم, مشارك, خطيب' in prompt
    assert "the period from 2010 to 2011" in prompt


def test_the_conditions_the_question_puts_are_applied_and_said(settings: Settings) -> None:
    plan = _plan("T1", "الاسم", ["منظّم", "مشارك في الخارج"], ["صيدا", "تجمع السائقين"])
    records, _ = _library(settings, plan)

    answer = records.answer("من نظّم تحركات في صيدا بين 2010 و2011؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0].startswith("**1** قيمة مختلفة في عمود «الاسم»: 1 سطرًا")
    # «تحركات» is in every one of those documents: a word of the question, not a limit.
    # Saida is read from the question's own words, as what one of the lists says of
    # itself; «منظم» is the model's, a value of the column of roles. A value the table
    # does not have and a committee the question does not name are the model's own.
    assert lines[1] == "الشروط: المستند يذكر «صيدا»، الصفة = منظم."
    assert "1. رنا طارق بدران (1): 5 أيار 2011" in lines
    assert "سامر خليل الحلبي" not in answer.text


def test_a_cell_that_says_two_things_answers_to_each(settings: Settings) -> None:
    rows = (
        "1 | سامر خليل الحلبي | منظم وخطيب | صيدا\n2 | ليلى نادر شاهين | خطيب | صيدا\n"
        "3 | وليد فادي نصار | مشارك | صيدا"
    )
    documents = {"d": ("كشف 2 شباط 2012", f"التاريخ: 2 شباط 2012\n{_LIST}\n{rows}")}
    plan = _plan("T1", "الاسم", ["خطيب"])
    records, _ = _library(settings, plan, documents)

    answer = records.answer("من ألقى كلمة سنة 2012؟", "ar")

    assert answer is not None
    assert answer.text.startswith("**2** قيمة مختلفة")
    assert "سامر خليل الحلبي" in answer.text and "ليلى نادر شاهين" in answer.text


def test_where_the_people_live_is_not_where_the_event_was(settings: Settings) -> None:
    """The Baalbek list has a participant who lives in Zahle. Zahle is a name the library
    knows (its head says it nowhere among these lists): nothing was held there."""
    documents = dict(_DOCUMENTS)
    documents["z"] = (
        "كشف المشاركين اعتصام في زحلة 3 آب 2019",
        f"التاريخ: 3 آب 2019\n{_LIST}\n1 | هبة مروان فرحات | مشارك | زحلة",
    )
    records, _ = _library(settings, _plan("T1", "الاسم"), documents)

    answer = records.answer("من شارك في تحركات زحلة بين 2010 و2011؟", "ar")

    assert answer is not None
    assert answer.text.splitlines()[:2] == [
        "لا يوجد أي سطر بهذه الشروط، من 2010 إلى 2011.",
        "الشروط: المستند يذكر «زحلة».",
    ]


def test_a_word_no_document_carries_is_said_not_to_limit_the_list(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم", [], ["المريخ"]))

    answer = records.answer("من شارك في تحركات المريخ بين 2010 و2011؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0].startswith("**4** قيمة مختلفة")
    assert lines[1] == (
        "**تنبيه:** «المريخ» غير مذكورة في عنوان أي مستند ولا في أي جدول، فالقائمة غير محصورة بها."
    )


def test_whole_rows_are_listed_with_their_own_dates(settings: Settings) -> None:
    """The monthly summary's rows carry the day of each event: a row dated in the period
    is in, whatever the day its document is dated."""
    records, _ = _library(settings, _plan("T2"))

    answer = records.answer("شو التحركات اللي صارت بين 15 آذار 2010 و31 آذار 2010؟", "ar")

    # In that fortnight only the summary's second row is dated; it is the one table.
    assert answer is None or "20 آذار 2010 | صيدا | رنا طارق بدران" in answer.text
    records, _ = _library_again(settings, _plan("T1"))
    answer = records.answer("شو التحركات اللي صارت بين 15 آذار 2010 و31 آذار 2010؟", "ar")
    assert answer is not None
    assert answer.text.splitlines()[0] == (
        "**1** سطرًا من 1 جدولًا في 1 مستندًا، من 15 آذار 2010 إلى 31 آذار 2010."
    )
    assert "- 20 آذار 2010 | صيدا | رنا طارق بدران — ملخص شهري للتحركات آذار 2010" in answer.text


def _library_again(settings: Settings, reply: str) -> tuple[RecordAnswers, RoutingFakeModel]:
    """The same library with another scripted reply: the rows are already kept."""
    database = build_container(settings).database
    store = SqliteDocumentRepository(database)
    model = RoutingFakeModel(reply)
    records = RecordAnswers(
        store=SqliteRecordStore(database),
        documents=store,
        model=model,  # type: ignore[arg-type]
        asks_where=asks_where_named,
    )
    return records, model


@pytest.mark.parametrize(
    "question",
    [
        "من شارك في التحركات بين 2018 و2019؟",  # nothing is dated then
        "ما سبب المسيرة؟",  # no period, no name the tables hold
        "مرحبا",
    ],
)
def test_other_questions_are_left_to_the_search_without_a_model_call(
    settings: Settings, question: str
) -> None:
    records, model = _library(settings, _plan("T1", "الاسم"))

    assert records.answer(question, "ar") is None
    assert model.prompts == []


@pytest.mark.parametrize("reply", [_plan("none"), _plan("T9", "الاسم"), "not json"])
def test_a_question_the_tables_do_not_answer_is_left_to_the_search(
    settings: Settings, reply: str
) -> None:
    records, model = _library(settings, reply)

    assert records.answer("لماذا اعتصم المتقاعدون سنة 2011؟", "ar") is None
    assert len(model.prompts) == 1


def test_where_a_name_is_needs_no_model(settings: Settings) -> None:
    records, model = _library(settings, _plan("none"))

    answer = records.answer("وين مذكور سامر خليل الحلبي؟", "ar")

    assert answer is not None and model.prompts == []
    lines = answer.text.splitlines()
    # The four tables with a column of names. The summary names him as «المنسّق», which
    # is not one: its document is found by its text, like the minutes.
    assert lines[0] == "ورد «سامر خليل الحلبي» في 4 سطرًا من 4 مستندًا، في كل المستندات."
    assert (
        "- 12 آذار 2010 — كشف المشاركين مسيرة لجنة المزارعين في بعلبك 12 آذار 2010 — "
        "الصفة: منظم، مكان السكن: بعلبك" in lines
    )
    # Named in the text of a document that has no table: said too, once.
    assert "وورد الاسم أيضًا في نصّ 1 مستندًا آخر:" in lines
    assert "- محضر اجتماع 3 شباط 2010 — حضر الاجتماع سامر خليل الحلبي." in lines
    # ... and a row of the table, which is what the screen shows: with its sentence.
    assert answer.table is not None and answer.table.count == 5
    assert answer.table.rows[0] == [
        "2010-02-03",
        "محضر اجتماع 3 شباط 2010",
        "مذكور في النص: حضر الاجتماع سامر خليل الحلبي.",
    ]


def test_a_question_about_a_name_goes_to_the_model_with_where_the_name_is(
    settings: Settings,
) -> None:
    plan = _plan("T1")
    records, model = _library(settings, plan)

    answer = records.answer("بأي تحركات شارك سامر خليل الحلبي؟", "ar")

    assert answer is not None
    assert (
        'The question names "سامر خليل الحلبي": a value of the column "الاسم" of T1, in 3 rows.'
        in (model.prompts[0])
    )
    lines = answer.text.splitlines()
    assert lines[0] == "**3** سطرًا من 3 جدولًا في 3 مستندًا، في كل المستندات."
    assert lines[1] == "الشروط: الاسم = سامر خليل الحلبي."
    assert any(line.endswith("كشف المشاركين مسيرة في صيدا 9 حزيران 2014") for line in lines)


def test_the_documents_of_a_period(settings: Settings) -> None:
    records, _ = _library(settings, _plan("documents"))

    answer = records.answer("شو في مستندات بين 1 شباط 2010 و10 آذار 2010؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0] == "**3** مستندًا مؤرّخًا من 1 شباط 2010 إلى 10 آذار 2010:"
    assert lines[2:] == [
        "- 3 شباط 2010 — محضر اجتماع 3 شباط 2010 [1]",
        "- 1 آذار 2010 — ملخص شهري للتحركات آذار 2010 [2]",
        "- 8 آذار 2010 — إشعار بتنظيم مسيرة 8 آذار 2010 [3]",
    ]


def test_a_chat_about_some_documents_reads_only_theirs(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم"))

    answer = records.answer("من شارك بين 2010 و2011؟", "ar", scope=frozenset({"d2"}))

    assert answer is not None
    assert answer.text.startswith("**3** قيمة مختلفة في عمود «الاسم»: 3 سطرًا من 1 جدولًا")


def test_a_long_list_is_written_whole_and_counted(settings: Settings) -> None:
    rows = "\n".join(f"{n} | اسم رقم{n} الحلبي | مشارك | صيدا" for n in range(1, 301))
    documents = {"big": ("كشف 2 شباط 2012", f"التاريخ: 2 شباط 2012\n{_LIST}\n{rows}")}
    records, _ = _library(settings, _plan("T1", "الاسم"), documents)

    answer = records.answer("who took part in 2012?", "en")

    assert answer is not None
    # The page shows the count and the opening; the whole list is for a file beside it:
    # shown whole, 4,378 names froze the window.
    lines = answer.text.splitlines()
    assert lines[0].startswith('**300** different values in the column "الاسم": 300 rows of 1')
    assert sum(1 for line in lines if line.endswith(" الحلبي (1)")) == LISTED_IN_CHAT
    assert "... and 100 more (300 in all)." in lines
    assert lines[-1].startswith("Sources")
    assert answer.whole is not None
    assert sum(1 for line in answer.whole.splitlines() if line.endswith(" الحلبي (1)")) == 300


def test_a_short_list_is_all_on_the_page(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم"))

    answer = records.answer("من شارك بين 2010 و2011؟", "ar")

    assert answer is not None and answer.whole is None


def test_the_tables_are_read_once(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم"))

    assert records.indexer.sync() == len(_DOCUMENTS)
    assert records.indexer.sync() == 0


def test_the_chat_answers_with_it_before_any_search(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم"))
    retriever = FakeRetriever([])
    chat = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=FakeChatModel("not used"),
        records=records,
    )
    trace = ChatTrace()

    answer = chat.ask("مين شارك بالتحركات بين 2010 و2011؟", trace=trace)

    assert answer.text.startswith("**4** قيمة مختلفة في عمود «الاسم»")
    assert retriever.calls == [] and trace.answer_path == "router_rows"
    assert [call.name for call in trace.calls] == ["records"]


class _DatedRetriever(FakeRetriever):
    """Remembers the period it was asked to read first."""

    dated: tuple[date, date] | None = None

    def retrieve(  # type: ignore[override]
        self,
        question: str,
        filters: SearchFilters | None = None,
        *,
        budget_tokens: int,
        about: Sequence[str] = (),
        dated: tuple[date, date] | None = None,
    ) -> list[ContextChunk]:
        self.dated = dated
        return super().retrieve(question, filters, budget_tokens=budget_tokens, about=about)


def test_a_question_left_to_the_search_reads_the_period_it_asks_about_first(
    settings: Settings,
) -> None:
    records, _ = _library(settings, _plan("none"))
    retriever = _DatedRetriever([])
    chat = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=FakeChatModel("لم أجد إجابة لهذا السؤال في المستندات."),
        records=records,
        general_knowledge=False,
    )

    chat.ask("لماذا اعتصم المتقاعدون سنة 2011؟")
    assert retriever.dated == (date(2011, 1, 1), date(2011, 12, 31))

    chat.ask("لماذا اعتصم المتقاعدون سنة 1999؟")
    assert retriever.dated is None, "nothing is dated then: the search as it was"


def test_the_period_narrows_a_search_to_the_documents_dated_in_it() -> None:
    period = SearchFilters(dated_from=date(2011, 1, 1), dated_to=date(2011, 12, 31))

    clause, params = where_clause(period)

    assert "record_documents WHERE day BETWEEN ? AND ?" in clause
    assert params == ["2011-01-01", "2011-12-31"]
    assert not period.is_empty and SearchFilters().is_empty


def test_two_rankings_take_turns_each_passage_once() -> None:
    assert _taking_turns(["a", "b", "c"], ["b", "x"]) == ["a", "b", "x", "c"]
    assert _taking_turns([], ["b", "x"]) == ["b", "x"]


def test_a_list_of_thousands_goes_back_to_the_model_cut_to_its_opening(settings: Settings) -> None:
    """The next question of the chat carries the earlier answers: a list of thousands of
    names whole is several times the model's context."""
    model = FakeChatModel("ok")
    chat = ChatService(retriever=FakeRetriever([]), model=model)  # type: ignore[arg-type]
    long_list = "**4378** names" + " name" * 40000
    history = [
        {"role": "user", "content": "who took part between 2010 and 2015?"},
        {"role": "assistant", "content": long_list},
    ]

    chat.ask("thanks, and how are you?", history=history)  # type: ignore[arg-type]

    sent = [m["content"] for conversation in model.conversations for m in conversation]
    assert max(len(text) for text in sent) < 12000
    assert any(text.startswith("**4378** names") and text.endswith(" …") for text in sent)


def test_one_figure_worked_out_of_the_rows_is_not_a_list(settings: Settings) -> None:
    """ "What share of all late balances was in the Tripoli branch in 2025?" was answered
    with the values of a column."""
    records, model = _library(settings, _plan("T1", "الاسم"))

    for question in (
        "what share of the rallies of 2010 was in Saida?",
        "أي تحرك سنة 2010 كان فيه أكبر عدد مشاركين؟",
        "ما نسبة المشاركين من بعلبك سنة 2010؟",
    ):
        assert records.answer(question, "ar") is None
    assert model.prompts == []


def test_a_question_that_asks_who_is_answered_by_a_column_of_names(settings: Settings) -> None:
    # The model lists the column of roles: not who. The names of that table are.
    records, _ = _library(settings, _plan("T1", "الصفة"))
    answer = records.answer("من حضر سنة 2010؟", "ar")
    assert answer is not None and answer.text.startswith("**3** قيمة مختلفة في عمود «الاسم»")

    # The model lists whole rows of a table that has names: the names are what is asked.
    records, _ = _library_again(settings, _plan("T1"))
    answer = records.answer("من شارك سنة 2010؟", "ar")
    assert answer is not None and answer.text.startswith("**3** قيمة مختلفة في عمود «الاسم»")

    # «من» that opens a period is "from", not "who": the rows stay whole rows.
    records, _ = _library_again(settings, _plan("T2"))
    answer = records.answer("من آذار لنيسان 2010 شو صار؟", "ar")
    assert answer is not None and answer.text.startswith("**2** سطرًا")


def test_a_question_that_names_a_person_gets_that_persons_rows(settings: Settings) -> None:
    """Asked «وين وإيمتى انشاف ...؟» the model listed the column of where she lives."""
    records, _ = _library(settings, _plan("T1", "مكان السكن"))

    answer = records.answer("وين وإيمتى انشاف ليلى نادر شاهين؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0] == "**2** سطرًا من 2 جدولًا في 2 مستندًا، في كل المستندات."
    assert lines[1] == "الشروط: الاسم = ليلى نادر شاهين."


def test_what_happened_in_a_town_reads_the_rows_that_say_the_town(settings: Settings) -> None:
    """Whole rows are limited by what the rows say: the summary's row whose town is Saida,
    though the summary itself is no document "of Saida"."""
    records, _ = _library(settings, _plan("T2"))

    answer = records.answer("شو صار بصيدا بين 1 آذار 2010 و31 آذار 2010؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0].startswith("**1** سطرًا") and lines[1] == "الشروط: المدينة = صيدا."


def test_two_towns_joined_are_either_of_them(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم"))

    answer = records.answer("من شارك في تحركات بعلبك وصيدا بين 2010 و2011؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0].startswith("**4** قيمة مختلفة")
    assert lines[1] == "الشروط: المستند يذكر «بعلبك / وصيدا»."


def test_a_kind_of_event_and_a_town_are_both_of_them(settings: Settings) -> None:
    """Sit-ins in Baalbek: there was a march in Baalbek and a sit-in in Saida, no such."""
    records, _ = _library(settings, _plan("T1", "الاسم"))

    answer = records.answer("من شارك في اعتصامات بعلبك بين 2010 و2011؟", "ar")

    assert answer is not None
    assert answer.text.splitlines()[0] == "لا يوجد أي سطر بهذه الشروط، من 2010 إلى 2011."


def test_the_words_of_a_date_are_not_names(settings: Settings) -> None:
    """«كانون الثاني»: «الثاني» is in the titles of January's documents only."""
    documents = {
        "a": (
            "كشف 5 كانون الثاني 2012",
            f"التاريخ: 5 كانون الثاني 2012\n{_LIST}\n1 | سامر خليل الحلبي | مشارك | صيدا",
        ),
        "b": (
            "كشف 9 شباط 2012",
            f"التاريخ: 9 شباط 2012\n{_LIST}\n2 | ليلى نادر شاهين | مشارك | صيدا",
        ),
    }
    records, _ = _library(settings, _plan("T1", "الاسم"), documents)

    answer = records.answer("من شارك بين 1 كانون الثاني 2012 و28 شباط 2012؟", "ar")

    assert answer is not None and answer.text.startswith("**2** قيمة مختلفة")


def test_the_words_that_go_with_a_date_are_not_names(settings: Settings) -> None:
    """«مسيرات عام 2010»: «عام» is "the year", though a committee is called «النقل العام»."""
    documents = dict(_DOCUMENTS)
    documents["g"] = (
        "كشف المشاركين مسيرة تجمع سائقي النقل العام في جبيل 3 آب 2010",
        f"التاريخ: 3 آب 2010\n{_LIST}\n1 | هبة مروان فرحات | مشارك | جبيل",
    )
    records, _ = _library(settings, _plan("T1", "الاسم", [], ["بعلبك"]), documents)

    answer = records.answer("من شارك في مسيرات عام 2010 ببعلبك؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    # The march of Baalbek, not the drivers' one (both are marches: «مسيرات» limits nothing);
    # and «بعلبك», written «ببعلبك», was used.
    assert lines[0].startswith("**3** قيمة مختلفة")
    assert lines[1] == "الشروط: المستند يذكر «ببعلبك»."
    assert "تنبيه" not in answer.text


def test_how_many_people_is_a_question_about_people(settings: Settings) -> None:
    # The model lists a column of the table of events, which has no names: the largest
    # table of people is read instead. Nothing of Saida in it that year: to the search.
    records, _ = _library(settings, _plan("T2", "المدينة"))
    assert records.answer("كم واحد شارك بتحركات صيدا سنة 2010؟", "ar") is None
    answer = records.answer("كم واحد شارك بتحركات بعلبك سنة 2010؟", "ar")
    assert answer is not None and answer.text.startswith("**3** قيمة مختلفة في عمود «الاسم»")

    records, _ = _library_again(settings, _plan("T1", "الاسم"))
    answer = records.answer("كم شخصًا شارك في التحركات سنة 2010؟", "ar")
    assert answer is not None and answer.text.startswith("**3** قيمة مختلفة في عمود «الاسم»")


def test_what_a_person_did_is_read_from_the_question_when_the_model_names_no_role(
    settings: Settings,
) -> None:
    """«من نظّم ...؟»: the model chose the events' column of coordinators and no role."""
    records, _ = _library(settings, _plan("T2", "المنسّق"))

    answer = records.answer("من نظّم تحركات بين 2010 و2011؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0].startswith("**2** قيمة مختلفة في عمود «الاسم»")
    assert lines[1] == "الشروط: الصفة = منظم."
    assert "1. رنا طارق بدران (1): 5 أيار 2011" in lines
    assert "2. سامر خليل الحلبي (1): 12 آذار 2010" in lines

    # «شارك» is not the role «مشارك», which most rows have: everyone listed took part.
    records, _ = _library_again(settings, _plan("T1", "الاسم"))
    answer = records.answer("من شارك بين 2010 و2011؟", "ar")
    assert answer is not None and answer.text.startswith("**4** قيمة مختلفة")


def test_a_list_comes_as_rows_too_for_a_screen_to_show_as_a_table(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم", ["منظّم"]))

    answer = records.answer("من نظّم تحركات في صيدا بين 2010 و2011؟", "ar")

    assert answer is not None and answer.table is not None
    table = answer.table
    assert (table.count, table.columns) == (1, ["الاسم", "عدد المرات", "أول مرة", "آخر مرة"])
    assert table.rows == [["رنا طارق بدران", "1", "2011-05-05", "2011-05-05"]]
    assert table.caption == "قيمة مختلفة في عمود «الاسم» · 1 سطرًا · 1 مستندًا · من 2010 إلى 2011"
    assert table.conditions == ["المستند يذكر «صيدا»", "الصفة = منظم"] and table.numeric == [1]


def test_whole_rows_come_with_their_day_and_their_document(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T2"))

    answer = records.answer("شو صار بين 1 آذار 2010 و31 آذار 2010؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.columns == ["التاريخ", "تاريخ التحرك", "المدينة", "المنسّق", "المستند"]
    assert answer.table.rows[0] == [
        "2010-03-12",
        "12 آذار 2010",
        "بعلبك",
        "سامر خليل الحلبي",
        "ملخص شهري للتحركات آذار 2010",
    ]


def test_the_table_is_kept_with_the_message(settings: Settings) -> None:
    """A reopened chat shows the table it showed."""
    from offline_analyzer.core.models import ChatTurn
    from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository

    records, _ = _library(settings, _plan("T1", "الاسم"))
    answer = records.answer("من شارك بين 2010 و2011؟", "ar")
    assert answer is not None and answer.table is not None
    chats = SqliteChatRepository(build_container(settings).database)
    session = chats.create_session()

    chats.append(session.id, ChatTurn(role="user", content="من شارك بين 2010 و2011؟"))
    chats.append(session.id, ChatTurn(role="assistant", content=answer.text, table=answer.table))

    kept = chats.load(session.id)
    assert kept is not None
    assert [turn.table for turn in kept.messages] == [None, answer.table]
