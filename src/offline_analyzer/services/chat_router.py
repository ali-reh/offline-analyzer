"""Answer library questions from the library's own records, not from chunks.

"Which documents mention UNESCO?", "How many are in Finance?" and "Summarize the
lease" are questions about the collection, and the collection already knows the
answers exactly: the entity tables, the category column, the stored summaries.
Sending them through retrieval would hand a model eight passages and ask it to count,
which is the one thing it is worst at.

A small classification step sorts each question first. Routing rather than the model's
own tool calling, because tool calling is an Ollama feature and this app also runs on
llama.cpp, where the same questions have to work the same way.

Every answer below is assembled from rows, never written by the model, so a count is a
count and a list is the whole list. When the subject names nothing the library holds,
the router steps aside and the question goes through ordinary retrieval: a wrong turn
costs a search, not an answer.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from offline_analyzer.core.models import (
    ChatAnswer,
    ChatTrace,
    Chunk,
    ContextChunk,
    Document,
    Entity,
    EntityPicture,
    SearchFilters,
)
from offline_analyzer.core.ports import DocumentRepository, EntityRepository, LanguageModel
from offline_analyzer.llm.factory import estimate_tokens
from offline_analyzer.llm.prompts.loader import digest, render
from offline_analyzer.processing.cleaning import fold_name
from offline_analyzer.processing.language import RIGHT_TO_LEFT, detect
from offline_analyzer.services.chat_trace import record

logger = logging.getLogger(__name__)

_ROUTE_TOKENS = 120
#: How many documents are listed with their summary. The summaries are what cost
#: tokens -- a title and a category are about a dozen - so the cap is on those, not
#: on the list: every document is named, however many there are.
_SUMMARY_LIMIT = 20
#: How much of the prompt the library's rows may take, when nobody says otherwise.
_FACTS_BUDGET = 2000
#: How many of a document's names are listed with it. Enough to answer "who is in my
#: contracts?"; not so many that one crowded document fills the budget.
_NAMES_PER_DOCUMENT = 6
#: Entities a question can be about at once, and what their records may cost. Taken
#: out of the passages' budget, not added to it: the prompt still fits the window.
_ENTITIES = 6
_ENTITY_BUDGET = 1500
#: What the records of who the passages mention may cost, beyond who the question
#: names. Kept back from the passages before they are retrieved (ChatService).
PASSAGE_ENTITY_BUDGET = 600
#: The kinds of entity whose records go with the passages that mention them.
_PASSAGE_RECORD_TYPES = frozenset({"PERSON", "ORGANIZATION", "ORG"})
#: Names listed in one entity_list answer; the count above them is always the whole.
_LISTED = 200
#: What entity_list's subject names, folded, as the entity types the records use.
_ENTITY_KINDS = {
    fold_name(word).casefold(): kind
    for kind, spellings in {
        # Not "employees", "staff" or "tenants": those are roles, and narrow the
        # question -- "list all employees" listed the tenants too.
        "PERSON": "people person persons individuals "
        "personnes personne gens أشخاص الأشخاص اشخاص الاشخاص شخص شخصا الناس",
        "ORGANIZATION": "organisations organizations organisation organization companies "
        "company sociétés société entreprises organismes شركات الشركات جهات الجهات مؤسسات",
        "LOCATION": "places place locations location cities lieux lieu villes أماكن الأماكن "
        "اماكن مدن المدن",
    }.items()
    for word in spellings.split()
}
#: What a question asking for everyone of a kind is made of, besides the kind: the
#: asking, the "all", the "mentioned in my documents". Folded as fold_name folds.
_EVERYONE_WORDS = frozenset(
    fold_name(word).casefold()
    for word in [
        "list",
        "all",
        "every",
        "everyone",
        "everybody",
        "anyone",
        "who",
        "whom",
        "are",
        "is",
        "were",
        "was",
        "the",
        "a",
        "an",
        "in",
        "of",
        "my",
        "our",
        "these",
        "those",
        "documents",
        "document",
        "files",
        "file",
        "library",
        "mentioned",
        "named",
        "cited",
        "appear",
        "appears",
        "appearing",
        "show",
        "give",
        "tell",
        "me",
        "which",
        "what",
        "how",
        "many",
        "there",
        "do",
        "have",
        "has",
        "name",
        "names",
        "listed",
        "referenced",
        "liste",
        "lister",
        "tous",
        "toutes",
        "tout",
        "qui",
        "quels",
        "quelles",
        "quel",
        "quelle",
        "est",
        "sont",
        "les",
        "des",
        "dans",
        "mes",
        "nos",
        "documents",
        "fichiers",
        "mentionné",
        "mentionnés",
        "mentionnée",
        "mentionnées",
        "cité",
        "cités",
        "citée",
        "citées",
        "combien",
        "apparaissent",
        "figurent",
        "noms",
        "y",
        "a",
        "il",
        "t",
        "ما",
        "هي",
        "هو",
        "هم",
        "من",
        "كم",
        "كل",
        "جميع",
        "أسماء",
        "اسماء",
        "الأسماء",
        "في",
        "المستندات",
        "الوثائق",
        "الملفات",
        "مستنداتي",
        "ملفاتي",
        "المذكورين",
        "المذكورة",
        "مذكور",
        "مذكورة",
        "الواردة",
        "ورد",
        "وردت",
        "لدي",
        "عندي",
        "اذكر",
        "أذكر",
        "اذكرلي",
        "اعرض",
        "أعرض",
        "اعطني",
        "أعطني",
        "لي",
        "قائمة",
        "بكل",
        "بجميع",
    ]
)


def _asks_for_everyone(question: str) -> bool:
    """Whether `question` asks for every person (or organisation, or place) and
    nothing narrower: every word is the asking, the kind, or "in my documents".
    "List the software engineers" leaves "software engineers" over, and goes to
    retrieval, which can tell an engineer from an accountant."""
    words = re.findall(r"\w+", fold_name(question).casefold())
    return all(word in _EVERYONE_WORDS or word in _ENTITY_KINDS for word in words)


#: What a question asking where a name appears is made of, besides the name.
_WHERE_NAMED_WORDS = _EVERYONE_WORDS | frozenset(
    fold_name(word).casefold()
    for words in (
        "mention mentions mentioning talk talks talking about refer refers referring",
        "appear appears where find does do any word say says contain contains containing",
        "يذكر تذكر بيذكر بتذكر ذكر يرد ترد يظهر تظهر اي ايا أي أيّا وين أين اين ملف مستند",
        "وثيقة الملف المستند الوثيقة ملفات مستندات وثائق بيحكي تحكي يحكي عن اسم الاسم",
    )
    for word in words.split()
)


def asks_where_named(question: str, subject: str) -> bool:
    """`_asks_where_named`, for the answers made outside this module (records.py)."""
    return _asks_where_named(question, subject)


def _asks_where_named(question: str, subject: str) -> bool:
    """Whether `question` asks only where `subject` is named -- "which documents mention
    UNESCO?", «وين مذكور علي حداد؟» -- every word the asking or the name. "Who chaired
    GymBuddy's board meeting?" asks something about it, and goes to retrieval."""
    named = set(re.findall(r"\w+", fold_name(subject).casefold()))
    words = re.findall(r"\w+", fold_name(question).casefold())
    return all(word in _WHERE_NAMED_WORDS or word in named for word in words)


#: Lines of each kind in one record. A name in ninety documents is still one record,
#: and the passages carry the detail.
_RECORD_LINES = 12

TRANSLITERATE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "names": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"arabic": {"type": "string"}, "latin": {"type": "string"}},
                "required": ["arabic", "latin"],
            },
        }
    },
    "required": ["names"],
}

ROUTE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": [
                "document_question",
                "entity_lookup",
                "category_count",
                "summary_of",
                "library_overview",
                "entity_list",
                "conversation",
            ],
        },
        "subject": {"type": "string"},
    },
    "required": ["intent", "subject"],
}


class Intent(StrEnum):
    DOCUMENT_QUESTION = "document_question"
    ENTITY_LOOKUP = "entity_lookup"
    CATEGORY_COUNT = "category_count"
    SUMMARY_OF = "summary_of"
    LIBRARY_OVERVIEW = "library_overview"
    ENTITY_LIST = "entity_list"
    #: A greeting, thanks, small talk: answered as it is, with no search. A
    #: "hello" searched for came back with eleven passages and an answer about them.
    CONVERSATION = "conversation"


@dataclass(frozen=True, slots=True)
class Route:
    intent: Intent
    subject: str = ""
    #: The question as it was routed, for the answers that check it was theirs.
    question: str = ""


@dataclass(frozen=True, slots=True)
class EntityFacts:
    """The library's records of the entities a question names, for the answer prompt,
    and the ids retrieval reads their passages by."""

    text: str
    entity_ids: list[str]
    names: list[str]
    tokens: int
    #: Each record of `text` on its own, for adding more to it.
    records: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PassageEntities:
    """Who a question's passages are about: the records for the prompt (the question's
    own and the passages'), and the names each passage mentions, by its number."""

    facts: EntityFacts | None
    names: dict[int, list[str]]


# Labels in the three languages the app answers in, so a library answer does not
# arrive in English after an Arabic question. Only the wording differs; the rows
# between them are the same.
_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "mentioned_in": "is mentioned in",
        "documents": "documents",
        "document": "document",
        "pages": "pages",
        "page": "page",
        "mentions": "mentions",
        "mention": "mention",
        "no_mentions": "is in the library, but no document mentions it.",
        "not_in_scope": "is not mentioned in the documents this chat is scoped to.",
        "scoped": "This chat is scoped to {n} of your {total} documents.",
        "outside_scope": "{title} is not in this chat's scope. Change the scope to ask about it.",
        "total": "You have {n} documents.",
        "in_category": "{category}: {n} of your {total} documents.",
        "none_in_category": "No documents are in {category}.",
        "breakdown": "You have {n} documents:",
        "listing": "You have {n} documents in {c} categories:",
        "and_more": "... and {n} more",
        "listing_tip": "Ask for one category to see all of it, or open Documents.",
        "uncategorised": "not categorised",
        "key_points": "Key points",
        "category": "Category",
        "no_summary": "{title} has not been summarised yet.",
        "listed_PERSON": "{n} people are named in your documents:",
        "listed_ORGANIZATION": "{n} organisations are named in your documents:",
        "listed_LOCATION": "{n} places are named in your documents:",
        "listed_all": "{n} names are in your documents:",
        "none_listed": "No one of that kind is named in your documents yet.",
        "amounts": "{n} documents mention an amount of money:",
        "no_amounts": "None of your documents mentions an amount of money.",
        "also_written": "also written",
    },
    "ar": {
        "mentioned_in": "مذكور في",
        "type_PERSON": "شخص",
        "type_ORGANIZATION": "مؤسسة",
        "type_LOCATION": "مكان",
        "documents": "مستندات",
        "document": "مستند",
        "pages": "الصفحات",
        "page": "صفحة",
        "mentions": "إشارات",
        "mention": "إشارة",
        "no_mentions": "موجود في المكتبة ولكن لا يذكره أي مستند.",
        "not_in_scope": "غير مذكور في المستندات التي تقتصر عليها هذه المحادثة.",
        "scoped": "تقتصر هذه المحادثة على {n} من أصل {total} من مستنداتك.",
        "outside_scope": "{title} ليس ضمن نطاق هذه المحادثة. غيّر النطاق لتسأل عنه.",
        "total": "لديك {n} مستندًا.",
        "in_category": "{category}: {n} من {total} مستندًا لديك.",
        "none_in_category": "لا توجد مستندات ضمن {category}.",
        "breakdown": "لديك {n} مستندًا:",
        "listing": "لديك {n} مستندًا في {c} فئات:",
        "and_more": "... و{n} أخرى",
        "listing_tip": "اطلب فئة واحدة لرؤيتها كاملة، أو افتح «المستندات» للقائمة كلها.",
        "uncategorised": "بدون تصنيف",
        "key_points": "النقاط الرئيسية",
        "category": "التصنيف",
        "no_summary": "لم يتم تلخيص {title} بعد.",
        "listed_PERSON": "عدد الأشخاص المذكورين في مستنداتك: {n}",
        "listed_ORGANIZATION": "عدد الجهات المذكورة في مستنداتك: {n}",
        "listed_LOCATION": "عدد الأماكن المذكورة في مستنداتك: {n}",
        "listed_all": "عدد الأسماء في مستنداتك: {n}",
        "none_listed": "لا يوجد في مستنداتك أي اسم من هذا النوع بعد.",
        "amounts": "عدد المستندات التي تذكر مبلغًا ماليًا: {n}",
        "no_amounts": "لا يذكر أي من مستنداتك مبلغًا ماليًا.",
        "also_written": "يُكتب أيضًا",
    },
    "fr": {
        "mentioned_in": "est mentionné dans",
        "type_PERSON": "personne",
        "type_ORGANIZATION": "organisation",
        "type_LOCATION": "lieu",
        "documents": "documents",
        "document": "document",
        "pages": "pages",
        "page": "page",
        "mentions": "mentions",
        "mention": "mention",
        "no_mentions": "est dans la bibliothèque, mais aucun document ne le mentionne.",
        "not_in_scope": "n'est mentionné dans aucun des documents de cette discussion.",
        "scoped": "Cette discussion porte sur {n} de vos {total} documents.",
        "outside_scope": "{title} ne fait pas partie de cette discussion. Changez la portée "
        "pour poser la question.",
        "total": "Vous avez {n} documents.",
        "in_category": "{category} : {n} de vos {total} documents.",
        "none_in_category": "Aucun document ne se trouve dans {category}.",
        "breakdown": "Vous avez {n} documents :",
        "listing": "Vous avez {n} documents dans {c} catégories :",
        "and_more": "... et {n} autres",
        "listing_tip": "Demandez une catégorie pour la voir en entier, ou ouvrez Documents.",
        "uncategorised": "sans catégorie",
        "key_points": "Points clés",
        "category": "Catégorie",
        "no_summary": "{title} n'a pas encore été résumé.",
        "listed_PERSON": "{n} personnes sont citées dans vos documents :",
        "listed_ORGANIZATION": "{n} organisations sont citées dans vos documents :",
        "listed_LOCATION": "{n} lieux sont cités dans vos documents :",
        "listed_all": "{n} noms figurent dans vos documents :",
        "none_listed": "Aucun nom de ce type ne figure encore dans vos documents.",
        "amounts": "{n} documents mentionnent une somme d'argent :",
        "no_amounts": "Aucun de vos documents ne mentionne de somme d'argent.",
        "also_written": "aussi écrit",
    },
}


class ChatRouter:
    """Sorts a question, and answers the three kinds that are about the library."""

    def __init__(
        self,
        *,
        model: LanguageModel,
        documents: DocumentRepository,
        entities: EntityRepository,
        count_tokens: Callable[[str], int] = estimate_tokens,
        facts_budget: int = _FACTS_BUDGET,
    ) -> None:
        self._model = model
        self._documents = documents
        self._entities = entities
        self._count_tokens = count_tokens
        self._facts_budget = facts_budget

    # --- routing ------------------------------------------------------------

    def route(self, question: str, trace: ChatTrace | None = None) -> Route:
        """Which kind of question this is.

        Anything unreadable, unknown or unexpected is a document_question. The
        classifier is a shortcut, and a shortcut that fails has to leave the ordinary
        path working rather than take the answer down with it.
        """
        prompt = render("chat_route", question=question)
        if trace is not None:
            trace.prompts["chat_route"] = digest("chat_route")
        with record(
            trace,
            "route",
            model=self._model.name,
            prompt_chars=len(prompt),
            max_tokens=_ROUTE_TOKENS,
            temperature=0.0,
        ):
            reply = self._model.complete(
                prompt,
                max_tokens=_ROUTE_TOKENS,
                temperature=0.0,
                json_schema=ROUTE_SCHEMA,
            )
        try:
            data = json.loads(reply)
            intent = Intent(str(data["intent"]).strip())
            subject = str(data.get("subject", "")).strip()
        except (json.JSONDecodeError, AttributeError, KeyError, TypeError, ValueError):
            logger.info("Chat route unreadable (%r); answering as a document question", reply[:200])
            if trace is not None:
                trace.intent = Intent.DOCUMENT_QUESTION.value
            return Route(Intent.DOCUMENT_QUESTION, question=question)
        logger.info("Chat route %r -> %s %r", question, intent.value, subject)
        if trace is not None:
            trace.intent, trace.route_subject = intent.value, subject
        return Route(intent, subject, question)

    def answer(
        self, route: Route, language: str | None = None, filters: SearchFilters | None = None
    ) -> ChatAnswer | None:
        """The library's own answer, or None to let retrieval handle it.

        None is the important half. A question routed to `entity_lookup` for a name
        the library has never heard of is better served by a search than by a refusal,
        so every answer below returns None rather than guessing.

        `filters` is the chat's scope. Every answer keeps to it, and one that counts
        or lists says it is the scope it counted: "list all documents" in a chat
        about two of them got the whole library.
        """
        words = _WORDS.get(language or "", _WORDS["en"])
        latin = language in LATIN_ANSWERS
        scope = self._scope(filters)
        answer: ChatAnswer | None = None
        if route.intent is Intent.ENTITY_LOOKUP:
            # Only a question that asks where the name is: "who chaired GymBuddy's board
            # meeting?" was routed here with subject GymBuddy, and answered with the
            # documents GymBuddy is in (the analysis benchmark, 2026-11-10: 16 of 380).
            if route.question and not _asks_where_named(route.question, route.subject):
                logger.info("Entity lookup declined: %r asks more", route.question)
                return None
            answer = self._entity_lookup(route.subject, words, latin=latin, scope=scope)
        elif route.intent is Intent.CATEGORY_COUNT:
            answer = self._category_count(route.subject, words, route.question, scope=scope)
        elif route.intent is Intent.SUMMARY_OF:
            return self._summary_of(route.subject, words, scope=scope)
        elif route.intent is Intent.ENTITY_LIST:
            # Only a question that asks for all of them: "who are the accountants?"
            # was routed here too, with subject "people", and the whole list is not
            # its answer. Anything that narrows the question goes to retrieval.
            if route.question and not _asks_for_everyone(route.question):
                logger.info("Entity list declined: %r narrows who it asks for", route.question)
                return None
            answer = self._entity_list(route.subject, words, latin=latin, scope=scope)
        elif route.intent is Intent.LIBRARY_OVERVIEW:
            # It has no one answer, so library_facts hands the rows to the model --
            # except a large library asked to be shown, which is listed from the rows.
            answer = self._listing(route.question, words, scope=scope)
        if answer is not None and scope is not None:
            total = len(self._documents.list_all())
            note = words["scoped"].format(n=len(scope), total=total)
            answer = answer.model_copy(update={"text": f"{note}\n\n{answer.text}"})
        return answer

    def _listing(
        self, question: str, words: dict[str, str], *, scope: frozenset[str] | None
    ) -> ChatAnswer | None:
        """A large library's documents by category, from the rows, when `question` asks
        to see them and nothing narrower.

        Handed to the model, 158 names took over a minute to write out with reasoning
        on, and came back empty (Ali's hand test, 2026-11-11). A small library still
        goes to the model, which words the answer to the question; so does a question
        that asks how many, which categories, or which names.
        """
        if _NARROWS_THE_LISTING.search(fold_name(question)):
            return None
        documents = [d for d in self._documents.list_all() if scope is None or d.id in scope]
        if len(documents) <= LISTED_BY_THE_MODEL:
            return None
        groups: dict[str, list[str]] = {}
        newest = sorted(documents, key=lambda d: (d.modified_at, d.title or ""), reverse=True)
        for document in newest:
            category = document.category or words["uncategorised"]
            groups.setdefault(category, []).append(document.title or document.path.name)
        lines = [words["listing"].format(n=len(documents), c=len(groups))]
        for category, names in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            lines.append(f"\n**{category}** ({len(names)})")
            lines += [f"- {name}" for name in names[:LISTED_PER_CATEGORY]]
            if len(names) > LISTED_PER_CATEGORY:
                lines.append(f"- {words['and_more'].format(n=len(names) - LISTED_PER_CATEGORY)}")
        lines.append("\n" + words["listing_tip"])
        return ChatAnswer(text="\n".join(lines))

    def scope(self, filters: SearchFilters | None) -> frozenset[str] | None:
        """The documents a chat's scope takes in, for the answers made outside this
        class (services/records.py)."""
        return self._scope(filters)

    def _scope(self, filters: SearchFilters | None) -> frozenset[str] | None:
        """The ids of the documents a chat's scope takes in, or None for no scope --
        the whole library."""
        if filters is None or filters.is_empty:
            return None
        named: set[str] | None = None
        if filters.entity_id:
            picture = self._entities.entity_picture(filters.entity_id)
            named = {d.document_id for d in picture.documents} if picture else set()
        return frozenset(
            document.id
            for document in self._documents.list_all()
            if _in_scope(document, filters) and (named is None or document.id in named)
        )

    def _picture(self, entity_id: str, scope: frozenset[str] | None) -> EntityPicture | None:
        """An entity's record, kept to the scope: the documents in it, and what changed
        according to them. A person in ten documents, asked about in a chat about one,
        is the person that one document knows."""
        picture = self._entities.entity_picture(entity_id)
        if picture is None or scope is None:
            return picture
        return picture.model_copy(
            update={
                "documents": [d for d in picture.documents if d.document_id in scope],
                "timeline": [e for e in picture.timeline if e.state.source_document_id in scope],
            }
        )

    # --- the library answers --------------------------------------------------

    def _entity_lookup(
        self,
        subject: str,
        words: dict[str, str],
        *,
        latin: bool = False,
        scope: frozenset[str] | None = None,
    ) -> ChatAnswer | None:
        """Which documents mention a name, with the pages and how often.

        Read from the mentions table, so this is every document that mentions it and
        nothing else -- not the eight passages a search would have ranked highest.

        Every record the name matches, one after another: "Ali" is both "Ali" and
        "Ali Haddad" until a person merges them, and answering for the first alone
        would leave the other out without saying so.
        """
        if not subject:
            return None
        found = self._entities.find_entities(subject)
        if not found:
            return None
        found = found[:_ENTITIES]
        spelled = self.latin_names(found) if latin else {}
        return ChatAnswer(
            text="\n\n".join(
                self._mentioned_in(entity, words, spelled.get(entity.id), scope) for entity in found
            )
        )

    def _mentioned_in(
        self,
        entity: Entity,
        words: dict[str, str],
        latin: str | None = None,
        scope: frozenset[str] | None = None,
    ) -> str:
        """One record's documents, pages and mention counts, as the lookup says them."""
        picture = self._picture(entity.id, scope)
        # The kind of record in the answer's language: "(PERSON)" stood in an Arabic line.
        kind = words.get(f"type_{entity.entity_type}", entity.entity_type)
        name = f"{_shown(entity, latin)} ({kind})"
        if picture is None or not picture.documents:
            return f"{name} {words['no_mentions' if scope is None else 'not_in_scope']}"

        documents = sorted(picture.documents, key=lambda d: (-d.mentions, d.title or ""))
        plural = words["documents"] if len(documents) != 1 else words["document"]
        header = f"{name} {words['mentioned_in']} {len(documents)} {plural}:"
        lines = [
            f"- {document.title or document.document_id}"
            f"{_pages(document.pages, words)}"
            f" — {document.mentions} "
            f"{words['mentions'] if document.mentions != 1 else words['mention']}"
            for document in documents
        ]
        return "\n".join([header, *lines])

    def _entity_list(
        self,
        subject: str,
        words: dict[str, str],
        *,
        latin: bool = False,
        scope: frozenset[str] | None = None,
    ) -> ChatAnswer:
        """Everyone (or every organisation, or place) the library has a record of, with
        the other ways each is written and the documents that mention them.

        From the records, not from passages. "List all the people in the documents"
        through retrieval got the 8 best passages for a question with no subject --
        the staff list, the invoices, the handbook -- and named 7 of the 9: Sara
        Khalil's lease was not among the 8, and Omar Nassar's was the last of them.
        The records hold every one, once each, merges and all.
        """
        kind = _ENTITY_KINDS.get(fold_name(subject).casefold().strip())
        pictures = {e.id: self._picture(e.id, scope) for e in self._entities.list_entities(kind)}
        entities = [
            picture.entity
            for picture in pictures.values()
            if picture is not None and (scope is None or picture.documents)
        ]
        if not entities:
            return ChatAnswer(text=words["none_listed"])
        listed = entities[:_LISTED]
        spelled = self.latin_names(listed) if latin else {}
        lines = []
        for entity in listed:
            picture = pictures[entity.id]
            titles = sorted(d.title or d.document_id for d in picture.documents) if picture else []
            also = (
                f" ({words['also_written']} {', '.join(entity.aliases)})" if entity.aliases else ""
            )
            where = f" — {', '.join(titles)}" if titles else ""
            lines.append(f"- {_shown(entity, spelled.get(entity.id))}{also}{where}")
        if len(entities) > _LISTED:
            lines.append(f"- … +{len(entities) - _LISTED}")
        header = words[f"listed_{kind}" if kind else "listed_all"].format(n=len(entities))
        return ChatAnswer(text="\n".join([header, *lines]))

    def spell_names(self, text: str) -> str:
        """`text`, an answer in English or French, with each name the library holds in
        Arabic script written "Sara Khalil (سارة خليل)". A name already written that
        way, or one with no spelling to give it, is left as it is."""
        if not _right_to_left_in(text):
            return text
        named = [
            e
            for e in self._entities.entities_named_in(text, limit=_LISTED)
            if _right_to_left(e.canonical_name) and e.canonical_name in text
        ]
        spelled = self.latin_names(named)
        # Longest first: "شركة أكمي القابضة" before a shorter name inside it.
        for entity in sorted(named, key=lambda e: -len(e.canonical_name)):
            latin = spelled.get(entity.id)
            if latin:
                name = re.escape(entity.canonical_name)
                text = re.sub(
                    rf"(?<!\()(?<!\w){name}(?!\w)", f"{latin} ({entity.canonical_name})", text
                )
        return text

    def amounts(
        self,
        question: str,
        language: str | None,
        filters: SearchFilters | None = None,
        *,
        asked: str = "",
    ) -> ChatAnswer | None:
        """Every document with an amount of money in it, and the lines that say it,
        read from all of their text -- or None when the question is not that.

        Asked "list the line of every document that includes money", retrieval sent
        the model 11 passages and it named 6: it passed over the handbook's "above 25
        USD", the minutes' budget and the Arabic lease's "3200 دولار". The other way
        round, "the names of the documents that have money inside" named every
        passage it was given, the staff list too, and missed the copy of the lease
        that was never sent. Which documents hold an amount is a fact about the text,
        and the text answers it exactly.

        Names only, when `question` -- or `asked`, the follow-up as the user wrote
        it -- asks for names: "names only" after the list got the list again.
        """
        folded = fold_name(question)
        if not (_ASKS_FOR_MONEY.search(folded) and _ASKS_WHICH_DOCUMENTS.search(folded)):
            return None
        if _NARROWS_AMOUNTS.search(folded) or re.search(r"\d", folded):
            return None  # "over 500", "unpaid", "the total": the model's to work out
        scope = self._scope(filters)
        words = _WORDS.get(language or "", _WORDS["en"])
        names_only = any(_NAMES_ONLY.search(fold_name(text)) for text in (question, asked))
        lines: list[str] = []
        cited: list[ContextChunk] = []
        for document in self._documents.list_all():
            if scope is not None and document.id not in scope:
                continue
            title = document.title or document.path.name
            said: list[str] = []
            first: Chunk | None = None
            for chunk in self._documents.get_chunks(document.id):
                for sentence in _SENTENCE_END.split(chunk.text):
                    sentence = " ".join(sentence.split())
                    if _AMOUNT.search(sentence) and sentence not in said:
                        said.append(sentence)
                        first = first or chunk
            if not said or first is None:
                continue
            n = len(cited) + 1
            cited.append(_cited(n, first, document, title))
            if names_only:
                lines.append(f"- {title} [{n}]")
                continue
            # A line in the other script as a unit of its own: "الأجرة 3200 دولار." in
            # an English line showed its full stop and quote on the wrong side.
            rtl = language in RIGHT_TO_LEFT
            quoted = "; ".join(
                f'"{_isolated(s) if _right_to_left_in(s) != rtl else s}"'
                for s in said[:_AMOUNT_LINES]
            )
            more = f" (+{len(said) - _AMOUNT_LINES})" if len(said) > _AMOUNT_LINES else ""
            lines.append(f"- {title} [{n}]: {quoted}{more}")
        if not lines:
            return ChatAnswer(text=words["no_amounts"])
        header = words["amounts"].format(n=len(lines))
        return ChatAnswer(text="\n".join([header, *lines]), citations=cited)

    def latin_names(self, entities: Sequence[Entity]) -> dict[str, str]:
        """The Latin spelling of each name written in Arabic script, by entity id, for
        an answer in English or French: "Sara Khalil (سارة خليل)".

        The documents only ever wrote سارة خليل, so the spelling is the model's, asked
        once for all the names still without one and kept on the record
        (EntityRepository.set_latin_names): the next answer needs no model call. A
        model that cannot answer leaves the names as they are.
        """
        spelled = {e.id: e.latin_name for e in entities if e.latin_name}
        missing = [e for e in entities if e.id not in spelled and _right_to_left(e.canonical_name)]
        if not missing:
            return spelled
        names = list(dict.fromkeys(e.canonical_name for e in missing))
        # The library's own Latin names, so one it already has is spelled its way:
        # شركة أكمي القابضة came back "Akmei Holding Company" beside ACME Holding Ltd.
        known = [
            e.canonical_name
            for kind in sorted({e.entity_type for e in missing})
            for e in self._entities.list_entities(kind)
            if not _right_to_left(e.canonical_name)
        ][:_KNOWN_SPELLINGS]
        try:
            reply = self._model.complete(
                render("transliterate_names", names="\n".join(names), known="\n".join(known)),
                max_tokens=_ROUTE_TOKENS + 40 * len(names),
                temperature=0.0,
                json_schema=TRANSLITERATE_SCHEMA,
            )
            pairs = json.loads(reply)["names"]
            latin = {
                str(pair["arabic"]).strip(): " ".join(str(pair["latin"]).split()) for pair in pairs
            }
        except Exception as exc:  # a spelling is a nicety; the answer stands without
            logger.info("Names left in Arabic script: %s", exc)
            return spelled
        found = {
            e.id: latin[e.canonical_name]
            for e in missing
            # Latin letters only: a reply that is the Arabic again is no spelling.
            if latin.get(e.canonical_name) and not _right_to_left(latin[e.canonical_name])
        }
        if found:
            self._entities.set_latin_names(found)
        return {**spelled, **found}

    def _category_count(
        self,
        subject: str,
        words: dict[str, str],
        question: str = "",
        *,
        scope: frozenset[str] | None = None,
    ) -> ChatAnswer | None:
        """How many documents there are, in one category or across all of them.

        Only when documents are what the question counts. "How many people pay rent in
        the documents?" was routed here -- it is "how many ... in the documents" -- and
        got the count of documents by category, written from the rows with no model to
        notice it answered nothing. A question counting anything else is left to
        retrieval, which can read who pays.
        """
        library = self._documents.list_all()
        categories = {d.category for d in library if d.category}
        if question and _counts_something_else(question, categories):
            logger.info("Category count declined: %r counts something else", question)
            return None
        documents = [d for d in library if scope is None or d.id in scope]
        total = len(documents)
        if not subject:
            counts = Counter(document.category or words["uncategorised"] for document in documents)
            if not counts:
                return ChatAnswer(text=words["total"].format(n=0))
            lines = [f"- {name}: {count}" for name, count in counts.most_common()]
            return ChatAnswer(text="\n".join([words["breakdown"].format(n=total), *lines]))

        matching = [d for d in documents if (d.category or "").casefold() == subject.casefold()]
        if matching:
            return ChatAnswer(
                text=words["in_category"].format(n=len(matching), total=total, category=subject)
            )
        # No exact match. Only answer "none" when the library does use that word as a
        # category; otherwise it is a word from the documents, which a search answers.
        if any(subject.casefold() in category.casefold() for category in categories):
            return ChatAnswer(text=words["none_in_category"].format(category=subject))
        return None

    def _summary_of(
        self, subject: str, words: dict[str, str], *, scope: frozenset[str] | None = None
    ) -> ChatAnswer | None:
        """The summary already stored for one document, rather than a fresh one
        written from whichever passages a search happened to return -- or, for one
        outside the chat's scope, a sentence saying so."""
        if not subject:
            return None
        document = self._by_title(subject)
        if document is None:
            return None
        title = document.title or document.path.name
        if scope is not None and document.id not in scope:
            return ChatAnswer(text=words["outside_scope"].format(title=title))
        summary = self._documents.get_summary(document.id)
        if summary is None:
            return ChatAnswer(text=words["no_summary"].format(title=title))

        heading = title
        if document.category:
            heading += f" — {words['category']}: {document.category}"
        blocks = [heading, summary.short or summary.detailed]
        if summary.key_points:
            points = "\n".join(f"- {point}" for point in summary.key_points)
            blocks.append(f"{words['key_points']}:\n{points}")
        return ChatAnswer(text="\n\n".join(blocks))

    def library_facts(self, route: Route, filters: SearchFilters | None = None) -> str | None:
        """The library's own rows, for the model to answer a question about the
        collection from. Not an answer: facts to write one from.

        "List my documents", "which categories do I have" and "what have I got" all
        route here, and they want different answers. This used to return the finished
        reply -- every document with its category and summary -- so all three got the
        whole table, printed at once because no model was involved in it.

        The rows are still read here, so the count and the categories are the
        library's own and not the model's. What to say about them is the model's job.
        """
        if route.intent is not Intent.LIBRARY_OVERVIEW:
            return None
        library = self._documents.list_all()
        scope = self._scope(filters)
        documents = sorted(
            [d for d in library if scope is None or d.id in scope],
            key=lambda document: (document.modified_at, document.title or ""),
            reverse=True,
        )
        if not documents:
            return None

        # The count and the categories are taken over the whole library, never over
        # the lines below: a category that only the newest documents are in would
        # otherwise go missing from "which categories do I have?".
        counts = Counter(_category(document) for document in documents)
        scoped = f'scope="{len(documents)} of {len(library)} documents" ' if scope else ""
        header = [
            f'<library documents="{len(documents)}" {scoped}'
            f'categories="{", ".join(f"{name} ({n})" for name, n in sorted(counts.items()))}"/>'
        ]

        # Names first, for all of them. A name and a category cost about a dozen
        # tokens, and a list with a document missing is the one failure that cannot
        # be seen in the answer: "which names start with l" quietly leaves one out.
        named = [
            (
                document,
                f'<document name="{document.title or document.path.name}" '
                f'category="{_category(document)}"',
            )
            for document in documents
        ]
        spent = self._count_tokens("\n".join(header))
        for position, (_, line) in enumerate(named):
            spent += self._count_tokens(line)
            if spent > self._facts_budget:
                named = named[:position]
                break
        missing = len(documents) - len(named)

        # Then the summaries, on the newest, while there is room left for them.
        lines = [line for _, line in named]
        for position, (document, line) in enumerate(named[:_SUMMARY_LIMIT]):
            summary = self._documents.get_summary(document.id)
            if summary is None:
                continue
            text = " ".join((summary.short or summary.detailed).split()).replace('"', "'")
            addition = f' summary="{text}"'
            spent += self._count_tokens(addition)
            if spent > self._facts_budget:
                break
            lines[position] = line + addition

        # Nothing is said about how many summaries are here. It is a fact about the
        # record, not about the library, and said out loud the model repeated it:
        # "list" ended with "Summaries are missing for 2 documents", which is not an
        # answer to it. The prompt covers what a line without a summary means.
        # Then the names each document mentions, last, so they are what the budget
        # drops first: a list of documents without its names still answers half the
        # question, and the prompt makes the model say which half is missing.
        for position, (document, _) in enumerate(named):
            names = [
                found.entity.canonical_name
                for found in self._entities.entities_in_document(document.id)[:_NAMES_PER_DOCUMENT]
            ]
            if not names:
                continue
            addition = f' mentions="{", ".join(names)}"'
            spent += self._count_tokens(addition)
            if spent > self._facts_budget:
                break
            lines[position] += addition

        lines = [line + "/>" for line in lines]

        tail = []
        if missing > 0:
            tail.append(
                f"<note>{missing} older documents did not fit and are missing from the "
                "records above, so any list or count taken from them may be incomplete; "
                "the Documents screen shows all of them.</note>"
            )
        return "\n".join([*header, *lines, *tail])

    def entity_facts(
        self, question: str, filters: SearchFilters | None = None
    ) -> EntityFacts | None:
        """The records of the people, organisations and places `question` names, or
        None when it names none the library holds.

        The records are what a person keeps on the Entities screen. Without them
        the model only has the passages, which spell one person several ways: asked
        how many people are called Ali, it counted "Ali" and "Ali Haddad" as two
        after they had been merged into one. A record is one entity whatever it is
        called, and it carries what the passages are scattered across -- the dated
        changes, the connections, every document it is in.
        """
        found = self._entities.entities_named_in(question, limit=_ENTITIES)
        scope = self._scope(filters)
        records: list[str] = []
        ids: list[str] = []
        names: list[str] = []
        spent = 0
        for entity in found:
            picture = self._picture(entity.id, scope)
            if picture is None or (scope is not None and not picture.documents):
                continue
            record = _entity_record(picture)
            cost = self._count_tokens(record)
            if records and spent + cost > _ENTITY_BUDGET:
                break
            records.append(record)
            ids.append(entity.id)
            names.append(entity.canonical_name)
            spent += cost
        if not records:
            return None
        return EntityFacts(
            text=_entities_block(records),
            entity_ids=ids,
            names=names,
            tokens=spent,
            records=tuple(records),
        )

    def passage_entities(
        self,
        context: Sequence[ContextChunk],
        known: EntityFacts | None,
        filters: SearchFilters | None = None,
    ) -> PassageEntities:
        """Who the passages found are about: the names each one mentions, and the
        records of those the question did not name, added to `known`.

        "How many people pay rent?" names nobody, so `entity_facts` has nothing to
        give, and the model counted "Ali" in one lease and "Ali Haddad" in another as
        two tenants after they had been merged into one record. The passages say who
        they mention through the mentions table, as the records those names belong
        to now; each passage is tagged with them, and their records go with it.

        The new records spend PASSAGE_ENTITY_BUDGET, which the caller kept back from
        the passages: the most mentioned first, and one that does not fit is skipped
        for a smaller one.
        """
        by_chunk = self._entities.entities_in_chunks(
            [chunk.chunk_id for chunk in context if chunk.chunk_id]
        )
        mentioned = {chunk.n: by_chunk.get(chunk.chunk_id or "", []) for chunk in context}
        names = {n: [e.canonical_name for e in found] for n, found in mentioned.items() if found}

        # A question that names someone already has its records, and more only crowd
        # them: with every place and amount the passages mention beside "Ali", the
        # model went back to counting "Ali" and "Ali Haddad" as two. Who the passages
        # mention is added only when the question names nobody, and only people and
        # organisations -- what "how many people" and "which companies" count.
        if known is not None:
            return PassageEntities(facts=known, names=names)
        records: list[str] = []
        ids: list[str] = []
        named: list[str] = []
        passages: Counter[str] = Counter(
            e.id
            for found in mentioned.values()
            for e in found
            if e.entity_type.upper() in _PASSAGE_RECORD_TYPES
        )
        spent = 0
        scope = self._scope(filters)
        for entity_id, _ in passages.most_common():
            if entity_id in ids:
                continue
            picture = self._picture(entity_id, scope)
            if picture is None or (scope is not None and not picture.documents):
                continue
            record = _entity_record(picture)
            cost = self._count_tokens(record)
            if spent + cost > PASSAGE_ENTITY_BUDGET:
                continue
            records.append(record)
            ids.append(entity_id)
            named.append(picture.entity.canonical_name)
            spent += cost
        if not records:
            return PassageEntities(facts=None, names=names)
        facts = EntityFacts(
            text=_entities_block(records),
            entity_ids=ids,
            names=named,
            tokens=(known.tokens if known else 0) + spent,
            records=tuple(records),
        )
        return PassageEntities(facts=facts, names=names)

    def _by_title(self, subject: str) -> Document | None:
        """The document a name refers to: an exact title first, then a containment
        match, so "the lease contract" still finds "lease"."""
        documents = self._documents.list_all()
        folded = subject.casefold().strip()
        for document in documents:
            if (document.title or "").casefold() == folded:
                return document
        matches = [
            document
            for document in documents
            if (document.title or "")
            and (
                (document.title or "").casefold() in folded
                or folded in (document.title or "").casefold()
            )
        ]
        # Only when it names exactly one. Two matches means the question was vaguer
        # than the library, and a search answers that better than a guess does.
        return matches[0] if len(matches) == 1 else None


def _entity_record(picture: EntityPicture) -> str:
    """One entity as the answer prompt reads it: who it is, every name it goes by,
    what changed and when, who it is connected to, and where it is mentioned."""
    entity = picture.entity
    mentions = sum(document.mentions for document in picture.documents)
    head = (
        f'<entity name="{_attr(entity.canonical_name)}" type="{_attr(entity.entity_type)}"'
        + (f' also_written="{_attr("; ".join(entity.aliases))}"' if entity.aliases else "")
        + (f' latin="{_attr(entity.latin_name)}"' if entity.latin_name else "")
        + f' mentions="{mentions}" documents="{len(picture.documents)}">'
    )
    lines = [head]
    for entry in picture.timeline[-_RECORD_LINES:]:
        state = entry.state
        said = state.attributes.get("summary") or ", ".join(
            f"{key}: {value}" for key, value in state.attributes.items()
        )
        when = "".join(
            f' {name}="{_day(value)}"'
            for name, value in (("from", state.valid_from), ("to", state.valid_to))
            if value is not None
        )
        where = f' document="{_attr(entry.document_title)}"' if entry.document_title else ""
        page = f' page="{entry.page}"' if entry.page is not None else ""
        now = ' current="yes"' if entry.open else ""
        lines.append(f"<state{when}{where}{page}{now}>{_attr(str(said))}</state>")
    for connection in picture.connections[:_RECORD_LINES]:
        other = "to" if connection.direction == "out" else "from"
        when = "".join(
            f' {name}="{_day(value)}"'
            for name, value in (("since", connection.valid_from), ("until", connection.valid_to))
            if value is not None
        )
        lines.append(
            f'<connection relation="{_attr(connection.relation_type.replace("_", " "))}" '
            f'{other}="{_attr(connection.canonical_name)}" '
            f'type="{_attr(connection.entity_type)}"{when}/>'
        )
    documents = sorted(picture.documents, key=lambda d: (-d.mentions, d.title or ""))
    for document in documents[:_RECORD_LINES]:
        pages = ", ".join(str(page) for page in document.pages)
        lines.append(
            f'<document name="{_attr(document.title or document.document_id)}"'
            + (f' pages="{pages}"' if pages else "")
            + f' mentions="{document.mentions}"/>'
        )
    if len(documents) > _RECORD_LINES:
        lines.append(f'<more documents="{len(documents) - _RECORD_LINES}"/>')
    lines.append("</entity>")
    return "\n".join(lines)


def _entities_block(records: Sequence[str]) -> str:
    return "<entities>\n" + "\n".join(records) + "\n</entities>"


def _attr(text: str) -> str:
    """Text safe inside a record's double-quoted attribute or between its tags."""
    return " ".join(text.split()).replace('"', "'").replace("<", "&lt;").replace(">", "&gt;")


def _day(value: datetime) -> str:
    return f"{value.day} {value:%B %Y}"


#: A question that asks for everyone or everything of a kind across the passages: a
#: count, "who else", a list of all of them.
_GATHERS = re.compile(
    r"\bhow\s+many\b|\bcombien\b|(?:^|\s)كم\s|\bwho\s+else\b|\bwhat\s+else\b"
    r"|\blist\s+(?:all|every)\b|\bqui\s+d['\u2019]autre\b|من\s+(?:غير|أيضا|ايضا)"
    # Every document that says something: "list the line of every document that
    # includes money" was answered in one pass with 6 of the 10.
    r"|\b(?:every|each|all(?:\s+the)?)\s+(?:documents?|files?)\b"
    r"|\b(?:which|what)\s+(?:documents|files)\b|\b(?:documents|files)\s+(?:that|which|with)\b"
    r"|\b(?:tous\s+les|chaque|quels)\s+(?:documents?|fichiers?)\b"
    # Arabic as fold_name leaves it: ئ as ي, ة as ه, أ as ا.  # noqa: RUF003
    r"|(?:كل|جميع|اي)\s+(?:الوثايق|المستندات|الملفات|وثيقه|مستند)"
    r"|ما\s+(?:هي\s+)?(?:الوثايق|المستندات|الملفات)",
    re.IGNORECASE,
)


def gathers_across_passages(question: str) -> bool:
    """Whether `question` asks for every one of something the passages hold, which
    the model has to go through passage by passage: "how many people pay rent?".

    Answered in one pass, qwen3:8b read the English lease and stopped -- "only one
    person pays rent" -- with Sara Khalil's Arabic lease the first passage it was
    given and her record beside it. With reasoning on it went through both, twice out
    of twice. The same lesson as Task 16's library listing: picking every match out
    of a list is work it cannot do in one pass.
    """
    return _GATHERS.search(fold_name(question)) is not None


#: What a counting question counts: the word after "how many", "combien de" or "كم"
#: (past "عدد", as in "كم عدد المستندات").
_HOW_MANY = re.compile(
    r"\bhow\s+many\s+(\w+)|\bcombien\s+(?:de\s+|d['\u2019])(\w+)|كم\s+(?:عدد\s+)?(\w+)",
    re.IGNORECASE,
)
#: Counted words that are documents, or that name nothing ("how many are in Finance?",
#: "how many do I have?"), folded as fold_name folds them.
_DOCUMENT_COUNTS = frozenset(
    fold_name(word).casefold()
    for word in [
        "documents",
        "document",
        "docs",
        "files",
        "file",
        "pdfs",
        "pdf",
        "items",
        "records",
        "are",
        "is",
        "do",
        "does",
        "did",
        "have",
        "has",
        "there",
        "of",
        "in",
        "i",
        "we",
        "you",
        "fichiers",
        "fichier",
        "مستند",
        "مستندا",
        "مستندات",
        "المستندات",
        "ملف",
        "ملفا",
        "ملفات",
        "الملفات",
        "وثيقة",
        "وثائق",
        "الوثائق",
    ]
)


def _counts_something_else(question: str, categories: set[str]) -> bool:
    """Whether `question` asks how many of something other than documents: people,
    tenants, payments. A category counts as documents -- "how many contracts?" is a
    count of the Contract category -- matched loosely, so "invoices" is "Invoice"."""
    found = _HOW_MANY.search(fold_name(question))
    if found is None:
        return False
    counted = next(group for group in found.groups() if group).casefold()
    if counted in _DOCUMENT_COUNTS:
        return False
    stem = counted.rstrip("s")
    return not any(
        stem and (stem in category.casefold() or category.casefold().rstrip("s") in counted)
        for category in categories
    )


#: A library of more documents than this is listed from its rows, not by the model.
LISTED_BY_THE_MODEL = 40
#: The names shown under each category of such a listing, newest first.
LISTED_PER_CATEGORY = 8
#: A question about the library that wants something other than the list: how many,
#: which categories, which names begin with a letter, the newest. Folded as fold_name
#: folds it (ئ as ي, ة as ه, أ as ا).  # noqa: RUF003
_NARROWS_THE_LISTING = re.compile(
    r"\bhow\s+many\b|\bcount\b|\bcategor|\bstart|\bbegin|\bnewest\b|\blatest\b|\boldest\b"
    r"|\blargest\b|\bbiggest\b|\bcombien\b|\bcatégor"
    r"|(?:^|\s)(?:كم|قديش|عدد)\s|فيات|الفيه|تصنيف|تبدا|يبدا|احدث|اخر|اقدم|اكبر",
    re.IGNORECASE,
)


def _category(document: Document) -> str:
    return document.category or "not categorised"


#: A question about money ...
_ASKS_FOR_MONEY = re.compile(
    r"\b(?:money|amounts?|prices?|costs?|payments?|sums?|fees?|currenc(?:y|ies)|dollars?|euros?"
    r"|argent|montants?|prix|sommes?|paiements?)\b"
    # Arabic as fold_name leaves it: ئ as ي, ة as ه, أ as ا.  # noqa: RUF003
    # Whole words: مال is inside اعمال, business.
    r"|(?<!\w)(?:ال)?(?:مال|ماليه|اموال|مبلغ|مبالغ|سعر|اسعار|دفعات)(?!\w)",
    re.IGNORECASE,
)
#: ... that asks which documents hold it.
_ASKS_WHICH_DOCUMENTS = re.compile(
    r"\b(?:documents?|files?|fichiers?)\b|الوثايق|المستندات|الملفات|وثيقه|مستند",
    re.IGNORECASE,
)
#: What makes it a question about some amounts, which the model reads for itself.
_NARROWS_AMOUNTS = re.compile(
    r"\b(?:total|sum|average|over|above|under|below|more|less|greater|higher|lower|highest"
    r"|lowest|largest|biggest|smallest|unpaid|paid|due|owed|somme\s+totale|plus|moins"
    r"|payée?s?|impayée?s?)\b|اجمالي|مجموع|اكثر|اقل|مدفوع",
    re.IGNORECASE,
)
#: An amount of money: a number with a currency before or after it.
_AMOUNT = re.compile(
    r"(?:USD|EUR|GBP|LBP|CHF|[$€£])\s?\d"
    r"|\d[\d.,]*(?:\s\d{3})*\s?(?:(?:USD|EUR|GBP|LBP|CHF|dollars?|euros?)(?![A-Za-z])|[$€£]"
    r"|دولار|يورو|ليرة|جنيه|ريال|درهم)",
    re.IGNORECASE,
)
#: Asks for the documents' names and nothing else, as fold_name leaves it.
_NAMES_ONLY = re.compile(
    r"\b(?:names?|titles?|noms?|titres?)\b|اسماء|اسم|عناوين",
    re.IGNORECASE,
)


def _isolated(text: str) -> str:
    """`text` between the Unicode first-strong isolate and its end (U+2068, U+2069):
    shown in its own direction inside a line written in the other one."""
    return f"⁨{text}⁩"


_SENTENCE_END = re.compile(r"(?<=[.!?؟;])\s+|\n+")
#: Lines quoted per document; the rest are counted.
_AMOUNT_LINES = 5


def _in_scope(document: Document, filters: SearchFilters) -> bool:
    """Whether chat's scope -- one document, a category -- takes in `document`."""
    modified = document.modified_at
    return (
        (not filters.document_ids or document.id in filters.document_ids)
        and (not filters.categories or document.category in filters.categories)
        and (not filters.languages or document.language in filters.languages)
        and (not filters.file_types or document.file_type in filters.file_types)
        and (not filters.statuses or document.status in filters.statuses)
        and (filters.modified_from is None or modified >= filters.modified_from)
        and (filters.modified_to is None or modified <= filters.modified_to)
    )


def _cited(n: int, chunk: Chunk, document: Document, title: str) -> ContextChunk:
    return ContextChunk(
        n=n,
        chunk_id=chunk.id,
        document_id=document.id,
        title=title,
        category=document.category,
        language=document.language,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        text=chunk.text,
        tokens=0,
    )


#: Latin names shown to the transliteration, to reuse when one is the same name.
_KNOWN_SPELLINGS = 80

#: Answer languages written in Latin letters: their names come first in Latin too.
LATIN_ANSWERS = frozenset({"en", "fr"})


def _right_to_left_in(text: str) -> bool:
    return bool(re.search(r"[֐-ࣿ]", text))


def _right_to_left(name: str) -> bool:
    return detect(name, minimum_characters=2).language in RIGHT_TO_LEFT


def _shown(entity: Entity, latin: str | None) -> str:
    """A name as an answer writes it: "Sara Khalil (سارة خليل)" with a Latin spelling,
    else as the documents do."""
    if latin:
        return f"{latin} ({entity.canonical_name})"
    return entity.canonical_name


def _pages(pages: list[int], words: dict[str, str]) -> str:
    if not pages:
        return ""
    label = words["pages"] if len(pages) != 1 else words["page"]
    return f" ({label} {', '.join(str(page) for page in pages)})"
