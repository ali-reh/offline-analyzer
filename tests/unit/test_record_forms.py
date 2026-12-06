"""What every report says under one of its headings is read from all of them: asked
whether there were incidents in 2015, the search read eleven summaries and said none was
mentioned, with ten in the year's field reports (services/records.py; Ali's test of the
archive, 2026-11-11)."""

# ruff: noqa: RUF001
from __future__ import annotations

import json
import re

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import ChatTrace, Chunk, ExtractedPage
from offline_analyzer.services.chat_router import asks_where_named
from offline_analyzer.services.chat_service import ChatService
from offline_analyzer.services.records import RecordAnswers, fields_in
from offline_analyzer.storage.sqlite.record_repository import SqliteRecordStore
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository
from tests.fakes import FakeChatModel
from tests.unit.test_chat_router import RoutingFakeModel, make_document
from tests.unit.test_chat_service import FakeRetriever
from tests.unit.test_records import _DatedRetriever, _library, _plan

QUIET = "لم يسجل أي حادث، وتفرق المشاركون بهدوء."
QUARREL = "وقع تلاسن قصير بين مشاركين وأحد أصحاب المحال، وجرى احتواؤه فورا من دون إصابات."
ROAD = "أقفلت الطريق أمام السيارات نحو عشرين دقيقة ثم أعيد فتحها بعد تدخل المنظمين."


def _report(day: str, kind: str, city: str, incident: str) -> tuple[str, str]:
    return (
        f"تقرير ميداني {kind} رابطة المتقاعدين في {city} {day}",
        f"تقرير ميداني رقم 2015/001/م\nالتاريخ: {day}\n"
        f"الجهة المعدة: مكتب التنسيق في {city}\n"
        f"الموضوع: {kind} في ساحة البلدية، {city}، بدعوة من رابطة المتقاعدين في {city}\n"
        "أولا: الوقائع\n"
        f"بتاريخ {day} عند الساعة 10:30 نفذ {kind} في ساحة البلدية في مدينة {city} احتجاجا "
        "على تأخر صرف المعاشات. قدر عدد المشاركين بنحو 90 شخصا.\n"
        "ثانيا: الكلمات\n"
        "ألقى الكلمة: سامر خليل الحلبي ورنا طارق بدران. وتركزت الكلمات على تأخر صرف المعاشات.\n"
        "ثالثا: الحوادث\n"
        f"{incident}",
    )


_EVENTS = "تاريخ التحرك | المدينة | النوع | الجهة الداعية | العدد التقديري"
_REPORTS = {
    "r1": _report("12 آذار 2015", "اعتصام", "صيدا", QUARREL),
    "r2": _report("20 آذار 2015", "مسيرة", "صيدا", QUIET),
    "r3": _report("5 أيار 2015", "اعتصام", "بعلبك", ROAD),
    "r4": _report("9 حزيران 2015", "مسيرة", "بعلبك", QUIET),
    "r5": _report("3 تموز 2015", "اعتصام", "زحلة", QUARREL),
    "r6": _report("14 شباط 2016", "اعتصام", "زحلة", QUIET),
    # Six reports of 2015 and three things said under «الحوادث»: said again and again,
    # which is what makes them readable from every report.
    "r7": _report("21 آب 2015", "مسيرة", "صيدا", QUIET),
    "m1": (
        "ملخص شهري للتحركات آذار 2015",
        f"الفترة: من 1 آذار 2015 إلى 31 آذار 2015\n{_EVENTS}\n"
        "12 آذار 2015 | صيدا | اعتصام | رابطة المتقاعدين في صيدا | 90\n"
        "20 آذار 2015 | صيدا | مسيرة | رابطة المتقاعدين في صيدا | 120",
    ),
    "m2": (
        "ملخص شهري للتحركات أيار 2015",
        f"الفترة: من 1 أيار 2015 إلى 31 أيار 2015\n{_EVENTS}\n"
        "5 أيار 2015 | بعلبك | اعتصام | لجنة المزارعين في بعلبك | 60\n"
        "9 أيار 2015 | زحلة | تظاهرة | رابطة المتقاعدين في زحلة | 200",
    ),
}


class _Reads(RoutingFakeModel):
    """The model's parts: whether a question is about what the reports record under a
    heading (`about`); which of the texts under it report what is asked (`verdicts`); and
    which table and column
    (it finds the table it wants in what it is shown, by `wants`)."""

    def __init__(
        self,
        wants: str,
        column: str,
        verdicts: dict[str, tuple[str, bool]],
        limits: tuple[str, ...],
        *,
        about: bool = False,
    ) -> None:
        super().__init__("")
        self._wants, self._column, self._verdicts, self._limits = wants, column, verdicts, limits
        self._about = about

    def complete(self, prompt: str, **kwargs: object) -> str:  # type: ignore[override]
        self.prompts.append(prompt)
        if "Say what kind of question it is, in" in prompt and "Texts:" not in prompt:
            return json.dumps({"recorded_here": self._about})
        if "Texts:" in prompt:
            texts = re.findall(r"^(\d+)\. (.+)$", prompt.split("Texts:")[1], re.M)
            judged = [
                (int(n), *self._verdicts.get(text, ("something else", False))) for n, text in texts
            ]
            return json.dumps(
                {
                    "texts": [
                        {"n": n, "happened": happened, "asked": asked}
                        for n, happened, asked in judged
                    ],
                }
            )
        blocks = re.split(r"\n(?=T\d+: )", prompt)
        label = next(
            re.match(r"T\d+", block).group()  # type: ignore[union-attr]
            for block in blocks
            if re.match(r"T\d+: ", block) and self._wants in block.split("\n\n")[0]
        )
        return _plan(label, self._column, self._limits)


def _reports(settings: Settings, model: RoutingFakeModel) -> RecordAnswers:
    database = build_container(settings).database
    store = SqliteDocumentRepository(database)
    for document_id, (title, text) in _REPORTS.items():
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
                    token_count=9,
                )
            ],
        )
    return RecordAnswers(
        store=SqliteRecordStore(database),
        documents=store,
        model=model,  # type: ignore[arg-type]
        asks_where=asks_where_named,
    )


def _incidents(
    quarrel: bool, road: bool = False, quiet: tuple[str, bool] = ("nothing", False)
) -> _Reads:
    return _Reads(
        "documents of one type",
        "الحوادث",
        {QUARREL: ("a short quarrel", quarrel), ROAD: ("road closed", road), QUIET: quiet},
        (),
    )


def test_a_report_is_read_under_its_labelled_lines_and_its_headings() -> None:
    _, text = _REPORTS["r1"]

    fields = dict(fields_in(text))

    assert list(fields) == ["التاريخ", "الجهة المعدة", "الموضوع", "الوقائع", "الكلمات", "الحوادث"]
    assert fields["الجهة المعدة"] == "مكتب التنسيق في صيدا"
    assert fields["الحوادث"] == QUARREL
    assert fields["الكلمات"].startswith(
        "ألقى الكلمة: سامر خليل الحلبي"
    )  # its own colon is its text


def test_a_letter_and_a_list_are_not_forms(settings: Settings) -> None:
    assert fields_in("كتاب من البلدية\nنحيطكم علما بأن الموعد تحدد يوم السبت.") == []
    records = _reports(settings, _incidents(True))
    records.indexer.sync()

    kinds = {row.kind for row in records._store.all_rows()}

    # Six reports of one kind; the summaries are their tables, not the line over them.
    assert sum(kind.startswith("form: ") for kind in kinds) == 1
    assert sum(not kind.startswith("form: ") for kind in kinds) == 1


def test_whether_there_were_incidents_is_read_from_every_report_of_the_year(
    settings: Settings,
) -> None:
    model = _incidents(quarrel=True)
    records = _reports(settings, model)

    answer = records.answer("هل حصل اشكالات في تحركات سنة 2015", "ar")

    assert answer is not None and answer.table is not None
    assert answer.text.splitlines()[0] == (
        "**2** من أصل 6 مستندًا يذكر ذلك في بند «الحوادث»، سنة 2015."
    )
    assert answer.table.count == 2
    assert answer.table.columns == ["التاريخ", "الحوادث", "المستند"]
    assert [row[0] for row in answer.table.rows] == ["2015-03-12", "2015-07-03"]
    assert all(row[1] == QUARREL for row in answer.table.rows)
    # What was counted is said, so that it can be checked.
    assert answer.table.notes == [f"ما اعتُبر مطابقًا: «{QUARREL}» (2)"]
    # Whether something happened is asked of the reports straight away, with no call
    # to choose a table: three different texts under the heading, each put once.
    (choice,) = model.prompts
    assert 'the part headed "الحوادث"' in choice
    assert len(re.findall(r"^\d+\. ", choice.split("Texts:")[1], re.M)) == 3


def test_when_no_report_says_it_the_answer_is_none_with_what_they_do_say(
    settings: Settings,
) -> None:
    records = _reports(settings, _incidents(quarrel=False))

    answer = records.answer("هل حصل إطلاق نار في تحركات سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.text.startswith("لا يذكر أي من المستندات الـ6 ذلك في بند «الحوادث»، سنة 2015.")
    assert answer.table.count == 0
    assert answer.table.columns == ["الحوادث", "عدد المستندات"]
    assert sorted(answer.table.rows) == sorted([[QUIET, "3"], [QUARREL, "2"], [ROAD, "1"]])


def test_a_text_that_reports_nothing_is_never_what_is_asked(settings: Settings) -> None:
    records = _reports(settings, _incidents(quarrel=True, quiet=("Nothing", True)))

    answer = records.answer("هل حصل اشكالات في تحركات سنة 2015", "ar")

    assert answer is not None and answer.table is not None and answer.table.count == 2


def test_the_reports_of_one_town_are_the_ones_read(settings: Settings) -> None:
    records = _reports(settings, _incidents(quarrel=True, road=True))

    answer = records.answer("هل حصل اشكالات في تحركات بعلبك سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 1 and answer.table.rows[0][1] == ROAD
    assert answer.table.conditions == ["المستند يذكر «بعلبك»"]
    assert "من أصل 2 مستندًا" in answer.table.caption


def test_a_question_of_all_the_records_needs_no_period(settings: Settings) -> None:
    """«اشرح لي بالتفصيل عن كل الاعتصامات مع عدد المشاركين» went to the search, which read
    ten lists of three hundred and went round in a circle."""
    model = _Reads("ملخص شهري", "", {}, ("اعتصام",))
    records = _reports(settings, model)

    answer = records.answer("اشرح لي بالتفصيل عن كل الاعتصامات مع عدد المشاركين", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 2 and answer.table.conditions == ["النوع = اعتصام"]
    assert "في كل المستندات" in answer.table.caption
    # Asked first, in one short call, whether it is about what the reports record: no.
    about, plan = model.prompts
    assert 'a part headed "الحوادث"' in about
    assert "The question names no period" in plan


def test_a_question_with_no_period_that_asks_nothing_of_all_is_left_alone(
    settings: Settings,
) -> None:
    model = _incidents(quarrel=True)
    records = _reports(settings, model)

    assert records.answer("ما سبب اعتصام المتقاعدين في صيدا", "ar") is None
    assert model.prompts == []


def test_one_event_to_be_explained_is_the_search_s(settings: Settings) -> None:
    model = _incidents(quarrel=True)
    records = _reports(settings, model)

    assert records.answer("ممكن شرح مفصل عن اعتصام صيدا سنة 2015؟", "ar") is None
    assert model.prompts == []


def test_events_are_found_by_part_of_a_name_their_rows_write_in_full(settings: Settings) -> None:
    records = _reports(settings, _Reads("ملخص شهري", "", {}, ()))

    answer = records.answer("ما هي تحركات لجنة المزارعين سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 1
    assert answer.table.conditions == ["الجهة الداعية = لجنة المزارعين في بعلبك"]


def test_nothing_with_all_the_conditions_says_which_one_it_was_for(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم"))

    answer = records.answer("من شارك في اعتصام بعلبك سنة 2010؟", "ar")

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0] == "لا يوجد أي سطر بهذه الشروط، سنة 2010."
    assert "**تنبيه:** من دون شرط «اعتصام» يوجد 3 سطرًا." in lines


def test_why_and_who_is_the_reason_in_words_and_the_list_whole_under_it(
    settings: Settings,
) -> None:
    """The reason is the search's to give; written by the model, the list was 25 of the
    56 names."""
    records, _ = _library(settings, _plan("T1", "الاسم"))
    model = FakeChatModel("اعتصموا احتجاجًا على تأخر صرف المعاشات [1].")
    chat = ChatService(retriever=_DatedRetriever([]), model=model, records=records)  # type: ignore[arg-type]
    trace = ChatTrace()

    answer = chat.ask("لماذا اعتصم المتقاعدون في صيدا سنة 2011؟ ومن هم المشاركون", trace=trace)

    assert answer.text.startswith("اعتصموا احتجاجًا على تأخر صرف المعاشات")
    assert answer.table is not None and answer.table.beside_text
    assert answer.table.count == 3 and answer.table.columns[0] == "الاسم"
    assert trace.answer_path != "router_rows"
    asked = model.conversations[-1][-1]["content"]
    assert "يعرض البرنامج تحت جوابك جدولًا كاملًا: 3 " in asked and "لا تسرد ما فيه" in asked


def test_who_alone_is_still_the_list_and_nothing_else(settings: Settings) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم"))
    chat = ChatService(
        retriever=FakeRetriever([]),  # type: ignore[arg-type]
        model=FakeChatModel("not used"),
        records=records,
    )

    answer = chat.ask("من شارك في تحركات صيدا سنة 2011؟")

    assert answer.table is not None and not answer.table.beside_text
    assert answer.text.startswith("**3** قيمة مختلفة")


def test_of_several_roles_the_model_lists_the_one_the_question_says_is_kept(
    settings: Settings,
) -> None:
    """For «من نظّم ...» the model gave organiser, coordinator and speaker: 68 names where
    41 organised."""
    records, _ = _library(settings, _plan("T1", "الاسم", ["منظم", "خطيب"]))

    answer = records.answer("من نظّم التحركات بين 2010 و2011؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.conditions == ["الصفة = منظم"]
    assert sorted(row[0] for row in answer.table.rows) == ["رنا طارق بدران", "سامر خليل الحلبي"]


def test_who_took_part_is_everyone_listed_whatever_roles_the_model_lists(
    settings: Settings,
) -> None:
    records, _ = _library(settings, _plan("T1", "الاسم", ["منظم", "مشارك"]))

    answer = records.answer("مين شارك بالتحركات بين 2010 و2011؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.conditions == [] and answer.table.count == 4


def test_one_role_the_model_names_in_other_words_is_still_taken(settings: Settings) -> None:
    """ "Who chaired ...?" of tables in Arabic: no word of the question is the value."""
    records, _ = _library(settings, _plan("T1", "الاسم", ["خطيب"]))

    answer = records.answer("who spoke between 2010 and 2011?", "en")

    assert answer is not None and answer.table is not None
    assert [row[0] for row in answer.table.rows] == ["وليد فادي نصار"]


def test_the_names_of_those_who_did_something_is_a_question_about_people(
    settings: Settings,
) -> None:
    """«اذكر أسماء منظّمي التحركات ...» was answered from the events' column of
    coordinators: 3 names where 12 organised."""
    records, _ = _library(settings, _plan("T2", "المنسّق", ["منظم"]))

    answer = records.answer("اذكر أسماء منظّمي التحركات بين 2010 و2011.", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.columns[0] == "الاسم"
    assert sorted(row[0] for row in answer.table.rows) == ["رنا طارق بدران", "سامر خليل الحلبي"]


def test_a_word_of_dates_inside_a_name_is_part_of_the_name() -> None:
    from offline_analyzer.services.records import _dates

    assert not _dates("العام", "في")  # «النقل العام في طرابلس»
    assert _dates("عام", "2014؟") and _dates("سنه", "٢٠١٥")
    assert _dates("شهر", "آذار") and _dates("ايلول", "") and _dates("لايلول", "2026")


def test_a_question_with_no_period_is_the_rows_only_when_it_speaks_of_them(
    settings: Settings,
) -> None:
    """In a library of books beside its records, «مين أصدر جريدة الأهرام؟» cost a call
    of the model to be told it was not about the rows."""
    model = _Reads("ملخص شهري", "", {}, ("اعتصام",))
    records = _reports(settings, model)

    assert records.answer("مين أصدر جريدة الأهرام؟", "ar") is None
    assert records.answer("هل يوجد عقد إيجار للمقهى؟", "ar") is None
    assert model.prompts == []
    # A kind of event the rows name, with no period: theirs.
    answer = records.answer("كم اعتصامًا حصل في صيدا؟", "ar")
    assert answer is not None and answer.table is not None and answer.table.count == 1


def test_whether_something_happened_is_not_answered_with_every_row_there_is(
    settings: Settings,
) -> None:
    """«هل حصل اطلاق نار في الاحداث» was answered with the 1,179 reports, on a plan that
    limited nothing: every row there is answers no "whether". None of the reports says
    it happened, and the tables have nothing to say of it: that none says so is the
    answer, with what they do say."""
    model = _Reads("ملخص شهري", "", {}, ())
    records = _reports(settings, model)

    answer = records.answer("هل حصل اطلاق نار في تحركات سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 0 and answer.table.columns == ["الحوادث", "عدد المستندات"]
    choice, about, plan = model.prompts
    assert "Texts:" in choice and "a part headed" in about and "Question:" in plan


def test_whether_an_event_of_a_kind_happened_is_its_rows(settings: Settings) -> None:
    """Not about what the reports record under a heading, the model says with its
    reading of them; and the question limits the rows of the events itself."""
    model = _Reads("ملخص شهري", "", {}, ("اعتصام",))
    records = _reports(settings, model)

    answer = records.answer("هل حصل اعتصام في صيدا سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 1 and answer.table.columns[1] == "تاريخ التحرك"


def test_a_question_that_is_not_whether_is_asked_first_if_it_is_about_the_reports(
    settings: Settings,
) -> None:
    """«أي تحركات قُطعت فيها الطريق ...» went to the table of events, which says nothing
    of it: thirty topics were listed (the unseen set, 2026-11-11)."""
    model = _Reads(
        "ملخص شهري",
        "",
        {
            ROAD: ("road closed", True),
            QUARREL: ("a short quarrel", False),
            QUIET: ("nothing", False),
        },
        (),
        about=True,
    )
    records = _reports(settings, model)

    answer = records.answer("أي تحركات قُطعت فيها الطريق سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 1 and answer.table.rows[0][1] == ROAD
    about, choice = model.prompts  # and the table of events was never asked for
    assert "Texts:" not in about and "Texts:" in choice


def test_none_of_the_reports_says_it_and_the_question_is_about_them_is_the_answer(
    settings: Settings,
) -> None:
    """«هل سُجّل سقوط جرحى؟»: none of the reports says so, and where it would be written is
    there -- that is the answer, without asking which table."""
    model = _Reads("ملخص شهري", "", {}, (), about=True)
    records = _reports(settings, model)

    answer = records.answer("هل سقط جرحى في تحركات سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None and answer.table.count == 0
    choice, about = model.prompts
    assert "Texts:" in choice and "a part headed" in about


def test_what_a_whether_question_asks_about_must_be_what_limits_the_rows(
    settings: Settings,
) -> None:
    """«هل حصل إطلاق نار أو سقوط إصابات في تحركات طرابلس؟» was answered with the 123 events
    of Tripoli: the town limited the rows, and what was asked did not."""
    model = _Reads("ملخص شهري", "", {}, ())
    records = _reports(settings, model)

    answer = records.answer("هل حصل إطلاق نار في تحركات صيدا سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 0 and answer.table.columns[0] == "الحوادث"
    assert answer.table.conditions == ["المستند يذكر «صيدا»"]


def test_a_kind_of_event_said_in_the_plural_is_that_kind(settings: Settings) -> None:
    """«اعرض كل التظاهرات في جبيل ...» listed every event of the town."""
    records = _reports(settings, _Reads("ملخص شهري", "", {}, ()))

    answer = records.answer("اعرض كل الاعتصامات في صيدا سنة 2015", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 1
    assert sorted(answer.table.conditions) == ["المدينة = صيدا", "النوع = اعتصام"]


def test_whether_said_after_a_clause_is_still_whether(settings: Settings) -> None:
    model = _incidents(quarrel=True)
    records = _reports(settings, model)

    answer = records.answer("بين 2015 و2016، هل وقعت إشكالات في تحركات زحلة؟", "ar")

    assert answer is not None and answer.table is not None and answer.table.count == 1
    assert len(model.prompts) == 1  # judged straight away: no call to ask what it is about


def test_who_did_something_long_ago_is_not_the_people_of_the_tables(settings: Settings) -> None:
    """«مين أصدر جريدة الأهرام؟»: no list, the model says, and that stands. The people's
    table was read for it, and sixty-two names of rallies were the answer."""
    records, model = _library(settings, _plan("none"))

    assert records.answer("مين احتل بعلبك سنة 2010؟", "ar") is None
    assert len(model.prompts) == 1


def test_who_and_another_question_is_the_people_whatever_column_the_model_names(
    settings: Settings,
) -> None:
    """For «لماذا تحرّك نادي البيئة ... ومن شارك؟» the model named the events' column of
    committees. The list is the people's; the reason is the search's to give."""
    records, _ = _library(settings, _plan("T2", "المدينة"))

    answer = records.answer("أين كانت تحركات آذار 2010؟ ومن شارك فيها", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.columns[0] == "الاسم" and not answer.table.beside_text


def test_how_many_of_something_is_its_rows_counted(settings: Settings) -> None:
    """«كم مسيرة نُظّمت في حلبا؟» was answered with the three places they were held at."""
    records = _reports(settings, _Reads("ملخص شهري", "المدينة", {}, ("اعتصام",)))

    answer = records.answer("كم اعتصامًا حصل سنة 2015؟", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 2 and answer.table.columns[1] == "تاريخ التحرك"


def test_all_of_them_is_all_of_them_with_a_letter_written_on_to_it(settings: Settings) -> None:
    """«أعطني لائحة بكل الاعتصامات ...»: «بكل» is «كل»; it was left to the search, which
    took thirty-six seconds over it."""
    records = _reports(settings, _Reads("ملخص شهري", "", {}, ()))

    answer = records.answer("أعطني لائحة بكل الاعتصامات مع أعداد المشاركين", "ar")

    assert answer is not None and answer.table is not None
    assert answer.table.count == 2 and answer.table.conditions == ["النوع = اعتصام"]
