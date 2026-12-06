"""Answers read from every row of the documents' tables.

A search hands the answer model eighteen passages. "Who took part between 2010 and
2015?" has thousands of names in hundreds of lists: no model reads them in one answer,
and none writes them out without dropping and inventing some (Ali, 2026-11-11: "each
question can return thousands of names ... large data and large answers").

So the list is not the model's to write. The tables of every document are kept as rows
with the day they are dated (RecordIndexer, 0036_records.sql). For a question that
names a period, or a name the tables hold, the model is shown which kinds of tables
there are and says which one answers, which column to list and what the question limits
it to (chat_records.md); every row is then read, filtered and counted here. One short
model call whatever the size of the answer, and the same answer every time.

A document written under headings -- a field report with its "Facts", "Speeches" and
"Incidents" -- is kept as one row too, a heading a column (fields_in): asked «هل حصل
إشكالات في تحركات سنة 2015؟» the search read eleven summaries and answered that none
was mentioned, with ten in the year's reports (Ali's test of the archive, 2026-11-11).
What every report says under one heading is put before the model once, each different
text once, and it says which of them report what is asked (chat_records_select.md).

Whatever is not such a question is left alone: `RecordAnswers.answer` returns None and
the chat goes on to its search.
"""

# ruff: noqa: RUF001
from __future__ import annotations

import json
import logging
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from offline_analyzer.core.models import AnswerTable, ChatAnswer, ChatTrace, ContextChunk
from offline_analyzer.core.ports import DocumentRepository, LanguageModel
from offline_analyzer.llm.prompts.loader import digest, render
from offline_analyzer.nlp.periods import Period, document_day, find_period, is_day, is_month
from offline_analyzer.processing.cleaning import fold_name
from offline_analyzer.services.chat_trace import record
from offline_analyzer.storage.sqlite.record_repository import (
    RecordRow,
    SqliteRecordStore,
    TableOf,
)

logger = logging.getLogger(__name__)

#: A table row in a page's text: its cells, as every reader writes them (docx.py, pptx.py).
_SEPARATOR = re.compile(r"(?:^| )\|(?: |$)")
#: A cell a question can be about by naming it: a name of a few words, in a column of
#: names. Not every cell: «لجنة المزارعين» is in a thousand rows and in many questions
#: that ask something else about it, and those belong to the search.
_NAMED_WORDS = (2, 6)
_NAME_COLUMNS = ("اسم", "name", "nom")
_NAMED_CHARS = 80
_HEAD_CHARS = 500
#: Documents read in one transaction.
_BATCH = 200
#: What is read of a document. Raised when it grows, so that the documents kept by an
#: earlier reading are read again (0038_record_reading.sql). 2: the forms.
READING = 2

#: A document written under headings is a form: one row of a table of its own kind,
#: its labelled lines («الموضوع: ...») and its headings («خامسًا: الحوادث») the columns.
_FORM = "form: "
_LABELLED = re.compile(r"^(?P<label>[^:|.؟?!،,;()\d]{2,40}?)\s*:\s+(?P<value>\S.*)$")
_NUMBERED_HEADING = re.compile(r"^\(?\d{1,2}[.)\-]\s+(?P<name>\S.*)$")
#: «أولًا: الوقائع», "First: the facts": the heading is what follows.
_ORDINALS = frozenset(
    [
        "اولا",
        "ثانيا",
        "ثالثا",
        "رابعا",
        "خامسا",
        "سادسا",
        "سابعا",
        "ثامنا",
        "تاسعا",
        "عاشرا",
        "first",
        "second",
        "third",
        "fourth",
        "fifth",
        "sixth",
        "seventh",
        "eighth",
        "ninth",
        "tenth",
        "firstly",
        "secondly",
        "thirdly",
    ]
)
_ENDS_A_SENTENCE = ".؟?!،,;:؛"
_HEADING_WORDS = 6
_HEADING_CHARS = 60
_LABEL_WORDS = 4
#: How much of what a heading has under it is kept.
_FIELD_CHARS = 600
#: Fewer labelled lines and headings than this is a letter, not a form.
_FORM_FIELDS = 3
#: Fewer documents written one way than this are not a kind of document.
_FORM_DOCUMENTS = 3
#: A column of a form whose cells are this long is text to be read, not values to count.
_TEXT_CHARS = 30
#: How much is shown of the sentence that names someone.
_SENTENCE_SHOWN = 240
#: How much of a long cell the model is shown of a row, and of a value.
_CELL_SHOWN = 60
_VALUE_SHOWN = 160
#: Which of the texts under a heading report what is asked: this many different texts a
#: call, this many calls. More different texts than that are the search's to answer.
_SELECT_BATCH = 30
_SELECT_CALLS = 3
#: Room for the reply: so much whatever the texts, and so much for each of them.
_SELECT_TOKENS = (80, 40)
#: Each text judged in its turn -- what it says happened, then whether that is what is
#: asked. Asked only for the numbers of the texts that fit, the model chose «واستُكمل
#: التحرك من دون إشكال» for a question about «إشكالات», and a quarrel "without injuries"
#: for one about injuries: 8 right of 16, and 15 of 16 this way (records-check/
#: select_check.py, 2026-11-11).
_SELECT_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "texts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"},
                    "happened": {"type": "string"},
                    "asked": {"type": "boolean"},
                },
                "required": ["n", "happened", "asked"],
            },
        }
    },
    "required": ["texts"],
}
#: A question that wants something told -- explained, described, in detail -- is the
#: search's and the model's to write, unless it wants it of every record there is.
_EXPLAINS = re.compile(
    r"(?<!\w)(?:اشرح\w*|شرح|فسر\w*|وضح\w*|توضيح|تفاصيل|التفاصيل|بالتفصيل|مفصل|مفصله|لخص\w*|"
    r"ملخص|تلخيص|explain\w*|describe\w*|description|details?|detailed|summar\w+|"
    r"expliqu\w+|decri\w+)(?!\w)"
)
_HEADING_TOKENS = 20
#: The kinds of report asked which of their headings records what a question asks about.
_FORMS_ASKED = 2
_HEADING_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"recorded_here": {"type": "boolean"}},
    "required": ["recorded_here"],
}
#: What a text that reports nothing is said to report.
_NOTHING = frozenset({"nothing", "none", "nothing happened", "no incident", ""})
#: A kind of table written in this many documents makes a library one of records: only
#: there is a question that names no period read from the rows.
_REPEATED = 5

#: The model's side: which table, which column, and what the question limits the list
#: to, in words. Where each limit applies -- a column's value, or whose document it is --
#: is worked out here (_rows_answer): asked to say it, the model put «في جبيل» on the
#: column of where each person lives and the question's dates on the column of dates
#: (the archive test, 2026-11-11).
_PLAN_TOKENS = 200
_PLAN_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "table": {"type": "string"},
        "column": {"type": "string"},
        "limits": {"type": "array", "items": {"type": "string"}},
        "names": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["table", "column", "limits", "names"],
}
#: A column of this many different values or fewer says what kind a row is (a role, a
#: status), and one cell may say two: «منظم وخطيب», "chair / speaker".
_FEW_VALUES = 50
_AND = re.compile(r"\s*[،,;؛/]\s*|\s+(?:and|et)\s+|\s+و(?=\w)")
#: A question that asks for one figure worked out of the rows -- a share, an average, the
#: largest -- is not a list, and listing a column is not its answer: it goes to the
#: search. ("What share of all late balances was in the Tripoli branch?" was answered
#: with the seven values of a column -- the hand-test questions, 2026-11-11.)
_ONE_FIGURE = re.compile(
    r"(?<!\w)(?:share|percentage|percent|average|mean|total|sum|largest|biggest|highest|"
    r"lowest|smallest|most|least|pourcentage|moyenne|somme|"
    r"نسبه|حصه|متوسط|معدل|مجموع|اجمالي|اكبر|اعلي|اصغر|اقل|اكثر)(?!\w)"
)
#: A question that asks how many people: a list of people, counted.
_HOW_MANY_PEOPLE = re.compile(
    r"(?<!\w)(?:كم|how\s+many|combien\s+de)\s+(?:واحد|شخص|شخصا|اشخاص|الاشخاص|فرد|people|persons|"
    r"personnes)(?!\w)"
)
#: A question that opens by asking who. «من» is also "from": «من 2010 إلى 2015», «من
#: حزيران لأيلول» open with a date, not with the asking.
_WHO = re.compile(r"^\W*(?:من|مين|who|whom|qui)\s+(?!\d)(?P<next>\w+)")
#: A question that asks what happened: answered by the rows that carry their own dates
#: (a table of events), whichever table the model chose -- asked «شو صار بين 10 أيار
#: و20 حزيران 2014؟» it listed the 233 people of the period's lists.
_WHAT_HAPPENED = re.compile(
    r"(?<!\w)(?:صار|صارت|حدث|حدثت|حصل|حصلت|جري|جرت|وقع|وقعت|happened|occurred|"
    r"took\s+place|passe|passé)(?!\w)"
)
#: And after another question: «لماذا اعتصموا؟ ومن هم المشاركون», "why ...? and who took
#: part".
_ALSO_WHO = re.compile(
    r"(?:[؟?.!،,;]\s*|\s)و?(?:من|مين)\s+(?:هم|هن|هو|هي|كان|كانوا|شارك\w*|حضر\w*|نظم\w*)(?!\w)"
    r"|(?:[?.!,;]\s*|\sand\s+)who\s+(?:were|was|took|attended|organi[sz]ed|spoke)(?!\w)"
)
#: «اذكر أسماء منظّمي التحركات», "the names of the organisers": who, asked another way.
#: (Left as it was asked, the model listed the events' column of coordinators -- one of
#: the three organisers of each: the earlier sets asked again, 2026-11-11.)
_NAMES_OF = re.compile(r"(?<!\w)(?:اسماء|اسامي|names\s+of|the\s+names|noms\s+des?)(?!\w)")
#: «من شارك», «من حضر», "who attended": everyone listed, whatever each is written as.
_TOOK_PART = re.compile(
    r"(?<!\w)(?:شارك\w*|حضر\w*|المشاركين|المشاركون|الحاضرين|الحاضرون|الحضور|"
    r"attend\w*|took\s+part|participat\w+)(?!\w)"
)
#: A question that names no period and no person, and still asks of every record there
#: is: all of them, whether any, how many, who.
_EVERY = re.compile(
    r"(?<!\w)(?:[بلو]?(?:كل|جميع|كافه|سائر)|all|every|each|tous|toutes|chaque)(?!\w)"
)
_WHETHER = re.compile(r"^\W*(?:هل|did|was|were|is|are|has|have|y\s+a-t-il|est-ce)(?!\w)")
_LATER_WHETHER = re.compile(r"[،,؛;:.]\s*(?:هل|did|was|were|is|are|has|have)(?!\w)")
_HOW_MANY = re.compile(r"(?<!\w)(?:كم|how\s+many|combien)(?!\w)")
#: Words that say something happened, and not what: «هل حصل ...», «وقعت», "took place".
_HAPPENING = frozenset(
    [
        "حصل",
        "حصلت",
        "حدث",
        "حدثت",
        "وقع",
        "وقعت",
        "جري",
        "جرت",
        "صار",
        "صارت",
        "سجل",
        "سجلت",
        "شهد",
        "شهدت",
        "نفذ",
        "نفذت",
        "كان",
        "كانت",
        "احد",
        "شيء",
        "happened",
        "occurred",
        "took",
        "place",
        "held",
        "recorded",
    ]
)
#: The words a question asks with: never what it asks about.
_ASKING = frozenset(
    [
        "مين",
        "شو",
        "وين",
        "كيف",
        "ليش",
        "ليه",
        "قديش",
        "اديش",
        "ايمتي",
        "متي",
        "اين",
        "ماذا",
        "لماذا",
        "هناك",
        "يوجد",
        "who",
        "whom",
        "what",
        "when",
        "where",
        "which",
        "why",
        "how",
        "did",
        "does",
        "was",
        "were",
        "are",
        "any",
        "many",
        "much",
        "there",
    ]
)
#: After these comes what was done, not what it was called: «لماذا تظاهر», «هل اعتصم».
_BEFORE_A_VERB = frozenset(
    ["لماذا", "ليش", "ليه", "لشو", "كيف", "متي", "هل", "why", "how", "when", "did"]
)
#: A word this long is told from another by its letters in order.
_TELLING = 4
#: Words that join names and are not the start or the end of one.
_JOINING = frozenset(
    [
        "في",
        "من",
        "الي",
        "علي",
        "عن",
        "مع",
        "بين",
        "او",
        "و",
        "ثم",
        "حتي",
        "عند",
        "خلال",
        "هل",
        "ما",
        "ماذا",
        "شو",
        "اي",
        "التي",
        "الذي",
        "اللي",
        "كل",
        "the",
        "of",
        "in",
        "on",
        "at",
        "and",
        "or",
        "to",
        "from",
        "by",
        "for",
        "de",
        "du",
        "des",
        "en",
        "et",
        "la",
        "le",
        "les",
        "au",
        "aux",
    ]
)
#: Words that go with a date: «عام 2014», «شهر آذار», "the year 2014". («العام» is also in
#: «النقل العام»: read as a name, «مسيرات عام 2014» became the drivers' rallies.)
_DATE_WORDS = frozenset(
    [
        "سنه",
        "سنوات",
        "عام",
        "العام",
        "اعوام",
        "شهر",
        "الشهر",
        "اشهر",
        "يوم",
        "اليوم",
        "ايام",
        "تاريخ",
        "التاريخ",
        "بتاريخ",
        "فتره",
        "الفتره",
        "year",
        "years",
        "month",
        "months",
        "day",
        "days",
        "date",
        "period",
        "annee",
        "mois",
        "jour",
    ]
)
#: Between two names: either of them.
_EITHER = frozenset({"و", "او", "or", "and", "et", "ou"})
_PUNCTUATION = " " + chr(9) + "؟?!.,،؛;:«»()[]{}" + chr(34) + chr(39)
#: Endings a word loses to be compared with another form of itself: plurals, «ة».
_ENDINGS = ("ات", "ين", "ون", "ه", "es", "s")
_ARTICLES = ("وال", "بال", "فال", "كال", "لل", "ال")
#: Kinds of tables shown to the model, the largest first, and values shown of a column.
#: The table of events is often the smallest: one row an event, where the lists of
#: people have a hundred.
_KINDS_SHOWN = 12
#: Titles read to say what the documents of a kind of table are called, and how many of
#: them a word must be in to be part of that.
_TITLES_READ = 40
_SHARED = 0.8
_VALUES_SHOWN = 12
_EXAMPLE_VALUES = 4

#: How much of an answer is written out. The count is always the whole of it.
LISTED_VALUES = 50000
LISTED_ROWS = 5000
LISTED_DOCUMENTS = 2000
#: How much of it the page shows: the rest is in `ChatAnswer.whole`, which a screen saves
#: as a file. Shown whole, 4,378 names froze the window -- three seconds to draw them,
#: and again at every resize (Ali's test of the archive, 2026-11-11).
LISTED_IN_CHAT = 200
_ITEM = re.compile(r"^(?:\d+\.|-) ")
#: Up to this many values, each comes with the days it was found on.
_DETAILED = 30
_DAYS_SHOWN = 8
_SOURCES = 10

_ALL_TIME = Period(date.min, date.max)


def _fold(text: str) -> str:
    return " ".join(fold_name(text).casefold().split())


# --- reading the tables out of the pages ------------------------------------------------


def tables_in(text: str) -> list[list[list[str]]]:
    """The tables written in a page's text: each a run of lines with the same number of
    cells, the first of them its header. A lone row is not a table."""
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        cells = [cell.strip() for cell in _SEPARATOR.split(line.strip())] if "|" in line else []
        if len(cells) >= 2 and (not current or len(cells) == len(current[0])):
            current.append(cells)
            continue
        if len(current) >= 2:
            tables.append(current)
        current = [cells] if len(cells) >= 2 else []
    return tables


def _prose(text: str) -> str:
    """`text` without its table rows: what a document says of itself before its lists.
    A list's first rows name other towns and other committees -- where its people live,
    which they belong to -- and "in Saida" is not asked of those."""
    return " ".join(line for line in text.splitlines() if "|" not in line)


def _short(text: str) -> bool:
    words = text.split()
    return (
        0 < len(words) <= _HEADING_WORDS
        and len(text) <= _HEADING_CHARS
        and text[-1] not in _ENDS_A_SENTENCE
    )


def _heading(line: str, following: str) -> str | None:
    """The heading a line is, or None: «خامسًا: الحوادث», "3. Decisions", or a short line
    of its own with what it heads under it -- a paragraph or a table."""
    first, colon, rest = line.partition(":")
    if colon and _fold(first) in _ORDINALS:
        return rest.strip() if _short(rest.strip()) else None
    numbered = _NUMBERED_HEADING.match(line)
    if numbered is not None:
        name = numbered.group("name").strip()
        return name if _short(name) and not any(c.isdigit() for c in name) else None
    if ":" in line or not _short(line) or any(c.isdigit() for c in line):
        return None
    if "|" in following:
        return line
    under = len(following.split())
    if under > max(_HEADING_WORDS, len(line.split())) and _LABELLED.match(following) is None:
        return line
    return None


def _before_headings(text: str) -> str:
    """What a document says before its first heading: its title lines and labelled
    lines. What it is about is said there; under the headings it is told at length, in
    words any report shares («التحرك», «المشاركون»)."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    kept: list[str] = []
    for n, line in enumerate(lines):
        if "|" in line:
            continue
        if _heading(line, lines[n + 1] if n + 1 < len(lines) else "") is not None:
            break
        kept.append(line)
    return " ".join(kept)


def fields_in(text: str) -> list[tuple[str, str]]:
    """What a document written as a form says under each of its names: the labelled
    lines before its first heading («الموضوع: ...») and what each heading has under it.
    Nothing for a document that is not one. Rows of tables are the tables' own."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    fields: list[tuple[str, list[str]]] = []
    section: list[str] | None = None
    for n, line in enumerate(lines):
        if "|" in line:
            continue
        heading = _heading(line, lines[n + 1] if n + 1 < len(lines) else "")
        if heading is not None:
            section = []
            fields.append((heading, section))
            continue
        if section is not None:
            section.append(line)
            continue
        labelled = _LABELLED.match(line)
        if labelled is not None and len(labelled.group("label").split()) <= _LABEL_WORDS:
            fields.append((labelled.group("label").strip(), [labelled.group("value").strip()]))
    kept: dict[str, str] = {}
    names: set[str] = set()
    for name, parts in fields:
        said = " ".join(parts).strip()
        if said and _fold(name) not in names:
            names.add(_fold(name))
            kept[name] = said[:_FIELD_CHARS]
    return list(kept.items()) if len(kept) >= _FORM_FIELDS else []


def _form(fields: Sequence[tuple[str, str]]) -> TableOf:
    """A document's fields as the one row of a table: every document of its kind has
    the same header, so together they are one table, a document a row."""
    names = [name for name, _ in fields]
    return TableOf(
        page=1,
        position=0,
        header=names,
        kind=_FORM + " | ".join(_fold(name) for name in names),
        rows=[(None, [said for _, said in fields])],
        named=[],
    )


def _table(page: int, position: int, lines: list[list[str]]) -> TableOf:
    header, body = lines[0], lines[1:]
    # A column of dates is told from its first rows, so that the other hundred thousand
    # cells are not each read as a date.
    dated = [
        column
        for column in range(len(header))
        if all(any(c.isdigit() for c in row[column]) and is_day(row[column]) for row in body[:3])
    ]
    names = [
        column
        for column, cell in enumerate(header)
        if any(word in _fold(cell) for word in _NAME_COLUMNS)
    ]
    rows: list[tuple[date | None, list[str]]] = []
    named: list[tuple[int, int, str]] = []
    for n, cells in enumerate(body, 1):
        rows.append((is_day(cells[dated[0]]) if dated else None, cells))
        for column in names:
            cell = cells[column]
            folded = _fold(cell)
            words = folded.count(" ") + 1
            if (
                _NAMED_WORDS[0] <= words <= _NAMED_WORDS[1]
                and len(folded) <= _NAMED_CHARS
                and not any(c.isdigit() for c in folded)
            ):
                named.append((n, column, folded))
    return TableOf(
        page=page,
        position=position,
        header=header,
        kind=" | ".join(_fold(cell) for cell in header),
        rows=rows,
        named=named,
    )


class RecordIndexer:
    """Keeps the tables of the documents as rows. `sync` reads the documents not read
    yet (and those changed since), so a library imported before this existed, and every
    import after, is covered without a step of its own."""

    def __init__(self, store: SqliteRecordStore, documents: DocumentRepository) -> None:
        self._store = store
        self._documents = documents
        self._lock = threading.Lock()

    def sync(self) -> int:
        """Read what is not read yet. Returns how many documents that was."""
        with self._lock:
            unread = self._store.unread(READING)
            for at in range(0, len(unread), _BATCH):
                self._store.write_many(
                    (
                        read
                        for read in map(self._read, unread[at : at + _BATCH])
                        if read is not None
                    ),
                    READING,
                )
            if unread:
                logger.info("Records: read the tables of %d documents", len(unread))
            return len(unread)

    def _read(self, document_id: str) -> tuple[str, date | None, str, Sequence[TableOf]] | None:
        document = self._documents.get(document_id)
        if document is None:
            return None
        pages = self._documents.get_pages(document_id)
        title = document.title or document.path.stem
        opening = pages[0].text if pages else ""
        tables = [
            _table(page.number, position, lines)
            for page in pages
            for position, lines in enumerate(tables_in(page.text), 1)
        ]
        # A form, unless it is a list with a few lines over it: «كشف بأسماء المشاركين» is
        # its fifty rows, not the date and the title written above them.
        fields = fields_in("\n".join(page.text for page in pages))
        if len(fields) > max((len(table.rows) for table in tables), default=0):
            tables.append(_form(fields))
        return (
            document_id,
            document_day(title, opening),
            _fold(f"{title} {_before_headings(opening)[:_HEAD_CHARS]}"),
            tables,
        )


# --- answering ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Kind:
    """The rows of one kind of table: same columns, whichever documents they are in."""

    label: str
    header: list[str]
    rows: list[RecordRow]

    @property
    def form(self) -> bool:
        """Documents written under the same headings, a document a row."""
        return self.rows[0].kind.startswith(_FORM)

    def text(self, column: int) -> bool:
        """Whether a column of a form holds text to be read: sentences, not values."""
        if not self.form:
            return False
        cells = [row.cells[column] for row in self.rows[:40] if row.cells[column].strip()]
        return bool(cells) and sorted(map(len, cells))[len(cells) // 2] >= _TEXT_CHARS

    def column(self, name: str) -> int | None:
        wanted = _fold(name)
        folded = [_fold(cell) for cell in self.header]
        if wanted in folded:
            return folded.index(wanted)
        return next((n for n, cell in enumerate(folded) if wanted and wanted in cell), None)


@dataclass(frozen=True, slots=True)
class _Plan:
    kind: _Kind | None  # None: the documents themselves
    column: int | None  # None: whole rows
    #: What the model worked out the question limits the list to: values of the columns
    #: it was shown. And the names it read in the question.
    limits: list[str]
    names: list[str]
    #: The table is this program's choice, not the model's: when it holds nothing for the
    #: question, that is no answer -- the question is left to the search.
    guessed: bool = False


_MONTHS = {
    "ar": (
        "كانون_الثاني شباط آذار نيسان أيار حزيران تموز آب أيلول تشرين_الأول تشرين_الثاني "
        "كانون_الأول"
    ),
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec",
    "fr": "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.",
}

_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "values": '**{n}** different values in the column "{column}": {rows} rows of {tables} '
        "tables in {documents} documents, {period}.",
        "rows": "**{rows}** rows of {tables} tables in {documents} documents, {period}.",
        "documents": "**{n}** documents dated {period}:",
        "none": "No row matches, {period}.",
        "no_documents": "No document is dated {period}.",
        "conditions": "Conditions: {list}.",
        "equals": "{column} = {value}",
        "in_document": 'the document says "{word}"',
        "unused": '**Note:** "{word}" is in no title of a document and in no table, so the list '
        "is not limited to it.",
        "table": 'Table: {columns} (for example in "{title}").',
        "counted": "The number after each value is how many rows it is in, the most first.",
        "in_file": "... and {n} more ({total} in all).",
        "col_times": "Times",
        "col_first": "First",
        "col_last": "Last",
        "col_day": "Date",
        "col_document": "Document",
        "col_details": "Details",
        "values_caption": 'different values in the column "{column}" · {rows} rows · '
        "{documents} documents · {period}",
        "rows_caption": "rows · {tables} tables · {documents} documents · {period}",
        "documents_caption": "documents dated {period}",
        "where_caption": 'rows naming "{name}" · {documents} documents · {period}',
        "more_values": "... and {n} more values not written out here.",
        "more_rows": "... and {n} more rows not written out here.",
        "more_documents": "... and {n} more documents not written out here.",
        "sources": "Sources (the documents with the most rows): {marks}",
        "other_sources": " and {n} more documents.",
        "where": '"{name}" is in {rows} rows of {documents} documents, {period}.',
        "where_none": '"{name}" is in no table, {period}.',
        "also": "The name is also written in the text of {n} more documents:",
        "year": "in {a}",
        "years": "from {a} to {b}",
        "day": "on {a}",
        "days": "from {a} to {b}",
        "since": "since {a}",
        "until": "until {b}",
        "always": "in all the documents",
        "list_and": ", ",
        "texts": '**{n}** of {of} documents report it under "{field}", {period}.',
        "no_texts": 'None of the {of} documents reports it under "{field}", {period}.',
        "said_there": 'What "{field}" says in them:',
        "counted_as": "Counted as reporting it: {list}",
        "quoted": '"{text}" ({n})',
        "texts_caption": 'of {of} documents report it under "{field}" · {period}',
        "no_texts_caption": 'documents report it under "{field}" · of {of} · {period}',
        "said_instead": 'The table lists what "{field}" says instead.',
        "col_documents": "Documents",
        "without": '**Note:** without the condition "{word}" there are {n} rows.',
        "in_text": "named in the text: {sentence}",
    },
    "ar": {
        "values": "**{n}** قيمة مختلفة في عمود «{column}»: {rows} سطرًا من {tables} جدولًا في "
        "{documents} مستندًا، {period}.",
        "rows": "**{rows}** سطرًا من {tables} جدولًا في {documents} مستندًا، {period}.",
        "documents": "**{n}** مستندًا مؤرّخًا {period}:",
        "none": "لا يوجد أي سطر بهذه الشروط، {period}.",
        "no_documents": "لا يوجد أي مستند مؤرّخ {period}.",
        "conditions": "الشروط: {list}.",
        "equals": "{column} = {value}",
        "in_document": "المستند يذكر «{word}»",
        "unused": "**تنبيه:** «{word}» غير مذكورة في عنوان أي مستند ولا في أي جدول، فالقائمة غير "
        "محصورة بها.",
        "table": "الجدول: {columns} (مثلًا في «{title}»).",
        "counted": "العدد بعد كل قيمة هو عدد الأسطر التي وردت فيها، من الأكثر إلى الأقل.",
        "in_file": "… و{n} أخرى (المجموع {total}).",
        "col_times": "عدد المرات",
        "col_first": "أول مرة",
        "col_last": "آخر مرة",
        "col_day": "التاريخ",
        "col_document": "المستند",
        "col_details": "التفاصيل",
        "values_caption": "قيمة مختلفة في عمود «{column}» · {rows} سطرًا · {documents} مستندًا · "
        "{period}",
        "rows_caption": "سطرًا · {tables} جدولًا · {documents} مستندًا · {period}",
        "documents_caption": "مستندًا مؤرّخًا {period}",
        "where_caption": "سطرًا يذكر «{name}» · {documents} مستندًا · {period}",
        "more_values": "… و{n} قيمة أخرى لم تُكتب هنا.",
        "more_rows": "… و{n} سطرًا آخر لم يُكتب هنا.",
        "more_documents": "… و{n} مستندًا آخر لم يُكتب هنا.",
        "sources": "المصادر (أكثر المستندات أسطرًا): {marks}",
        "other_sources": " و{n} مستندًا آخر.",
        "where": "ورد «{name}» في {rows} سطرًا من {documents} مستندًا، {period}.",
        "where_none": "لم يرد «{name}» في أي جدول، {period}.",
        "also": "وورد الاسم أيضًا في نصّ {n} مستندًا آخر:",
        "year": "سنة {a}",
        "years": "من {a} إلى {b}",
        "day": "في {a}",
        "days": "من {a} إلى {b}",
        "since": "منذ {a}",
        "until": "حتى {b}",
        "always": "في كل المستندات",
        "list_and": "، ",
        "texts": "**{n}** من أصل {of} مستندًا يذكر ذلك في بند «{field}»، {period}.",
        "no_texts": "لا يذكر أي من المستندات الـ{of} ذلك في بند «{field}»، {period}.",
        "said_there": "ما ورد في بند «{field}»:",
        "counted_as": "ما اعتُبر مطابقًا: {list}",
        "quoted": "«{text}» ({n})",
        "texts_caption": "من أصل {of} مستندًا يذكر ذلك في بند «{field}» · {period}",
        "no_texts_caption": "مستندًا يذكر ذلك في بند «{field}» · من أصل {of} · {period}",
        "said_instead": "الجدول يعرض ما ورد في بند «{field}» بدلًا من ذلك.",
        "col_documents": "عدد المستندات",
        "without": "**تنبيه:** من دون شرط «{word}» يوجد {n} سطرًا.",
        "in_text": "مذكور في النص: {sentence}",
    },
    "fr": {
        "values": "**{n}** valeurs différentes dans la colonne « {column} » : {rows} lignes de "
        "{tables} tableaux dans {documents} documents, {period}.",
        "rows": "**{rows}** lignes de {tables} tableaux dans {documents} documents, {period}.",
        "documents": "**{n}** documents datés {period} :",
        "none": "Aucune ligne ne correspond, {period}.",
        "no_documents": "Aucun document n'est daté {period}.",
        "conditions": "Conditions : {list}.",
        "equals": "{column} = {value}",
        "in_document": "le document mentionne « {word} »",
        "unused": "**Remarque :** « {word} » ne figure dans le titre d'aucun document ni dans "
        "aucun tableau : la liste n'y est pas limitée.",
        "table": "Tableau : {columns} (par exemple dans « {title} »).",
        "counted": "Le nombre après chaque valeur est le nombre de lignes où elle figure, "
        "des plus fréquentes aux moins fréquentes.",
        "in_file": "... et {n} autres ({total} en tout).",
        "col_times": "Fois",
        "col_first": "Première",
        "col_last": "Dernière",
        "col_day": "Date",
        "col_document": "Document",
        "col_details": "Détails",
        "values_caption": "valeurs différentes dans la colonne « {column} » · {rows} lignes · "
        "{documents} documents · {period}",
        "rows_caption": "lignes · {tables} tableaux · {documents} documents · {period}",
        "documents_caption": "documents datés {period}",
        "where_caption": "lignes nommant « {name} » · {documents} documents · {period}",
        "more_values": "... et {n} autres valeurs non écrites ici.",
        "more_rows": "... et {n} autres lignes non écrites ici.",
        "more_documents": "... et {n} autres documents non écrits ici.",
        "sources": "Sources (les documents qui ont le plus de lignes) : {marks}",
        "other_sources": " et {n} autres documents.",
        "where": "« {name} » figure dans {rows} lignes de {documents} documents, {period}.",
        "where_none": "« {name} » ne figure dans aucun tableau, {period}.",
        "also": "Le nom est aussi écrit dans le texte de {n} autres documents :",
        "year": "en {a}",
        "years": "de {a} à {b}",
        "day": "le {a}",
        "days": "du {a} au {b}",
        "since": "depuis le {a}",
        "until": "jusqu'au {b}",
        "always": "dans tous les documents",
        "list_and": ", ",
        "texts": "**{n}** documents sur {of} le signalent sous « {field} », {period}.",
        "no_texts": "Aucun des {of} documents ne le signale sous « {field} », {period}.",
        "said_there": "Ce que dit « {field} » dans ces documents :",
        "counted_as": "Compté comme le signalant : {list}",
        "quoted": "« {text} » ({n})",
        "texts_caption": "documents sur {of} le signalent sous « {field} » · {period}",
        "no_texts_caption": "documents le signalent sous « {field} » · sur {of} · {period}",
        "said_instead": "Le tableau montre ce que dit « {field} » à la place.",
        "col_documents": "Documents",
        "without": "**Remarque :** sans la condition « {word} » il y a {n} lignes.",
        "in_text": "nommé dans le texte : {sentence}",
    },
}


class RecordAnswers:
    """The chat's answers from the rows: `answer`, or None for the search to answer."""

    def __init__(
        self,
        *,
        store: SqliteRecordStore,
        documents: DocumentRepository,
        model: LanguageModel,
        mentions: Callable[[str], Sequence[str]] | None = None,
        asks_where: Callable[[str, str], bool] | None = None,
    ) -> None:
        """`mentions`: the ids of the documents whose text writes a name, for the ones
        that name it outside a table. `asks_where`: whether a question asks only where a
        name is (chat_router's own test), which needs no model at all."""
        self._store = store
        self._documents = documents
        self._model = model
        self._mentions = mentions
        self._asks_where = asks_where
        self._indexer = RecordIndexer(store, documents)
        #: The words of the tables' headers and the forms' headings, as a question may
        #: write them. Read when first asked for, and again after documents are read.
        self._vocabulary: set[str] | None = None

    @property
    def indexer(self) -> RecordIndexer:
        return self._indexer

    def dated(self, period: Period) -> bool:
        """Whether the library has anything dated in `period`."""
        self._indexer.sync()
        return self._store.any_between(period.start, period.end)

    def answer(
        self,
        question: str,
        language: str | None = None,
        *,
        scope: frozenset[str] | None = None,
        trace: ChatTrace | None = None,
    ) -> ChatAnswer | None:
        """The answer read from the rows, or None for the search to answer. A list longer
        than the page shows comes with its opening as `text` and all of it as `whole`."""
        answer = self._answer(question, language, scope=scope, trace=trace)
        if answer is None:
            return None
        lines = answer.text.split(chr(10))
        items = [n for n, line in enumerate(lines) if _ITEM.match(line)]
        if len(items) <= LISTED_IN_CHAT:
            return answer
        words = _WORDS[language if language in _WORDS else "en"]
        more = words["in_file"].format(n=len(items) - LISTED_IN_CHAT, total=len(items))
        shown = [*lines[: items[LISTED_IN_CHAT]], "", more, *lines[items[-1] + 1 :]]
        return answer.model_copy(update={"text": chr(10).join(shown), "whole": answer.text})

    def _answer(
        self,
        question: str,
        language: str | None = None,
        *,
        scope: frozenset[str] | None = None,
        trace: ChatTrace | None = None,
    ) -> ChatAnswer | None:
        period = find_period(question)
        folded = _fold(question)
        if (period is None and " " not in folded) or _ONE_FIGURE.search(folded):
            return None
        if self._indexer.sync():
            self._vocabulary = None
        name = self._named(folded)
        # No period and no name: every row there is, for a question that asks of all of
        # them -- «اشرح لي عن كل الاعتصامات مع عدد المشاركين», «هل حصل إطلاق نار؟» -- in a
        # library of records. (The first was left to the search, which read ten lists
        # of the three hundred and went round in a circle: Ali's test, 2026-11-11.)
        everything = period is None and name is None
        if everything and not (
            _asks_of_all(folded) and self._store.repeated(_REPEATED) and self._speaks_of(folded)
        ):
            return None
        if name is None and _EXPLAINS.search(folded) and not _EVERY.search(folded):
            # «ممكن شرح مفصل عن الحادثة»: one event, to be told -- answered with the two
            # rows of a summary that named its town (the second run of Ali's questions).
            return None
        language = language if language in _WORDS else "en"
        if everything:
            rows = [r for r in self._store.all_rows() if _within(r, scope)]
            dated: list[tuple[str, date]] = []
        elif name is not None and period is None:
            if self._asks_where is not None and self._asks_where(question, name):
                return self._where(name, language, scope)
            rows = [r for r in self._store.rows_holding(name) if _within(r, scope)]
            dated = []
        else:
            assert period is not None
            if not self._store.any_between(period.start, period.end):
                return None
            rows = [
                r for r in self._store.rows_between(period.start, period.end) if _within(r, scope)
            ]
            dated = [
                (d.document_id, d.day)
                for d in self._store.documents_between(period.start, period.end)
                if scope is None or d.document_id in scope
            ]
        if not rows and not dated:
            return None
        kinds = self._kinds(rows)
        otherwise: ChatAnswer | None = None
        if name is None and not _asks_who(folded):
            reported, otherwise = self._from_reports(
                question, folded, kinds, period or _ALL_TIME, language, trace
            )
            if reported is not None:
                return reported
        plan = self._plan(question, period, kinds, len(dated), name, trace)
        if plan is None and period is not None and _ALSO_WHO.search(folded) is not None:
            # «لماذا تظاهر المزارعون في بعلبك سنة 2013 ومن شارك؟»: "none", the model says
            # of a question that asks why -- and it asks who as well. The largest table
            # of people is read; if it holds nothing for the question, the search answers.
            # Only then: of «مين أصدر جريدة الأهرام؟» "none" is the answer, and read from
            # the people's table it was sixty-two names of rallies (the hand-test check).
            for kind in kinds:
                column = next((n for n, header in enumerate(kind.header) if _names(header)), None)
                if column is not None:
                    plan = _Plan(kind, column, [], [], guessed=True)
                    break
        if plan is None:
            return otherwise
        asked = period or _ALL_TIME
        if plan.kind is None:
            if otherwise is not None:
                return otherwise
            if plan.names and dated:
                heads = self._store.heads({document_id for document_id, _ in dated})
                for limit in plan.names:
                    forms = _forms(limit)
                    holding = [
                        d for d in dated if any(form in heads.get(d[0], "") for form in forms)
                    ]
                    dated = holding or dated
            return self._documents_answer(dated, asked, language) if dated else None
        plan = _checked(plan, folded, name, kinds)
        if plan is None:
            return otherwise
        return self._rows_answer(plan, asked, language, question, trace, kinds) or otherwise

    def _speaks_of(self, folded: str) -> bool:
        """Whether a question uses a word the tables' columns or the forms' headings are
        called by -- «المشاركين», «عدد», «الحوادث» -- in any form of it. A question that
        names no period is put to the model only then: in a library of books and
        contracts beside its records, «مين أصدر جريدة الأهرام؟» is not about the rows,
        and asking cost it two seconds (the hand-test questions, 2026-11-11)."""
        if self._vocabulary is None:
            # The names of the columns and headings, and what the columns of few values
            # hold: «كم تظاهرة حصلت في صور؟» names a kind of event and a town.
            values: dict[tuple[str, int], set[str]] = {}
            for row in self._store.all_rows():
                for column, cell in enumerate(row.cells):
                    held = values.setdefault((row.kind, column), set())
                    if len(held) <= _FEW_VALUES and len(cell) <= _NAMED_CHARS:
                        held.add(cell)
            said = [cell for header in self._store.headers() for cell in header]
            said += [cell for held in values.values() if len(held) <= _FEW_VALUES for cell in held]
            self._vocabulary = {
                stem
                for cell in said
                for word in _fold(cell).split()
                # Not the words of a date: «إيجار» has the letters of «أيار».
                if len(word) >= 3
                and word not in _JOINING
                and not word.isdigit()
                and not _of_a_date(word)
                for stem in _stems(word)
            }
        asked = {
            stem
            for word in map(_letters, folded.split())
            if len(word) >= 3
            and word not in _JOINING
            and word not in _ASKING
            and not _of_a_date(word)
            for stem in _stems(word)
        }
        # The same word, or another form of it when it is long enough to tell: «مين» has
        # the letters of «مدينة» in it.
        return bool(asked & self._vocabulary) or any(
            _same_word(word, known)
            for word in asked
            for known in self._vocabulary
            if min(len(word), len(known)) >= _TELLING
        )

    # --- the model's part ---------------------------------------------------------------

    def _named(self, folded: str) -> str | None:
        """The longest run of the question's words that is a cell of some table."""
        words = re.findall(r"[^\W\d_]+", folded)
        runs = {
            " ".join(words[at : at + size])
            for size in range(_NAMED_WORDS[0], _NAMED_WORDS[1] + 1)
            for at in range(len(words) - size + 1)
        }
        known = self._store.known(runs) if runs else set()
        return max(known, key=lambda run: (run.count(" "), len(run)), default=None)

    def _kinds(self, rows: Sequence[RecordRow]) -> list[_Kind]:
        grouped: dict[str, list[RecordRow]] = {}
        for row in rows:
            grouped.setdefault(row.kind, []).append(row)
        # A form is a kind when several documents are written that way, not one.
        kept = [
            group
            for group in grouped.values()
            if len(group) >= _FORM_DOCUMENTS or not group[0].kind.startswith(_FORM)
        ]
        largest = sorted(kept, key=len, reverse=True)[:_KINDS_SHOWN]
        return [_Kind(f"T{n}", group[0].header, group) for n, group in enumerate(largest, 1)]

    def _plan(
        self,
        question: str,
        period: Period | None,
        kinds: Sequence[_Kind],
        documents: int,
        name: str | None,
        trace: ChatTrace | None,
    ) -> _Plan | None:
        if period is not None:
            found = (
                f"The question asks about the period {_period(period, 'en')}. In the documents "
                f"dated in that period the program found {documents} documents and these tables:"
            )
        elif name is not None:
            found = "The question names something the tables hold. The program found these tables:"
        else:
            found = (
                "The question names no period: it asks about all the documents. The program "
                "found these tables in them:"
            )
        prompt = render(
            "chat_records",
            found=found,
            tables="\n".join(self._described(kind) for kind in kinds) or "(no table)",
            named=_names_hint(name, kinds),
            question=question,
        )
        if trace is not None:
            trace.prompts["chat_records"] = digest("chat_records")
        with record(
            trace,
            "records",
            model=self._model.name,
            prompt_chars=len(prompt),
            max_tokens=_PLAN_TOKENS,
            temperature=0.0,
        ):
            reply = self._model.complete(
                prompt, max_tokens=_PLAN_TOKENS, temperature=0.0, json_schema=_PLAN_SCHEMA
            )
        try:
            data = json.loads(reply)
            table = str(data["table"]).strip()
            column = str(data.get("column") or "").strip()
            limits = [str(limit).strip() for limit in data.get("limits") or []]
            names = [str(name).strip() for name in data.get("names") or []]
        except (json.JSONDecodeError, AttributeError, KeyError, TypeError, ValueError):
            logger.info("Records plan unreadable (%r); left to the search", reply[:200])
            return None
        logger.info(
            "Records plan for %r: table %s, column %r, limits %r, names %r",
            question,
            table,
            column,
            limits,
            names,
        )
        limits = [limit for limit in limits if limit]
        names = [name for name in names if name]
        if table.casefold() == "documents":
            return _Plan(None, None, limits, names)
        kind = next((k for k in kinds if k.label.casefold() == table.casefold()), None)
        if kind is None:
            return None
        return _Plan(kind, kind.column(column) if column else None, limits, names)

    def _recorded(self, kind: _Kind) -> dict[int, list[str]]:
        """The headings of a form under which its documents say one of a few things, each
        with those things: «الحوادث» of six hundred reports is six sentences. What every
        document says under them can be read; a heading where each says its own -- the
        account of the day -- is the search's."""
        found: dict[int, list[str]] = {}
        for column in range(len(kind.header)):
            if not kind.text(column):
                continue
            values: dict[str, str] = {}
            for row in kind.rows:
                cell = row.cells[column].strip()
                if cell:
                    values.setdefault(_fold(cell), cell)
                if len(values) > _VALUES_SHOWN:
                    break
            if 1 < len(values) <= _VALUES_SHOWN and len(kind.rows) >= 2 * len(values):
                found[column] = list(values.values())
        return found

    def _about(
        self,
        kind: _Kind,
        column: int,
        texts: Sequence[str],
        question: str,
        trace: ChatTrace | None,
    ) -> bool:
        """Whether a question is about what the reports record under one heading -- an
        incident, a delay -- and not about the events themselves or the people: one short
        call, before the texts are judged one by one (chat_records_heading.md)."""
        called = self._called(kind)
        prompt = render(
            "chat_records_heading",
            count=str(len(kind.rows)),
            called=f', called "{called}"' if called else "",
            field=kind.header[column],
            texts="\n".join(f"- {_clipped(text, _VALUE_SHOWN)}" for text in texts),
            question=question,
        )
        if trace is not None:
            trace.prompts["chat_records_heading"] = digest("chat_records_heading")
        with record(
            trace,
            "records",
            model=self._model.name,
            prompt_chars=len(prompt),
            max_tokens=_HEADING_TOKENS,
            temperature=0.0,
        ):
            reply = self._model.complete(
                prompt, max_tokens=_HEADING_TOKENS, temperature=0.0, json_schema=_HEADING_SCHEMA
            )
        try:
            return bool(json.loads(reply)["recorded_here"])
        except (json.JSONDecodeError, KeyError, TypeError):
            return False

    def _from_reports(
        self,
        question: str,
        folded: str,
        kinds: Sequence[_Kind],
        period: Period,
        language: str,
        trace: ChatTrace | None,
    ) -> tuple[ChatAnswer | None, ChatAnswer | None]:
        """The answer read from what the reports say under one of their headings, when
        the question is about that; and, for a question that asks whether something
        happened and none of them says it did, the answer that none does -- to give if
        the tables have nothing to say of it either.

        Settled here, before the model is asked which table: asked that, it sent «هل
        وقعت مشادات كلامية في تحركات سنة 2019؟» to the table of events and listed their
        kinds, and «هل سُجّل سقوط جرحى؟» the same (the unseen set, 2026-11-11). A question
        that asks whether something happened has its texts judged straight away; any
        other is first asked, in one short call, whether it is about that part of the
        reports at all -- «ما هي التحركات التي جرت في جونية؟» is not.
        """
        whether = _asks_whether(folded)
        none_does: ChatAnswer | None = None
        for kind in [k for k in kinds if k.form][:_FORMS_ASKED]:
            for column, texts in list(self._recorded(kind).items())[:_FORMS_ASKED]:
                if not whether and not self._about(kind, column, texts, question, trace):
                    continue
                plan = _Plan(kind, column, [], [])
                rows, conditions, notes, _ = self._limited(plan, question, language)
                if not rows:
                    continue
                ordered = _by_text(rows, column)
                judged = self._selected(
                    [group[0].cells[column].strip() for group in ordered],
                    kind.header[column],
                    question,
                    trace,
                )
                if judged is None:
                    continue
                answer = self._texts_answer(
                    kind,
                    column,
                    rows,
                    ordered,
                    judged,
                    conditions,
                    notes,
                    _period(period, language),
                    language,
                )
                if judged:
                    return answer, None
                # None of them reports it. Of «هل حصل إطلاق نار؟» that is the answer; of
                # «هل حصل اعتصام في صيدا؟» the table of events has more to say. Which it is
                # is asked in one short call; where that says it is about the events, the
                # table is asked next, and this is given if it has nothing.
                if whether and self._about(kind, column, texts, question, trace):
                    return answer, None
                if whether and none_does is None:
                    none_does = answer
        return None, none_does

    def _described(self, kind: _Kind) -> str:
        """One kind of table as the model is shown it: how much of it there is, what
        its documents are called, its columns, a row, and what the columns hold."""
        first = kind.rows[0]
        tables = len({row.table_id for row in kind.rows})
        called = self._called(kind)
        if kind.form:
            return self._described_form(kind, called)
        else:
            lines = [
                f"{kind.label}: {tables} tables, {len(kind.rows)} rows"
                + (f', in documents called "{called}"' if called else ""),
                "  columns: " + " | ".join(kind.header),
                "  a row: " + " | ".join(first.cells),
            ]
        for column, header in enumerate(kind.header):
            values: dict[str, str] = {}
            for row in kind.rows:
                cell = row.cells[column].strip()
                if cell and not cell.isdigit():
                    values.setdefault(_fold(cell), cell)
                if len(values) > 4 * _VALUES_SHOWN:
                    break
            shown = list(values.values())
            if not shown or len(shown) == len(kind.rows) or is_day(shown[0]) is not None:
                continue  # numbers, a value a row, dates: nothing to choose from
            if len(shown) <= _VALUES_SHOWN:
                lines.append(f'  values of "{header}": ' + ", ".join(shown))
            else:
                lines.append(
                    f'  "{header}" has many different values, for example '
                    + ", ".join(shown[:_EXAMPLE_VALUES])
                )
        return "\n".join(lines)

    def _described_form(self, kind: _Kind, called: str) -> str:
        """Documents written under the same headings, as the model is shown them: the
        headings, and what is said under one where the documents say the same few things
        -- «الحوادث» of six hundred reports is six sentences. A heading under which every
        document says its own is only named: the model chooses a heading, it does not
        read what is under it."""
        lines = [
            f"{kind.label}: {len(kind.rows)} documents of one type"
            + (f', called "{called}"' if called else "")
            + ", each written under the same headings (a document is a row, a heading a column)"
        ]
        own: list[str] = []
        for column, header in enumerate(kind.header):
            values: dict[str, str] = {}
            for row in kind.rows:
                cell = row.cells[column].strip()
                if cell:
                    values.setdefault(_fold(cell), cell)
                if len(values) > _VALUES_SHOWN:
                    break
            shown = list(values.values())
            if not shown or (len(shown) == 1 and len(kind.rows) > 1):
                continue  # the same in every document: it says nothing of any one
            if len(shown) <= _VALUES_SHOWN and len(kind.rows) >= 2 * len(shown):
                lines.append(
                    f'  under "{header}" the documents say one of: '
                    + " / ".join(_clipped(value, _VALUE_SHOWN) for value in shown)
                )
            else:
                own.append(f'"{header}"')
        if own:
            lines.append("  headings under which each document says its own: " + ", ".join(own))
        return "\n".join(lines)

    def _called(self, kind: _Kind) -> str:
        """What the documents of a kind are called: the words most of their titles share,
        in the order of a title. «كشف بأسماء المشاركين ...» of three hundred rallies is
        "كشف بأسماء المشاركين"; shown one whole title, the model chose the table whose
        example happened to name the committee the question asked about."""
        ids = list(dict.fromkeys(row.document_id for row in kind.rows))
        read = ids[:: max(1, len(ids) // _TITLES_READ)][:_TITLES_READ]
        titles = [
            (document.title or document.path.stem).split()
            for document in map(self._documents.get, read)
            if document is not None
        ]
        if not titles:
            return ""
        counts = Counter(word for title in titles for word in set(title))
        return " ".join(
            word
            for word in titles[0]
            if counts[word] >= _SHARED * len(titles) and not any(c.isdigit() for c in word)
        )

    # --- the program's part -------------------------------------------------------------

    def _limited(
        self, plan: _Plan, question: str, language: str
    ) -> tuple[list[RecordRow], list[str], list[str], list[str]]:
        """The rows of the plan's table that the question asks for, the conditions that
        were applied, what could not be, and the words of the question that limited
        nothing.

        What limits the list is read from the question's own words, here: every run of
        them that is a value of a column, or that the documents say of themselves in
        their title and opening lines. The model's limits were not enough to go by: it
        answered «تحركات رابطة المتقاعدين في زحلة» with the drivers' committee of
        Baalbek, a value it had been shown, and left «اعتصامات» out (the fresh
        questions, 2026-11-11). From the model comes only what the words do not say
        outright: «نظّم» is the role «منظم».

        A list of people is limited by what their document says of itself first: «من
        شارك في تحركات صيدا» are the lists of Saida's rallies, not the people who live
        there. A list of whole rows -- events, one person's rows -- is limited by what
        the rows say first: «ماذا حصل في صيدا» are the rows whose town is Saida,
        whoever's record they are written in.
        """
        words = _WORDS[language]
        kind = plan.kind
        assert kind is not None
        rows = kind.rows
        people = plan.column is not None and _names(kind.header[plan.column])
        heads = self._store.heads({row.document_id for row in rows})
        stems = {
            doc: {s for word in head.split() for s in _stems(word)} for doc, head in heads.items()
        }
        # Each column's different cells by what they say, worked out once.
        says: list[dict[str, set[str]]] = []
        for column in range(len(kind.header)):
            cells = {row.cells[column] for row in rows}
            few = len(cells) <= _FEW_VALUES
            index: dict[str, set[str]] = {}
            for cell in cells:
                folded = _fold(cell)
                # «منظم وخطيب» is both; a sentence is not the things its commas part.
                several = few and len(folded) <= _NAMED_CHARS
                for key in {folded, *_parts(folded)} if several else {folded}:
                    index.setdefault(key, set()).add(cell)
            says.append(index)
        sizes = [len({row.cells[column] for row in rows}) for column in range(len(kind.header))]

        def column_saying(
            forms: Sequence[str], *, at_most: int | None = None
        ) -> tuple[int, str] | None:
            found = [
                (sizes[column], column, form)
                for column, index in enumerate(says)
                for form in forms
                if form in index and (at_most is None or sizes[column] <= at_most)
            ]
            return min(found)[1:] if found else None

        def column_holding(forms: Sequence[str]) -> tuple[int, set[str]] | None:
            """The column some of whose cells write one of `forms` among other words --
            «سائقي النقل العام» in «تجمع سائقي النقل العام في طرابلس» -- and those cells.
            Of several columns, the one of the fewest different values."""
            found: list[tuple[int, int, set[str]]] = []
            for column, index in enumerate(says):
                cells = {
                    cell
                    for said, held in index.items()
                    if any(f" {form} " in f" {said} " for form in forms)
                    for cell in held
                }
                if cells:
                    found.append((sizes[column], column, cells))
            if not found:
                return None
            _, column, cells = min(found, key=lambda held: held[:2])
            return column, cells

        def column_meaning(forms: Sequence[str]) -> tuple[int, set[str]] | None:
            """The column of few values some of whose cells say a word of `forms` in
            another form of it -- «التظاهرات» is the kind «تظاهرة», «المزارعين» the
            committees with the word in their name -- and those cells."""
            wanted = set(forms)
            found: list[tuple[int, int, set[str]]] = []
            for column, index in enumerate(says):
                if sizes[column] > _FEW_VALUES:
                    continue
                cells = {
                    cell
                    for said, held in index.items()
                    if any(wanted & _stems(word) for word in said.split())
                    for cell in held
                }
                if cells:
                    found.append((sizes[column], column, cells))
            if not found:
                return None
            _, column, cells = min(found, key=lambda held: held[:2])
            return column, cells

        in_column: dict[int, set[str]] = {}
        # What the documents say of themselves: where in the question each limit stands,
        # the documents it holds for, how the question writes it, and whether it is
        # joined to the one before it («زحلة وصيدا»: either town).
        of_documents: list[tuple[int, set[str], str, bool]] = []
        conditions: list[str] = []
        notes: list[str] = []
        asked = _fold(question)
        # The question's words, as written (to say which were used) and folded (to compare).
        said_words = question.split()
        written: list[tuple[str, str]] = []
        # Which of them are its dates: a month always, «عام» and «سنة» before a number --
        # «عام 2014», not «النقل العام في طرابلس».
        dates: list[bool] = []
        for n, word in enumerate(said_words):
            folded_word = _letters(word)
            if folded_word:
                written.append((word.strip(_PUNCTUATION), folded_word))
                dates.append(
                    _dates(folded_word, said_words[n + 1] if n + 1 < len(said_words) else "")
                )
        tokens = [folded for _, folded in written]
        taken: list[range] = []
        every = {row.document_id for row in rows}

        def saying(forms: Sequence[str], one_word: bool) -> set[str]:
            if one_word:
                return {doc for doc in every if stems.get(doc, set()) & set(forms)}
            return {doc for doc in every if any(form in heads.get(doc, "") for form in forms)}

        def resolve(run: Sequence[str], shown: str, at: int) -> bool:
            """Take one run of words as a limit, if it is one. Returns whether it was."""
            forms = _run_forms(run)
            one = len(run) == 1
            # A cell is the word itself, not its stem: «المشاركون» is not the role «مشارك».
            in_cells = column_saying(_run_forms(run, stems=False))
            # A report is limited by what it says of itself in its title and first lines,
            # as a list of people is: its cells are what it tells, at length.
            by_rows = not people and not kind.form
            if by_rows and in_cells is not None:
                in_column.setdefault(in_cells[0], set()).update(says[in_cells[0]][in_cells[1]])
                return True
            if by_rows and len(run) >= 2:
                # A list of events asked for by part of a name its rows write in full.
                within = column_holding(_run_forms(run, stems=False))
                if within is not None:
                    in_column.setdefault(within[0], set()).update(within[1])
                    return True
            if by_rows and one and len(run[0]) >= _TELLING:
                # A list of events asked for by a word its rows write in another form:
                # «اعرض كل التظاهرات في جبيل» listed every event of the town (the fourth
                # set, 2026-11-11).
                meant = column_meaning(forms)
                if meant is not None:
                    in_column.setdefault(meant[0], set()).update(meant[1])
                    return True
            holding = saying(forms, one)
            if holding and holding == every:
                return True  # in every one of them: a word of the question («التحركات»)
            # In none of them, but what documents of this kind say of themselves at other
            # dates -- a town with no rally in the period, a kind of event there was none
            # of: nothing matches. Not the people who live there.
            elsewhere = not holding and self._store.head_holds(
                forms, kind=kind.rows[0].kind, whole=one
            )
            if holding or elsewhere:
                # «زحلة وصيدا»: the «و» is written on to the second name.
                either = (0 < at < len(tokens) and tokens[at - 1] in _EITHER) or (
                    run[0][0] == "و" and not saying(_run_forms(run, attached=False), one)
                )
                of_documents.append((at, holding, shown, either))
                return True
            if in_cells is not None:
                in_column.setdefault(in_cells[0], set()).update(says[in_cells[0]][in_cells[1]])
                return True
            return False

        for size in range(min(_NAMED_WORDS[1], len(tokens)), 0, -1):
            for at in range(len(tokens) - size + 1):
                run = tokens[at : at + size]
                if any(at >= t.start and at + size <= t.stop for t in taken):
                    continue  # part of a longer name already used
                if any(dates[at : at + size]) or (size == 1 and len(run[0]) < 3):
                    continue  # «كانون الثاني», «لأيلول»: the period, read already
                if size == 1 and _of_a_date(run[0]):
                    continue  # «العام» alone is no name, whatever follows it
                if size == 1 and at > 0 and tokens[at - 1] in _BEFORE_A_VERB:
                    continue  # «لماذا تظاهر المزارعون»: they protested, of whatever kind
                if run[0] in _JOINING or run[-1] in _JOINING:
                    continue  # «في صيدا»: the name is «صيدا»
                if resolve(run, " ".join(raw for raw, _ in written[at : at + size]), at):
                    taken.append(range(at, at + size))
        used = {form for t in taken for n in t for form in _run_forms([tokens[n]])}
        # The names the model read in the question. In another language than the
        # documents ("Baalbek"), they are the only reading there is. In the same, they
        # were read above -- and one that no document and no column says is told, so the
        # list is not taken as limited to it.
        for n, name in enumerate(plan.names):
            folded = _fold(name)
            if not folded or find_period(name) is not None:
                continue
            if _script(folded) != _script(asked):
                if not resolve(folded.split(), name, len(tokens) + n):
                    notes.append(words["unused"].format(word=name))
            elif any(form in asked for form in _forms(name)) and not used & {
                form for word in folded.split() for form in _run_forms([word])
            }:
                notes.append(words["unused"].format(word=name))
        # What the model worked out and the question does not say in the table's words
        # («نظّم» is the role «منظم»): only a value of a column it was shown whole, and
        # not beside a value the question names itself.
        said = set(in_column)
        asked_words = [
            form
            for n, token in enumerate(tokens)
            if len(token) >= 3
            and token not in _JOINING
            and not dates[n]
            and not _of_a_date(token)
            and not any(n in t for t in taken)
            for form in _run_forms([token], stems=False)
        ]
        # The value each column of roles has most of: «مشارك», the role of whoever has no
        # other. Never a limit: «من شارك» is everyone listed.
        common: set[str] = set()
        for column in range(len(kind.header)):
            if sizes[column] <= _VALUES_SHOWN and column != plan.column:
                held = Counter(row.cells[column] for row in rows)
                most = max(held.values(), default=0)
                common.update(_fold(cell) for cell, times in held.items() if times == most)
        # What the question says in so many words was placed above, where it belongs:
        # «جونية» of «اعتصامات جونية» is the town of the rallies, and the model's limit
        # put it on the column of where each person lives (the unseen set, 2026-11-11).
        in_so_many_words = f" {' '.join(tokens)} "
        limits = [limit for limit in plan.limits if f" {_fold(limit)} " not in in_so_many_words]
        if people and limits:
            # What a person did is the question's word for it, not however many roles the
            # model lists: for «من نظّم ...» it gave organiser, coordinator and speaker,
            # for «مين شارك ...» organiser and participant (the earlier sets asked again,
            # 2026-11-11). Of several, the ones the question says in another form of the
            # word are kept; and a question about who took part has none.
            named = [
                limit
                for limit in limits
                if _fold(limit) not in common
                and any(
                    _same_word(word, part)
                    for word in asked_words
                    for part in (_parts(_fold(limit)) or [_fold(limit)])
                )
            ]
            listing = any(_fold(limit) in common for limit in limits)
            if _TOOK_PART.search(asked) and not named and (listing or len(limits) > 1):
                limits = []
            elif len(limits) > 1 and named:
                limits = named
        for limit in limits:
            in_cells = column_saying([_fold(limit)], at_most=_VALUES_SHOWN)
            if in_cells is not None and in_cells[0] not in said:
                in_column.setdefault(in_cells[0], set()).update(says[in_cells[0]][in_cells[1]])
        if people and not (_TOOK_PART.search(asked) and plan.limits):
            # A role the model did not name. «نظّم» and «منظم», «خطب» and «خطيب» are one
            # word in two forms: read here, for the columns that say what a person is and
            # are not limited yet. Never the value a column has most of.
            for column, index in enumerate(says):
                if sizes[column] > _VALUES_SHOWN or column == plan.column or column in in_column:
                    continue
                for value, cells in index.items():
                    if value in common or any(_fold(cell) in common for cell in cells):
                        continue
                    if any(_same_word(word, value) for word in asked_words):
                        in_column.setdefault(column, set()).update(cells)

        groups: list[tuple[set[str], list[str]]] = []
        for _, holding, shown, either in sorted(of_documents, key=lambda limit: limit[0]):
            if either and groups:
                groups[-1][0].update(holding)
                groups[-1][1].append(shown)
            else:
                groups.append((set(holding), [shown]))
        everything = rows

        def held(skipped: int | None = None) -> list[RecordRow]:
            kept = everything
            for n, (holding, _) in enumerate(groups):
                if n != skipped:
                    kept = [row for row in kept if row.document_id in holding]
            for column, cells in in_column.items():
                # Several limits on one column are any of them: «منظم أو خطيب».
                kept = [row for row in kept if row.cells[column] in cells]
            return kept

        rows = held()
        for _, shown_names in groups:
            conditions.append(words["in_document"].format(word=" / ".join(shown_names)))
        for column, cells in in_column.items():
            conditions.append(
                words["equals"].format(
                    column=kind.header[column], value=" / ".join(sorted(cells, key=len)[:3])
                )
            )
        if not rows and groups:
            # Nothing has all of it: «اعتصام سائقي النقل العام في طرابلس سنة 2011», when
            # what they held that year is written a «وقفة احتجاجية». The answer is still
            # none -- and which condition it was for is said, with what there is without.
            for n, (_, shown_names) in enumerate(groups):
                without = len(held(n))
                if without:
                    notes.append(words["without"].format(word=" / ".join(shown_names), n=without))
        # What the question says that limited nothing: «إطلاق نار» of «هل حصل إطلاق نار في
        # تحركات طرابلس؟», where «طرابلس» did.
        unsaid = [
            raw
            for n, (raw, word) in enumerate(written)
            if len(word) >= 3
            and not dates[n]
            and not _of_a_date(word)
            and word not in _JOINING
            and word not in _ASKING
            and word not in _HAPPENING
            and not any(n in t for t in taken)
        ]
        return rows, conditions, notes, unsaid

    def _rows_answer(
        self,
        plan: _Plan,
        period: Period,
        language: str,
        question: str,
        trace: ChatTrace | None = None,
        kinds: Sequence[_Kind] = (),
    ) -> ChatAnswer | None:
        words = _WORDS[language]
        kind = plan.kind
        assert kind is not None
        rows, conditions, notes, unsaid = self._limited(plan, question, language)
        if plan.guessed and not rows:
            return None
        read = plan.column is not None and kind.text(plan.column)
        whether = _asks_whether(_fold(question))
        if (
            whether
            and plan.column is not None
            and not read
            and not _names(kind.header[plan.column])
        ):
            # Nor do the different values of a column: asked «هل سُجّل سقوط جرحى؟» the
            # model chose the events' column of kinds, and three of its four values.
            return None
        if whether and not read and (not conditions or unsaid):
            # Whether something happened, and nothing in the question limits the rows
            # -- or what it asks about is a word that limited nothing: «هل حصل إطلاق نار
            # في تحركات طرابلس؟» is not answered by the 123 events of Tripoli. Every row
            # there is answers no such question. («هل حصل اطلاق نار في الاحداث»
            # was answered with the 1,179 reports, on a plan that named the people's
            # column of roles and a role «طلق نار».) What the reports record was asked
            # of them before this (_from_reports); what is left is the search's.
            return None
        when = _period(period, language)
        if rows and plan.column is not None and kind.text(plan.column):
            ordered = _by_text(rows, plan.column)
            judged = self._selected(
                [group[0].cells[plan.column].strip() for group in ordered],
                kind.header[plan.column],
                question,
                trace,
            )
            if judged is None:
                return None
            return self._texts_answer(
                kind, plan.column, rows, ordered, judged, conditions, notes, when, language
            )
        lines: list[str] = []
        if not rows:
            lines.append(words["none"].format(period=when))
        elif plan.column is None:
            lines += self._whole_rows(rows, when, language)
        else:
            lines += self._values(rows, kind, plan.column, when, language)
        said = (
            [words["conditions"].format(list=words["list_and"].join(conditions))]
            if conditions
            else []
        )
        lines[1:1] = said + notes
        cited, sources = self._sources(rows, language)
        if sources:
            lines += ["", sources]
        table: AnswerTable | None = None
        if rows:
            table = (
                self._rows_table(rows, when, language)
                if plan.column is None
                else self._values_table(rows, kind, plan.column, when, language)
            )
            table = table.model_copy(
                update={
                    "conditions": conditions,
                    "notes": [note.replace("*", "") for note in notes],
                }
            )
        return ChatAnswer(text="\n".join(lines), citations=cited, table=table)

    def _texts_answer(
        self,
        kind: _Kind,
        column: int,
        rows: Sequence[RecordRow],
        ordered: Sequence[list[RecordRow]],
        chosen: set[int],
        conditions: list[str],
        notes: list[str],
        when: str,
        language: str,
    ) -> ChatAnswer:
        """The documents that report what a question asks about under one of their
        headings: «هل حصل إشكالات في تحركات سنة 2015؟» from what «الحوادث» says in each
        of the year's reports. The model says which of the different texts report it;
        which documents say them, and how many, is counted here. When none does, the
        answer is that -- with what they do say, so that it can be checked."""
        words = _WORDS[language]
        field = kind.header[column]
        texts = [group[0].cells[column].strip() for group in ordered]
        matching = sorted(
            (row for n, group in enumerate(ordered) if n in chosen for row in group),
            key=lambda row: (row.day or date.min, row.document_id),
        )
        said = (
            [words["conditions"].format(list=words["list_and"].join(conditions))]
            if conditions
            else []
        )
        plain = [note.replace("*", "") for note in notes]
        titles: dict[str, str] = {}

        def title(row: RecordRow) -> str:
            if row.document_id not in titles:
                document = self._documents.get(row.document_id)
                titles[row.document_id] = (document.title or document.path.name) if document else ""
            return titles[row.document_id]

        if matching:
            counted = words["counted_as"].format(
                list=words["list_and"].join(
                    words["quoted"].format(text=texts[n], n=len(ordered[n])) for n in sorted(chosen)
                )
            )
            lines = [
                words["texts"].format(n=len(matching), of=len(rows), field=field, period=when),
                *said,
                *notes,
                counted,
                "",
            ]
            listed: list[list[str]] = []
            for row in matching[:LISTED_ROWS]:
                text = row.cells[column].strip()
                day = _day(row.day, language) if row.day is not None else ""
                lines.append("- " + " — ".join(part for part in (day, text, title(row)) if part))
                listed.append([row.day.isoformat() if row.day else "", text, title(row)])
            if len(matching) > LISTED_ROWS:
                lines += ["", words["more_rows"].format(n=len(matching) - LISTED_ROWS)]
            table = AnswerTable(
                count=len(matching),
                caption=words["texts_caption"].format(of=len(rows), field=field, period=when),
                conditions=conditions,
                notes=[*plain, counted],
                columns=[words["col_day"], field, words["col_document"]],
                rows=listed,
            )
        else:
            lines = [
                words["no_texts"].format(of=len(rows), field=field, period=when),
                *said,
                *notes,
                "",
                words["said_there"].format(field=field),
            ]
            lines += [
                f"- {text} ({len(group)})" for text, group in zip(texts, ordered, strict=True)
            ]
            table = AnswerTable(
                count=0,
                caption=words["no_texts_caption"].format(of=len(rows), field=field, period=when),
                conditions=conditions,
                notes=[*plain, words["said_instead"].format(field=field)],
                columns=[field, words["col_documents"]],
                rows=[[text, str(len(group))] for text, group in zip(texts, ordered, strict=True)],
                numeric=[1],
            )
        cited, sources = self._sources(matching or rows, language)
        if sources:
            lines += ["", sources]
        return ChatAnswer(text="\n".join(lines), citations=cited, table=table)

    def _selected(
        self, texts: Sequence[str], field: str, question: str, trace: ChatTrace | None
    ) -> set[int] | None:
        """Which of the different `texts` under a heading report what the question asks
        about, by their place in the list. None when there are more of them than are put
        before the model, or it returned nothing usable: the search answers then."""
        if len(texts) > _SELECT_BATCH * _SELECT_CALLS:
            logger.info(
                "Records: %d different texts under %r; left to the search", len(texts), field
            )
            return None
        chosen: set[int] = set()
        for at in range(0, len(texts), _SELECT_BATCH):
            batch = texts[at : at + _SELECT_BATCH]
            prompt = render(
                "chat_records_select",
                field=field,
                question=question,
                texts="\n".join(f"{n}. {text}" for n, text in enumerate(batch, 1)),
            )
            if trace is not None:
                trace.prompts["chat_records_select"] = digest("chat_records_select")
            room = _SELECT_TOKENS[0] + _SELECT_TOKENS[1] * len(batch)
            with record(
                trace,
                "records",
                model=self._model.name,
                prompt_chars=len(prompt),
                max_tokens=room,
                temperature=0.0,
            ):
                reply = self._model.complete(
                    prompt, max_tokens=room, temperature=0.0, json_schema=_SELECT_SCHEMA
                )
            try:
                judged = [
                    (int(text["n"]), str(text["happened"]), bool(text["asked"]))
                    for text in json.loads(reply)["texts"]
                ]
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                logger.info("Records choice unreadable (%r); left to the search", reply[:200])
                return None
            chosen.update(
                at + n - 1
                for n, happened, asked in judged
                if asked and 1 <= n <= len(batch) and _fold(happened) not in _NOTHING
            )
        logger.info(
            "Records: %d of %d different texts under %r report %r",
            len(chosen),
            len(texts),
            field,
            question,
        )
        return chosen

    def _values_table(
        self, rows: Sequence[RecordRow], kind: _Kind, column: int, when: str, language: str
    ) -> AnswerTable:
        """The values of a column as rows: each, how many rows it is in, and the first
        and last day it was found on."""
        words = _WORDS[language]
        groups: dict[str, list[RecordRow]] = {}
        for row in rows:
            cell = row.cells[column].strip()
            if cell:
                groups.setdefault(_fold(cell), []).append(row)
        ordered = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
        listed: list[list[str]] = []
        for _, group in ordered:
            days = sorted(row.day for row in group if row.day is not None)
            listed.append(
                [
                    group[0].cells[column].strip(),
                    str(len(group)),
                    days[0].isoformat() if days else "",
                    days[-1].isoformat() if days else "",
                ]
            )
        return AnswerTable(
            count=len(ordered),
            caption=words["values_caption"].format(
                column=kind.header[column],
                rows=len(rows),
                documents=len({row.document_id for row in rows}),
                period=when,
            ),
            columns=[
                kind.header[column],
                words["col_times"],
                words["col_first"],
                words["col_last"],
            ],
            rows=listed,
            numeric=[1],
        )

    def _rows_table(self, rows: Sequence[RecordRow], when: str, language: str) -> AnswerTable:
        """Whole rows as rows: their day, their cells, the document they are in."""
        words = _WORDS[language]
        titles: dict[str, str] = {}
        listed: list[list[str]] = []
        for row in rows[:LISTED_ROWS]:
            if row.document_id not in titles:
                document = self._documents.get(row.document_id)
                titles[row.document_id] = (document.title or document.path.name) if document else ""
            listed.append(
                [row.day.isoformat() if row.day else "", *row.cells, titles[row.document_id]]
            )
        return AnswerTable(
            count=len(rows),
            caption=words["rows_caption"].format(
                tables=len({row.table_id for row in rows}),
                documents=len({row.document_id for row in rows}),
                period=when,
            ),
            columns=[words["col_day"], *rows[0].header, words["col_document"]],
            rows=listed,
            numeric=[
                n
                for n, _ in enumerate(rows[0].header, 1)
                if all(row.cells[n - 1].strip().isdigit() for row in rows[:20])
            ],
        )

    def _values(
        self, rows: Sequence[RecordRow], kind: _Kind, column: int, when: str, language: str
    ) -> list[str]:
        words = _WORDS[language]
        groups: dict[str, list[RecordRow]] = {}
        for row in rows:
            cell = row.cells[column].strip()
            if cell:
                groups.setdefault(_fold(cell), []).append(row)
        ordered = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
        lines = [
            words["values"].format(
                n=len(ordered),
                column=kind.header[column],
                rows=len(rows),
                tables=len({row.table_id for row in rows}),
                documents=len({row.document_id for row in rows}),
                period=when,
            ),
            self._table_line(kind, language),
            words["counted"],
            "",
        ]
        detailed = len(ordered) <= _DETAILED
        for n, (_, group) in enumerate(ordered[:LISTED_VALUES], 1):
            shown = group[0].cells[column].strip()
            if detailed:
                days = sorted({row.day for row in group if row.day is not None})
                said = words["list_and"].join(_day(day, language) for day in days[:_DAYS_SHOWN])
                more = " …" if len(days) > _DAYS_SHOWN else ""
                lines.append(
                    f"{n}. {shown} ({len(group)}): {said}{more}"
                    if said
                    else f"{n}. {shown} ({len(group)})"
                )
            else:
                lines.append(f"{n}. {shown} ({len(group)})")
        if len(ordered) > LISTED_VALUES:
            lines += ["", words["more_values"].format(n=len(ordered) - LISTED_VALUES)]
        return lines

    def _whole_rows(self, rows: Sequence[RecordRow], when: str, language: str) -> list[str]:
        words = _WORDS[language]
        documents = {row.document_id for row in rows}
        kind_header = rows[0].header
        lines = [
            words["rows"].format(
                rows=len(rows),
                tables=len({row.table_id for row in rows}),
                documents=len(documents),
                period=when,
            ),
            " | ".join(kind_header),
            "",
        ]
        # One row a document: the document is what the row is about, so it is named.
        titled = 2 * len(documents) > len(rows)
        titles: dict[str, str] = {}
        for row in rows[:LISTED_ROWS]:
            # The day first, unless a cell of the row is that day already.
            dated = row.day is not None and not any(is_day(cell) == row.day for cell in row.cells)
            parts = [_day(row.day, language)] if dated and row.day is not None else []
            parts.append(" | ".join(row.cells))
            if titled:
                if row.document_id not in titles:
                    document = self._documents.get(row.document_id)
                    titles[row.document_id] = (
                        (document.title or document.path.name) if document else ""
                    )
                parts.append(titles[row.document_id])
            lines.append("- " + " — ".join(part for part in parts if part))
        if len(rows) > LISTED_ROWS:
            lines += ["", words["more_rows"].format(n=len(rows) - LISTED_ROWS)]
        return lines

    def _table_line(self, kind: _Kind, language: str) -> str:
        document = self._documents.get(kind.rows[0].document_id)
        title = (document.title or document.path.name) if document else ""
        return _WORDS[language]["table"].format(columns=" | ".join(kind.header), title=title)

    def _documents_answer(
        self, dated: Sequence[tuple[str, date]], period: Period, language: str
    ) -> ChatAnswer:
        words = _WORDS[language]
        lines = [words["documents"].format(n=len(dated), period=_period(period, language)), ""]
        cited: list[ContextChunk] = []
        for document_id, day in dated[:LISTED_DOCUMENTS]:
            document = self._documents.get(document_id)
            if document is None:
                continue
            title = document.title or document.path.name
            mark = ""
            if len(cited) < _SOURCES:
                chunk = self._cite(document_id, len(cited) + 1)
                if chunk is not None:
                    cited.append(chunk)
                    mark = f" [{chunk.n}]"
            lines.append(f"- {_day(day, language)} — {title}{mark}")
        if len(dated) > LISTED_DOCUMENTS:
            lines += ["", words["more_documents"].format(n=len(dated) - LISTED_DOCUMENTS)]
        listed: list[list[str]] = []
        for document_id, day in dated[:LISTED_DOCUMENTS]:
            document = self._documents.get(document_id)
            if document is not None:
                listed.append([day.isoformat(), document.title or document.path.name])
        table = AnswerTable(
            count=len(dated),
            caption=words["documents_caption"].format(period=_period(period, language)),
            columns=[words["col_day"], words["col_document"]],
            rows=listed,
        )
        return ChatAnswer(text="\n".join(lines), citations=cited, table=table)

    def _where(self, name: str, language: str, scope: frozenset[str] | None) -> ChatAnswer:
        """Every row that holds `name`, and the documents that write it outside a table."""
        words = _WORDS[language]
        rows = [row for row in self._store.rows_holding(name) if _within(row, scope)]
        when = words["always"]
        shown = next((cell for row in rows for cell in row.cells if _fold(cell) == name), name)
        documents = {row.document_id for row in rows}
        lines = [
            words["where"].format(name=shown, rows=len(rows), documents=len(documents), period=when)
            if rows
            else words["where_none"].format(name=shown, period=when),
            "",
        ]
        titles: dict[str, str] = {}
        listed: list[list[str]] = []
        for row in rows[:LISTED_ROWS]:
            if row.document_id not in titles:
                document = self._documents.get(row.document_id)
                titles[row.document_id] = (document.title or document.path.name) if document else ""
            others = [
                f"{header}: {cell}"
                for header, cell in zip(row.header, row.cells, strict=False)
                if cell and not cell.isdigit() and _fold(cell) != name
            ]
            parts = [_day(row.day, language)] if row.day is not None else []
            parts += [titles[row.document_id], words["list_and"].join(others)]
            lines.append("- " + " — ".join(part for part in parts if part))
            listed.append(
                [
                    row.day.isoformat() if row.day else "",
                    titles[row.document_id],
                    words["list_and"].join(others),
                ]
            )
        if len(rows) > LISTED_ROWS:
            lines += ["", words["more_rows"].format(n=len(rows) - LISTED_ROWS)]
        written: list[str] = []
        if self._mentions is not None:
            written = [
                document_id
                for document_id in self._mentions(shown)
                if document_id not in documents and (scope is None or document_id in scope)
            ]
            if written:
                # The documents that name them in their text -- a speaker in a report, one
                # of those present in the minutes -- are rows of the table too, with the
                # sentence: under the list they were not seen once the table stood for
                # the text (Ali's test of the archive, 2026-11-11: 55 of 58 documents).
                days = self._store.days(written)
                lines += ["", words["also"].format(n=len(written))]
                for document_id in written[:LISTED_DOCUMENTS]:
                    document = self._documents.get(document_id)
                    if document is None:
                        continue
                    title = document.title or document.path.name
                    sentence = self._sentence(document_id, name)
                    lines.append(f"- {title}" + (f" — {sentence}" if sentence else ""))
                    day = days.get(document_id)
                    listed.append(
                        [
                            day.isoformat() if day else "",
                            title,
                            words["in_text"].format(sentence=sentence) if sentence else "",
                        ]
                    )
                if len(written) > LISTED_DOCUMENTS:
                    lines.append(words["more_documents"].format(n=len(written) - LISTED_DOCUMENTS))
        cited, sources = self._sources(rows, language)
        if sources:
            lines += ["", sources]
        table = (
            AnswerTable(
                count=len(listed),
                caption=words["where_caption"].format(
                    name=shown, documents=len(documents | set(written)), period=when
                ),
                columns=[words["col_day"], words["col_document"], words["col_details"]],
                rows=sorted(listed, key=lambda row: row[0] or "9999"),
            )
            if listed
            else None
        )
        return ChatAnswer(text="\n".join(lines), citations=cited, table=table)

    def _sentence(self, document_id: str, name: str) -> str:
        """The sentence of a document that writes `name` (folded), to show where."""
        for page in self._documents.get_pages(document_id):
            for line in page.text.splitlines():
                if "|" in line or name not in _fold(line):
                    continue
                for sentence in re.split(r"(?<=[.؟?!])\s+", line.strip()):
                    if name in _fold(sentence):
                        return _clipped(sentence, _SENTENCE_SHOWN)
        return ""

    def _sources(self, rows: Sequence[RecordRow], language: str) -> tuple[list[ContextChunk], str]:
        """The documents the most rows came from, to open, and the line that cites them."""
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.document_id] = counts.get(row.document_id, 0) + 1
        cited: list[ContextChunk] = []
        for document_id in sorted(counts, key=lambda doc: -counts[doc])[:_SOURCES]:
            chunk = self._cite(document_id, len(cited) + 1)
            if chunk is not None:
                cited.append(chunk)
        if not cited:
            return [], ""
        words = _WORDS[language]
        line = words["sources"].format(marks=" ".join(f"[{chunk.n}]" for chunk in cited))
        if len(counts) > len(cited):
            line += words["other_sources"].format(n=len(counts) - len(cited))
        return cited, line

    def _cite(self, document_id: str, n: int) -> ContextChunk | None:
        document = self._documents.get(document_id)
        chunks = self._documents.get_chunks(document_id) if document is not None else []
        if document is None or not chunks:
            return None
        chunk = chunks[0]
        return ContextChunk(
            n=n,
            chunk_id=chunk.id,
            document_id=document.id,
            title=document.title or document.path.name,
            category=document.category,
            language=document.language,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            text=chunk.text,
            tokens=0,
        )


def _names(header: str) -> bool:
    """Whether a column is one of names, by what it is called."""
    folded = _fold(header)
    return any(word in folded for word in _NAME_COLUMNS)


def _asks_who(folded: str) -> bool:
    opening = _WHO.match(folded)
    if opening is not None and not _of_a_date(opening.group("next")):
        return True
    if _ALSO_WHO.search(folded) is not None or _NAMES_OF.search(folded) is not None:
        return True
    return _HOW_MANY_PEOPLE.search(folded) is not None


def _asks_whether(folded: str) -> bool:
    """«هل ...؟», and «بين 2006 و2007، هل وقعت ...؟»: asked first or after a clause."""
    return _WHETHER.match(folded) is not None or _LATER_WHETHER.search(folded) is not None


def _asks_of_all(folded: str) -> bool:
    """Whether a question that names no period asks of every record there is."""
    return (
        _asks_who(folded)
        or _EVERY.search(folded) is not None
        or _asks_whether(folded)
        or _HOW_MANY.search(folded) is not None
    )


def _by_text(rows: Sequence[RecordRow], column: int) -> list[list[RecordRow]]:
    """The rows by what they say in a column, the text most of them say first."""
    groups: dict[str, list[RecordRow]] = {}
    for row in rows:
        cell = row.cells[column].strip()
        if cell:
            groups.setdefault(_fold(cell), []).append(row)
    return sorted(groups.values(), key=lambda group: (-len(group), group[0].cells[column]))


def _clipped(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most].rstrip() + "…"


def _dated(kind: _Kind) -> bool:
    """Whether the rows of a kind carry their own dates: a table of events."""
    return any(any(c.isdigit() for c in cell) and is_day(cell) for cell in kind.rows[0].cells)


def _checked(
    plan: _Plan, folded: str, name: str | None, kinds: Sequence[_Kind] = ()
) -> _Plan | None:
    """The model's plan held to what the question is, or None to leave it to the search.

    A question that names someone the tables hold is about that person's rows: whole
    rows, limited to the name -- asked «وين وإيمتى انشاف ندى فياض؟» the model listed the
    column of where she lives. A question that asks who is answered by a column of
    names: its table's, or the largest table of people when its table has none."""
    kind = plan.kind
    assert kind is not None
    if name is not None:
        return _Plan(kind, None, plan.limits, plan.names)
    if _HOW_MANY.search(folded) and not _asks_who(folded) and not kind.form:
        # «كم مسيرة نُظّمت في حلبا؟»: how many of them there are -- their rows, counted.
        # The model listed the three places they were held at (the fifth set).
        return _Plan(kind, None, plan.limits, plan.names)
    if kind.form and plan.column is not None and not _asks_who(folded):
        # What the reports say under a heading: «ما هي الإشكالات التي حصلت» is not the
        # list of every event because it says «حصلت».
        return plan
    if not _asks_who(folded):
        if _WHAT_HAPPENED.search(folded) and (kind.form or not _dated(kind)):
            # A table of events, not the reports: each of those has a date written on it
            # too, and is one document, not one event of a list.
            events = next((k for k in kinds if not k.form and _dated(k)), None)
            if events is not None:
                return _Plan(events, None, plan.limits, plan.names)
        return plan
    if plan.column is not None and _names(kind.header[plan.column]):
        return plan
    column = next((n for n, header in enumerate(kind.header) if _names(header)), None)
    if column is not None:
        return _Plan(kind, column, plan.limits, plan.names)
    # No names in the table the model chose -- «من نظّم ...؟» answered from the events'
    # column of coordinators, one of the three organisers of each. The largest table
    # that lists people is read instead; if it holds nothing for the question (the
    # people of a meeting are in its minutes, not in a table), the search answers.
    for other in kinds:
        column = next((n for n, header in enumerate(other.header) if _names(header)), None)
        if column is not None:
            return _Plan(other, column, plan.limits, plan.names, guessed=True)
    return None


def _within(row: RecordRow, scope: frozenset[str] | None) -> bool:
    return scope is None or row.document_id in scope


def _names_hint(name: str | None, kinds: Iterable[_Kind]) -> str:
    """Where the name a question gives sits in the tables, said to the model."""
    if name is None:
        return ""
    lines: list[str] = []
    for kind in kinds:
        for column, header in enumerate(kind.header):
            held = [row for row in kind.rows if _fold(row.cells[column]) == name]
            if held:
                lines.append(
                    f'The question names "{held[0].cells[column]}": a value of the column '
                    f'"{header}" of {kind.label}, in {len(held)} rows.'
                )
    return "\n" + "\n".join(lines) + "\n" if lines else ""


def _same_word(word: str, value: str) -> bool:
    """Whether a word of the question and a value of a column are one word in two forms:
    the letters of the shorter are in the longer, in order, and the longer has at most
    two more («نظم» in «منظم», «خطب» in «خطيب», «منظم» in «منظمو»)."""
    short, long = sorted((word, value), key=len)
    if len(short) < 3 or len(long) - len(short) > 2 or " " in long:
        return False
    letters = iter(long)
    return all(letter in letters for letter in short)


def _of_a_date(word: str) -> bool:
    """Whether a word of the question is part of its dates: a month, with or without
    the one-letter word written on to it («لأيلول», «وآب»)."""
    return (
        word in _DATE_WORDS
        or is_month(word)
        or (
            len(word) >= 3 and word[0] in "وبلف" and (is_month(word[1:]) or word[1:] in _DATE_WORDS)
        )
    )


def _dates(word: str, following: str) -> bool:
    """Whether a word of the question belongs to its dates: a month always; «عام»,
    «سنة», «شهر» when a number, a month or another such word comes after it."""
    if not _of_a_date(word):
        return False
    if word not in _DATE_WORDS and not (len(word) >= 3 and word[1:] in _DATE_WORDS):
        return True  # a month, with or without the letter written on to it
    after = _letters(following)
    return any(c.isdigit() for c in following) or (bool(after) and _of_a_date(after))


def _letters(word: str) -> str:
    """A word of the question folded, its letters only: «بـمسيرة،» is «بمسيره»."""
    return "".join(c for c in _fold(word) if c.isalpha())


def _bare(word: str) -> str:
    """`word` without the article written on to it: «للتحركات» is «تحركات»."""
    for article in _ARTICLES:
        if word.startswith(article) and len(word) - len(article) >= 3:
            return word[len(article) :]
    return word


def _stems(word: str) -> set[str]:
    """A word of a document as a question may write it: bare, and without its ending."""
    bare = _bare(word)
    return {
        word,
        bare,
        *(
            bare[: -len(end)]
            for end in _ENDINGS
            if bare.endswith(end) and len(bare) - len(end) >= 3
        ),
    }


def _run_forms(run: Sequence[str], *, stems: bool = True, attached: bool = True) -> list[str]:
    """A run of the question's words as a document may write it: as it is, without the
    article, without the one-letter word written on to it («بطرابلس»), and -- one word
    alone, when `stems` -- without its ending («اعتصامات» is «اعتصام»)."""
    rest = list(run[1:])
    firsts = [run[0], _bare(run[0])]
    if attached and run[0][0] in "وبلفك" and len(run[0]) >= 5:
        firsts += [run[0][1:], _bare(run[0][1:])]
    forms = [" ".join([first, *rest]) for first in firsts]
    if len(run) == 1 and stems:
        forms += [
            form[: -len(end)]
            for form in list(forms)
            for end in _ENDINGS
            if form.endswith(end) and len(form) - len(end) >= 3
        ]
    return list(dict.fromkeys(forms))


def _script(text: str) -> str:
    return "arabic" if any(chr(0x0600) <= c <= chr(0x06FF) for c in text) else "latin"


def _parts(folded: str) -> list[str]:
    """The things a cell of a column of few values says: «منظم وخطيب» is both."""
    return [part for part in _AND.split(folded) if part]


def _forms(word: str) -> list[str]:
    """`word` as a document may write it: without «ال», without a plural's ending."""
    folded = _fold(word)
    forms = {folded}
    for form in list(forms):
        if form.startswith("ال") and len(form) > 4:
            forms.add(form[2:])
    for form in list(forms):
        for ending in ("ات", "ين", "ون", "ه", "es", "s"):
            if form.endswith(ending) and len(form) - len(ending) >= 3:
                forms.add(form[: -len(ending)])
    return sorted(forms, key=len, reverse=True)


def _day(day: date, language: str) -> str:
    months = _MONTHS[language].split()
    return f"{day.day} {months[day.month - 1].replace('_', ' ')} {day.year}"


def _period(period: Period, language: str) -> str:
    words = _WORDS[language]
    if period == _ALL_TIME:
        return words["always"]
    if period.end == date.max:
        return words["since"].format(a=_day(period.start, language))
    if period.start == date.min:
        return words["until"].format(b=_day(period.end, language))
    if period.whole_years:
        if period.start.year == period.end.year:
            return words["year"].format(a=period.start.year)
        return words["years"].format(a=period.start.year, b=period.end.year)
    if period.start == period.end:
        return words["day"].format(a=_day(period.start, language))
    return words["days"].format(a=_day(period.start, language), b=_day(period.end, language))
