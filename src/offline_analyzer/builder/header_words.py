"""The person's name, email, phone, address and job title, changed as said (Ali,
2026-11-09, chat "Cv with random content but my own info": "change the name and put ali
darwish" renamed the Summary heading; "change the email into alidarwish1221@gmail.com"
failed with "no value given for {{email}}"; "email alidarwish1221@gmail.com" was taken as
a question -- "no logic, no thinking").

On a CV or a letter "the name" is the person's, "the email" is the one written under it:
read here, in code, before any model, and made where the document writes it -- the old
value replaced everywhere it is (the sign-off too), or its empty field filled.

- "change the name and put ali darwish", "change the name of the person to Ali Darwish",
  "my name is Ali Darwish", "put ali darwish as the name", "name: Ali Darwish";
- "change the email into x@y.com", "email x@y.com", "the email elena... make it x@y.com",
  "x@y.com" alone; a known address mistyped ("gmai.com") written right, and said;
- "phone 70 123 456", "change my number to +961 70 123 456";
- "change the address to achrafieh beirut", "location: Beirut, Lebanon";
- "change the job title to software engineer", "headline: Data Analyst".
"Change the name of the Summary section", "the company name", "the file name" are not.
"""

from __future__ import annotations

import re

from offline_analyzer.builder import tidy
from offline_analyzer.builder.ops import Op
from offline_analyzer.builder.state import DocState

#: The kinds whose header is a person: their name, then their details.
PERSON_KINDS = frozenset({"cv", "cv_two_column", "cover_letter", "letter"})

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
#: "+961 71 555 136", "(555) 123-4567" (a number may open with its area code's bracket).
PHONE = re.compile(r"\+?\(?\d[\d\s().-]{5,}\d")
_LINK = re.compile(r"https?://|www\.|linkedin|github|\.com\b|\.io\b|\.dev\b", re.IGNORECASE)

_QUOTES = "\"'\u201c\u201d\u2018\u2019"
#: "in the document", "on the cv": where, not what.
_ON_THE_DOCUMENT = re.compile(
    r"\b(?:in|on|at)\s+(?:the\s+)?(?:cv|resume|document|letter|doc)\b", re.IGNORECASE
)
_WORDS = {
    "name": r"(?:full\s+)?name(?:\s+of\s+(?:the\s+)?(?:person|candidate|owner|applicant|sender))?",
    "email": r"e-?mail(?:\s+address)?|mail(?:\s+address)?",
    "phone": r"(?:phone|mobile|cell|telephone|tel)(?:\s+number)?|number",
    "location": r"(?:home\s+)?address|location|city",
    "headline": r"job\s+title|headline|title\s+under\s+(?:my|the)\s+name|target\s+role",
}
_FIELD = "|".join(f"(?P<{key}>{words})" for key, words in _WORDS.items())
_WHOSE = (
    r"(?:the\s+|my\s+|his\s+|her\s+|its\s+)?"
    r"(?:(?:current|old|existing|present|actual|new|correct|right|real)\s+)?"
)
_WHERE = r"(?:\s+(?:in|on|at)\s+(?:the\s+)?(?:cv|resume|document|letter|doc|top|header))?"
_SETS = (
    r"\s*(?:(?:and|&)\s+(?:put|write|use|make\s+it|set\s+it\s+to|change\s+it\s+to)"
    r"|to\s+be|to|in\s*to|as|with|=|:|->|becomes|be|should\s+be|for)\s+"
)
_SAID = [
    # "alidarwish1221@gmail.com is the new email", "ali darwish is my name", "+961 71555136
    # as my number"
    re.compile(
        r"^(?!(?:please\s+)?(?:put|use|write|make|set|change|replace|update|add|enter|type"
        r"|fix|correct|switch)\b)"
        rf"(?P<value>.+?)\s+(?:is|will\s+be|should\s+be|=|->|as|for)\s+{_WHOSE}"
        rf"(?:{_FIELD}){_WHERE}$",
        re.IGNORECASE,
    ),
    # "change the name and put ali darwish", "change the email into x@y.com"
    re.compile(
        rf"^(?:please\s+)?(?:change|set|update|replace|edit|fix|correct|make|put|switch)\s+"
        rf"{_WHOSE}(?:{_FIELD}){_WHERE}{_SETS}(?P<value>.+)$",
        re.IGNORECASE,
    ),
    # "my name is Ali Darwish", "the email should be x@y.com", "email: x@y.com"
    re.compile(
        rf"^{_WHOSE}(?:{_FIELD}){_WHERE}\s*(?:is|should\s+be|will\s+be|=|:|->|becomes)\s*"
        rf"(?P<value>.+)$",
        re.IGNORECASE,
    ),
    # "the email elena.martinez...... make it x@y.com"
    re.compile(
        rf"^{_WHOSE}(?:{_FIELD})\s+(?P<old>.+?)\s*[.…,;:-]*\s*(?:make\s+it|change\s+it\s+to|"
        rf"replace\s+it\s+with|should\s+be|->)\s+(?P<value>.+)$",
        re.IGNORECASE,
    ),
    # "put ali darwish as the name", "use x@y.com for the email"
    re.compile(
        rf"^(?:please\s+)?(?:put|use|write|make)\s+(?P<value>.+?)\s+(?:as|for)\s+{_WHOSE}"
        rf"(?:{_FIELD}){_WHERE}$",
        re.IGNORECASE,
    ),
    # "email x@y.com", "phone +961 70 123 456": only these two, their values unmistakable
    # ("address the letter to ...", "name the section ..." are not).
    re.compile(
        rf"^{_WHOSE}(?:(?P<email>{_WORDS['email']})|(?P<phone>{_WORDS['phone']}))\s+"
        r"(?P<value>.+)$",
        re.IGNORECASE,
    ),
]
#: Another name than the person's: a section's, the company's, the file's.
_NOT_THE_PERSON = re.compile(
    r"\b(?:section|heading|headings|part|file|document|doc|company|employer|school|"
    r"university|project|template|chat|title\s+of)\b",
    re.IGNORECASE,
)


#: "the name is wrong", "make the name bold": said about it, not its new value.
_NOT_A_VALUE = re.compile(
    r"^(?:wrong|incorrect|misspel\w*|not\b|too\b|missing|empty|ugly|bad|off|fine|ok(?:ay)?|good|"
    r"correct|right|bold|italic|underlined?|bigger|smaller|larger|centered|centred|red|blue|"
    r"green|black|white|grey|gray|navy|uppercase|lowercase|capitals?|caps|the\s+same|it|that|"
    r"this)\b",
    re.IGNORECASE,
)


#: An email address said with "email" anywhere, not to write to someone.
_MAIL_WORD = re.compile(
    r"\be-?mail\b|\bmail\s+address\b|(?<!\w)(?:ال)?(?:إيميل|ايميل|ايميلي|إيميلي|بريد|بريدي)(?!\w)",
    re.IGNORECASE,
)
_TO_SOMEONE = re.compile(
    r"\b(?:send|write|draft|compose|reply|forward|contact|cc|bcc)\b"
    r"|(?<!\w)(?:ابعث|ابعت|أرسل|ارسل|راسل|اكتب)(?!\w)",
    re.IGNORECASE,
)
#: A phone number said with "phone" anywhere, in English or Arabic.
_PHONE_WORD = re.compile(
    r"\b(?:phone|mobile|cell|number|tel)\b"
    r"|(?<!\w)(?:ال)?(?:هاتف|هاتفي|تلفون|تلفوني|تليفون|موبايل|موبايلي|جوال|جوالي|رقم|رقمي)(?!\w)",
    re.IGNORECASE,
)
_CALL = re.compile(r"\bcall\b|(?<!\w)(?:اتصل|دق|رن)(?!\w)", re.IGNORECASE)
#: Said in Arabic: (field, pattern with a `value` group).
_VERB_AR = r"(?:(?:غيّر|غير|بدّل|بدل|عدّل|عدل|حط|ضع|خلّي|خلي|اجعل|صحّح|صحح)\s+)?"
#: "to" / "is" between what is changed and its value; «لعلي» ("to Ali") only before a
#: name or a job title -- a place may start with the letter ("بيروت", "لبنان").
_TO_AR = r"(?:\s*(?:إلى|الى|:|=|هو|هي|صار|يكون)\s*|\s+)"
_TO_AR_ATTACHED = r"(?:\s*(?:إلى|الى|:|=|هو|هي|صار|يكون)\s*|\s+لـ?(?=\S)|\s+)"
#: How it looks, not what it says: «بالنص», «على اليمين», «كبّر خطه», «بلون أزرق», «عريض».
_A_LOOK_AR = re.compile(
    r"(?<!\w)(?:بالنص|بالوسط|بالمنتصف|بالنصف|على\s+اليمين|على\s+اليسار|يمين|يسار|"
    r"كبّر|كبر|صغّر|صغر|أكبر|اكبر|أصغر|اصغر|خطه|خطها|الخط|بخط|لون|لونه|بلون|عريض|"
    r"غامق|مائل|تحته\s+خط|حجم|بحجم)(?!\w)"
)
#: Another name than the person's: a section's, a file's, a company's.
_NOT_THE_PERSON_AR = re.compile(
    r"(?<!\w)(?:ال)?(?:قسم|ملف|مستند|شركة|جدول|مشروع|عنوان|فصل|صفحة|موضوع)(?!\w)"
)
_SAID_AR: list[tuple[str, re.Pattern[str]]] = [
    (
        "name",
        re.compile(
            rf"^{_VERB_AR}(?:ال)?اسم(?:\s+(?:ال)?(?:كامل|شخص|صاحب\s+السيرة))?{_TO_AR_ATTACHED}"
            r"(?P<value>[^\d@]{3,60})$"
        ),
    ),
    ("name", re.compile(r"^اسمي\s+(?:هو\s+)?(?P<value>[^\d@]{3,60})$")),
    (
        "headline",
        re.compile(
            rf"^{_VERB_AR}(?:ال)?(?:مسمى\s+(?:ال)?وظيفي|وظيفة|منصب|مهنة|عنوان\s+(?:ال)?وظيفي)"
            rf"{_TO_AR_ATTACHED}(?P<value>[^\d@]{{3,80}})$"
        ),
    ),
    (
        "headline",
        re.compile(
            r"^(?:أنا|انا)\s+(?P<value>(?:مهندس|مطور|مصمم|محلل|مدير|مستشار|محاسب|معلم|ممرض|طبيب|باحث|مبرمج)\S*(?:\s+\S+){0,3})$"
        ),
    ),
    (
        "location",
        re.compile(
            rf"^{_VERB_AR}(?:ال)?(?:عنوان|عنواني|مدينة|سكن|مكان\s+السكن|موقع){_TO_AR}"
            r"(?P<value>[^@]{3,80})$"
        ),
    ),
]
#: A job title alone ("software engineer", "i am a data analyst"): the CV's job title.
_ROLE_ALONE = re.compile(
    r"^(?:(?:i\s*(?:'m|am)|i\s+work\s+as|my\s+(?:job|role|title)\s+is)\s+)?(?:an?\s+)?"
    r"(?P<value>(?:[a-z/+&.-]+\s+){0,3}(?:engineer|developer|designer|analyst|manager|"
    r"consultant|accountant|teacher|nurse|doctor|architect|scientist|specialist|"
    r"administrator|lead|director|officer|assistant|intern|coordinator|technician|writer|"
    r"editor|marketer|programmer|researcher|lawyer|pharmacist|translator|"
    r"representative|executive|strategist|auditor|instructor|trainer))$",
    re.IGNORECASE,
)
#: "make it the lead", "add the assistant": an instruction, not a job title.
_NOT_IN_A_TITLE = frozenset(
    [
        "make",
        "change",
        "set",
        "put",
        "add",
        "remove",
        "delete",
        "move",
        "turn",
        "use",
        "write",
        "give",
        "show",
        "keep",
        "it",
        "the",
        "this",
        "that",
        "these",
        "those",
        "is",
        "are",
        "was",
        "be",
        "will",
        "should",
        "can",
        "to",
        "for",
        "of",
        "or",
        "my",
        "your",
        "his",
        "her",
        "our",
        "their",
        "with",
        "in",
        "on",
        "at",
        "no",
        "not",
    ]
)
#: Marks a job title said alone (a CV's, not a letter's).
ALONE = "<alone>"


def said(clause: str) -> tuple[str, str, str] | None:
    """(field, value, old value said or "") when `clause` sets one of the person's
    details; None otherwise. An email without its @ ("alidarwish1221") comes back as it
    was said: ask for the rest, or find it said before."""
    text = " ".join(clause.strip().strip("\"'").split()).rstrip(" .!")
    if EMAIL.fullmatch(text):
        return "email", text, ""
    alone = _ROLE_ALONE.match(text)
    if alone and not any(
        w.casefold() in _NOT_IN_A_TITLE for w in alone.group("value").split()[:-1]
    ):
        return "headline", tidy.title(alone.group("value")), ALONE
    for pattern in _SAID:
        found = pattern.match(text)
        if not found:
            continue
        field = next((k for k in _WORDS if found.groupdict().get(k)), "")
        value = _value(field, found.group("value"))
        if not value:
            continue
        before = found.groupdict().get("old") or ""
        asked = _ON_THE_DOCUMENT.sub(" ", text[: found.start("value")])
        if field in ("name", "headline") and _NOT_THE_PERSON.search(asked):
            continue
        return field, value, before.strip(" .\u2026")
    addresses = EMAIL.findall(text)
    if addresses and _MAIL_WORD.search(text) and not _TO_SOMEONE.search(text):
        # "use alidarwish1221@gmail.com instead of the old email", «الإيميل الجديد ...»:
        # the last one said.
        return "email", addresses[-1], addresses[0] if len(addresses) > 1 else ""
    numbers = [n for n in PHONE.findall(text) if len(re.sub(r"\D", "", n)) >= 7]
    if numbers and _PHONE_WORD.search(text) and not _CALL.search(text) and not addresses:
        # "my number is now 71 555 136", «رقم الهاتف +961 71555136».
        return "phone", numbers[-1].strip(), ""
    for field, pattern in _SAID_AR:
        found = pattern.match(text)
        if not found:
            continue
        value = found.group("value").strip().strip(_QUOTES).rstrip(" .!،,")
        if field in ("name", "headline") and _NOT_THE_PERSON_AR.search(text):
            continue  # «غيّر اسم القسم إلى ...»: a section's name
        if _A_LOOK_AR.search(value):
            continue  # «حط الاسم بالنص وكبّر خطه»: where it goes and how big, not a name
        if value and not _NOT_A_VALUE.match(value) and len(value.split()) <= 10:
            return field, tidy.person(value) if field == "name" else value, ""
    return None


def _value(field: str, said_value: str) -> str:
    value = said_value.strip().strip(_QUOTES).rstrip(" .!,;")
    if field == "email":
        found = EMAIL.search(value)
        if found:
            return found.group(0)
        bare = re.fullmatch(r"[\w.+-]{3,40}", value)
        return bare.group(0) if bare and not _NOT_A_VALUE.match(value) else ""
    if field == "phone":
        found = PHONE.search(value)
        return (
            found.group(0).strip() if found and len(re.sub(r"\D", "", found.group(0))) >= 7 else ""
        )
    if EMAIL.search(value) or not value or _NOT_A_VALUE.match(value):
        return ""
    words = value.split()
    if field == "name":
        if len(words) > 5 or re.search(r"\d|[@/\\]", value):
            return ""
        return tidy.person(value)
    if field == "location":
        return tidy.place(value) if len(words) <= 10 else ""
    if field == "headline":
        return tidy.title(value) if len(words) <= 12 else ""
    return ""


def ops(clause: str, state: DocState) -> list[Op]:
    """The ops for one of the person's details set in `clause`, for a document whose
    header is a person; [] otherwise."""
    if state.doc_type not in PERSON_KINDS:
        return []
    found = said(clause)
    if found is None:
        return []
    field, value, before = found
    if before == ALONE and state.doc_type not in ("cv", "cv_two_column"):
        return []
    if field == "email" and "@" not in value:
        return []  # "alidarwish1221": asked for whole (missing_domain)
    header = state.header
    notes: list[Op] = []
    if field == "email":
        right = tidy.mail_written_right(value)
        if right != value:
            notes.append(Op(op="note", text=f"{value} written as {right} (a mistyped address)"))
            value = right
        value = value.casefold()
    if field == "name":
        return [*notes, *_replace_or_fill(state, header.title, "full_name", value, "name")]
    if field == "headline":
        old = header.subtitle or ""
        if "{{" in old or not old.strip():
            return _replace_or_fill(state, old, "headline", value, "job title")
        role = re.split(r"\s+(?:with|at|in|for|\||-|\u2013|\u2014)\s+|,\s+", old, maxsplit=1)[0]
        if role.casefold() == value.casefold():
            return [Op(op="note", text=f"The job title already says {role!r}")]
        # The line under the name only: the jobs below keep their own titles.
        return [Op(op="set_header", part="subtitle", text=old.replace(role, value, 1))]
    old = _detail(header.details, field)
    if old and "{{" not in old and old.casefold() != value.casefold():
        others = [d for d in header.details if d.strip() != old.strip()]
        if any(d.strip().casefold() == value.casefold() for d in others):
            # Written twice once it is in (a number added before, beside the old one): the
            # old one taken out, the new one kept once.
            kept = list(dict.fromkeys(d for d in header.details if d.strip() != old.strip()))
            return [*notes, Op(op="set_header", part="details", items=kept)]
    return [*notes, *_replace_or_fill(state, old, field, value, field)]


def _detail(details: list[str], field: str) -> str:
    """The detail under the name that holds `field`: its value, or its {{placeholder}}."""
    for detail in details:
        text = detail.strip()
        placeholder = re.fullmatch(r"\{\{\s*([\w.]+)\s*\}\}", text)
        if placeholder:
            name = placeholder.group(1)
            if (field == "email" and "email" in name) or (
                field == "phone" and name in ("phone", "mobile", "telephone")
            ):
                return text
            if field == "location" and name in ("location", "address", "city"):
                return text
            continue
        if field == "email" and EMAIL.search(text):
            return EMAIL.search(text).group(0)  # type: ignore[union-attr]
        if field == "phone" and PHONE.fullmatch(text) and not EMAIL.search(text):
            return text
        if (
            field == "location"
            and not EMAIL.search(text)
            and not PHONE.fullmatch(text)
            and not _LINK.search(text)
        ):
            return text
    return ""


def _replace_or_fill(state: DocState, old: str, field: str, value: str, said_as: str) -> list[Op]:
    old = old.strip()
    placeholder = re.fullmatch(r"\{\{\s*([\w.]+)\s*\}\}", old)
    if placeholder:
        return [Op(op="set_field", field=placeholder.group(1), text=value)]
    if old and old.casefold() == value.casefold():
        return [Op(op="note", text=f"The {said_as} already says {old!r}")]
    if old:
        return [Op(op="replace_text", find=old, replace=value)]
    if field in ("email", "phone", "location"):
        # Not written yet: put under the name with the others.
        details = [d for d in state.header.details if "{{" not in d]
        return [Op(op="set_header", part="details", items=[*details, value])]
    if field == "full_name":
        return [Op(op="set_header", part="title", text=value)]
    return [Op(op="set_header", part="subtitle", text=value)]


def missing_domain(clause: str, state: DocState) -> str | None:
    """What to ask when an email is said without its @ and domain ("replace the current
    email with alidarwish1221"); None otherwise."""
    if state.doc_type not in PERSON_KINDS:
        return None
    found = said(clause)
    if found is None or found[0] != "email" or "@" in found[1]:
        return None
    return (
        f"{found[1]!r} is not a whole email address -- say it with its @ and domain "
        f"(like {found[1]}@gmail.com) and I'll put it in."
    )


def address_said(history_texts: list[str], local: str) -> str | None:
    """The whole address said before in the chat whose name is `local`
    ("alidarwish1221" -> "alidarwish1221@gmail.com"), the latest first."""
    for text in reversed(history_texts):
        for address in reversed(EMAIL.findall(text)):
            if address.split("@")[0].casefold() == local.casefold():
                return tidy.mail_written_right(address)
    return None
