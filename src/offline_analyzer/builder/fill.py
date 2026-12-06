"""A template filled from what the person gave: values found by the model, checked
here, put in by code.

The model is asked only for the values (`fields_of` says which, `schema` holds it to
them); code then
- drops any value that is not in the sources -- a name, a number, a date, an email the
  person never gave is invented, and a wrong value is worse than a gap;
- fills emails, phone numbers and links the model missed, when the sources hold
  exactly one;
- puts the values in: one entry per job, one item per skill, one row per invoice line;
- leaves a field nothing gave as its placeholder -- not drawn in the document, listed
  in `fill.missing`, filled later when the person says it ("my phone is ...").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from offline_analyzer.builder.state import (
    PLACEHOLDER,
    DocState,
    Entry,
    FillInfo,
    get_text,
    set_text,
    walk_texts,
)

_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "the",
        "of",
        "in",
        "at",
        "on",
        "for",
        "to",
        "with",
        "from",
        "by",
        "as",
        "is",
        "was",
        "be",
        "are",
        "or",
        "&",
        "-",
        "–",  # noqa: RUF001
        "—",
        ",",
        ".",
        "present",
        "now",
        "current",
        "today",
    ]
)


@dataclass
class Field:
    name: str
    hint: str = ""
    #: Written from the facts (a summary), not copied.
    write: bool = False
    #: A repeating group: a list of strings (`items`) or of objects (`subfields`).
    group: bool = False
    subfields: list[str] = field(default_factory=list)
    #: Subfields that are lists (an entry's bullets).
    list_subfields: set[str] = field(default_factory=set)

    @property
    def simple_list(self) -> bool:
        return self.group and not self.subfields


#: A hint that says the field is written from the facts: "write: ...", or in Arabic.
_WRITE_HINT = re.compile(r"^\s*(?:write|اكتب)\s*:\s*", re.IGNORECASE)


def written_hint(hint: str) -> tuple[str, bool]:
    """(what the field is, whether it is written from the facts): "write: a summary"
    and "اكتب: ملخصا" are both written."""
    found = _WRITE_HINT.match(hint)
    return (hint[found.end() :], True) if found else (hint, False)


def fields_of(template: DocState) -> list[Field]:
    """The template's fields, in the order they appear: single values and repeating
    groups (with what each item of the group holds)."""
    groups: dict[str, Field] = {}
    for section in template.sections:
        group = section.repeat
        if not group:
            continue
        said, write = written_hint(template.hints.get(group, ""))
        found = groups.setdefault(group, Field(group, said, write=write, group=True))
        texts: list[str] = []
        bullets: list[str] = []
        for entry in section.entries:
            texts.extend([entry.title, entry.org, entry.location, entry.dates, entry.text])
            bullets.extend(entry.bullets)
        if section.table is not None:
            texts.extend(c for row in section.table.rows for c in row)
        texts.extend(section.items)
        for text in texts + bullets:
            for match in PLACEHOLDER.finditer(text):
                name = match.group(1)
                if name.startswith(f"{group}.") and name.split(".", 1)[1] not in found.subfields:
                    found.subfields.append(name.split(".", 1)[1])
        for text in bullets:
            for match in PLACEHOLDER.finditer(text):
                if match.group(1).startswith(f"{group}."):
                    found.list_subfields.add(match.group(1).split(".", 1)[1])
    fields: list[Field] = []
    seen: set[str] = set()
    for name in template.placeholders():
        head = name.split(".", 1)[0]
        if head in groups:
            if head not in seen:
                fields.append(groups[head])
                seen.add(head)
            continue
        if name in seen:
            continue
        seen.add(name)
        said, write = written_hint(template.hints.get(name, ""))
        fields.append(Field(name, said, write=write))
    for group_name, found_group in groups.items():
        if group_name not in seen:
            fields.append(found_group)
    return fields


def schema(fields: list[Field]) -> dict[str, Any]:
    """The JSON the model returns: every field, null when not given."""
    nullable = {"type": ["string", "null"]}
    properties: dict[str, Any] = {}
    for item in fields:
        if item.simple_list:
            properties[item.name] = {"type": "array", "items": {"type": "string"}}
        elif item.group:
            inner = {
                sub: (
                    {"type": "array", "items": {"type": "string"}}
                    if sub in item.list_subfields
                    else nullable
                )
                for sub in item.subfields
            }
            properties[item.name] = {
                "type": "array",
                "items": {"type": "object", "properties": inner, "required": list(inner)},
            }
        else:
            properties[item.name] = nullable
    found = {"type": "object", "properties": properties, "required": list(properties)}
    from offline_analyzer.builder.model import bounded

    # A person has more jobs and skills than a template has rows: bounded high.
    return bounded(found, most={"achievements": 12}, default=30)  # type: ignore[no-any-return]


def describe(fields: list[Field], template: DocState) -> str:
    """The fields, one line each, for the prompt."""
    lines = []
    for item in fields:
        hint = f" -- {item.hint}" if item.hint else ""
        if item.simple_list:
            written = " (write them)" if item.write else ""
            lines.append(f"- {item.name}: a list of strings{written}{hint}")
        elif item.group:
            subs = ", ".join(
                f"{s} (list)" if s in item.list_subfields else s for s in item.subfields
            )
            notes = "; ".join(
                f"{s}: {template.hints[f'{item.name}.{s}']}"
                for s in item.subfields
                if f"{item.name}.{s}" in template.hints
            )
            lines.append(
                f"- {item.name}: a list of objects with {subs}{hint}"
                + (f" ({notes})" if notes else "")
            )
        else:
            lines.append(f"- {item.name}{' (write it)' if item.write else ''}{hint}")
    return "\n".join(lines)


# --- the check -------------------------------------------------------------------------


#: The months, by number, as Lebanon / Syria, Egypt / the Gulf, and English say them.
MONTHS: dict[str, tuple[str, ...]] = {
    "01": ("كانون الثاني", "يناير", "january", "jan"),
    "02": ("شباط", "فبراير", "february", "feb"),
    "03": ("آذار", "اذار", "مارس", "march", "mar"),
    "04": ("نيسان", "أبريل", "ابريل", "april", "apr"),
    "05": ("أيار", "ايار", "مايو", "may"),
    "06": ("حزيران", "يونيو", "june", "jun"),
    "07": ("تموز", "يوليو", "july", "jul"),
    "08": ("آب", "اب", "أغسطس", "اغسطس", "august", "aug"),
    "09": ("أيلول", "ايلول", "سبتمبر", "september", "sept", "sep"),
    "10": ("تشرين الأول", "تشرين الاول", "أكتوبر", "اكتوبر", "october", "oct"),
    "11": ("تشرين الثاني", "نوفمبر", "november", "nov"),
    "12": ("كانون الأول", "كانون الاول", "ديسمبر", "december", "dec"),
}
_MONTH = re.compile(
    "|".join(
        rf"(?<!\w){re.escape(name)}(?!\w)"
        for name in sorted((n for names in MONTHS.values() for n in names), key=len, reverse=True)
    ),
    re.IGNORECASE,
)
_MONTH_NUMBER = {name.casefold(): n for n, names in MONTHS.items() for name in names}


def _arabic_plain(text: str) -> str:
    """Arabic letters without their variants: no diacritics, one alef, ya for alef maqsura,
    ha for ta marbuta."""
    text = re.sub(r"[\u064b-\u0652\u0640]", "", text)
    text = re.sub(r"[\u0623\u0625\u0622]", "\u0627", text)
    return text.replace("\u0649", "\u064a").replace("\u0629", "\u0647")


def _norm(text: str) -> str:
    text = text.casefold().replace("–", "-").replace("—", "-")  # noqa: RUF001
    # "كانون الأول" and "ديسمبر" are one month: compared by its number.
    text = _MONTH.sub(lambda m: f" month{_MONTH_NUMBER[m.group(0).casefold()]} ", text)
    text = _arabic_plain(text)
    text = re.sub(r"[^\w@.+%$€£#/-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _bare(token: str) -> str:
    """An Arabic word without its "و", "ال", "ب", "لل" in front."""
    return re.sub(r"^(?:وال|بال|فال|كال|لل|ال|و)(?=\w{2})", "", token)


def as_written(value: str, source: str) -> str:
    """`value` with its month names as the source writes them: the model wrote
    "ديسمبر 2026" for "كانون الأول 2026"."""

    def spelled(found: re.Match[str]) -> str:
        if not re.search("[\u0600-\u06ff]", found.group(0)):
            return found.group(0)  # English: "may" is also a verb
        number = _MONTH_NUMBER[found.group(0).casefold()]
        for name in MONTHS[number]:
            if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", source, re.IGNORECASE):
                return name
        return found.group(0)

    return _MONTH.sub(spelled, value)


def _tokens(text: str) -> list[str]:
    return [_bare(t) for t in re.findall(r"[\w@.+%$€£#/-]+", _norm(text)) if t.strip(".-/")]


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


@dataclass
class Sources:
    """What the person gave, read once for checking values against it."""

    text: str

    def __post_init__(self) -> None:
        self.normal = _tight(_norm(self.text))
        tokens = _tokens(self.text)
        # "Labs." at a sentence's end is the word "labs" too.
        self.words = set(tokens) | {t.strip(".,-/") for t in tokens}
        self.numbers = _numbers(self.text) | _numbers(self.text.replace(" ", ""))
        self.squashed = re.sub(r"\D", "", self.text)
        self.script = _script(self.text)

    def _translated(self, value: str) -> bool:
        """`value` is in the other script than the sources (Arabic written from English
        minutes): a translation, whose words cannot be found in them."""
        # Only Arabic from Latin: a Latin value from Arabic sources ("Google" in an Arabic
        # CV request) is still checked word for word.
        return _script(value) == "ar" and self.script == "latin"

    def has(self, value: str) -> bool:
        """`value` is copied from the sources: as it is, or word for word in another
        order or case ("2021 - Present" for "2021-present")."""
        normal = _tight(_norm(value))
        if not normal:
            return False
        if normal in self.normal:
            return True
        if self._translated(value):
            return _numbers(value) <= self.numbers
        digits = re.sub(r"\D", "", value)
        if len(digits) >= 7 and digits in self.squashed:  # a phone number written otherwise
            return True
        if not _numbers(value) <= self.numbers:
            return False
        words = [t for t in _tokens(value) if t not in _STOP]
        if not words:
            return True
        missing = [
            w
            for w in words
            if w not in self.words
            and w.rstrip("s") not in self.words
            and not self._near(w)
            and not self._typed_as(w)
        ]
        return len(missing) <= max(0, len(words) // 4)

    def _near(self, word: str) -> bool:
        """A word the source spells a little differently ("Analytics" / "Analytical")."""
        if len(word) < 5 or word.startswith("month"):
            return False  # a month is that month: March is not near December
        stem = word[:5]
        return any(w.startswith(stem) for w in self.words)

    def _typed_as(self, word: str) -> bool:
        """A tool by its proper name, typed another way: "Node.js" for "node", "Next.js"
        for "next" (2026-11-09: the certificate's line was dropped for them)."""
        from offline_analyzer.builder import tidy

        return any(
            all(part in self.words for part in typed.replace(".", " ").split())
            or typed in self.words
            for typed in tidy.spellings(word)
        )

    def written_from(self, value: str) -> bool:
        """A text written from the facts (a summary): no number, and no name (a word
        with a capital inside a sentence), the sources do not have."""
        if not _numbers(value) <= self.numbers:
            return False
        if self._translated(value):
            return True
        for amount in _AMOUNT.finditer(value):
            if _tight(_norm(amount.group(0))) not in self.normal:
                return False  # "$2M", "40%", "10 years": an amount said, not given
        for sentence in re.split(r"(?<=[.!?])\s+", value):
            words = re.findall(r"[^\W\d_][\w'&.-]*", sentence)
            for said in words[1:]:
                word = said.removesuffix("'s").rstrip("'")  # "Nexa Labs' goals"
                if (
                    word[:1].isupper()
                    and word.casefold().strip(".") not in self.words
                    and len(word) > 2
                    and word.casefold().rstrip("s") not in self.words
                    and not self._near(word.casefold())
                    and not self._typed_as(word)
                ):
                    return False
        return True


#: An amount: a currency, a percentage, a unit or a number of years.
_AMOUNT = re.compile(
    r"[$\u20ac\u00a3]\s?\d[\d,.]*\s?(?:[kmb]n?|million|billion)?\b"
    r"|\d[\d,.]*\s?(?:%|[kKmMbB]\b|million|billion|years?|months?)",
    re.IGNORECASE,
)


def _tight(text: str) -> str:
    """ "2021 - present" and "2021-present" alike."""
    return re.sub(r"\s*([-/])\s*", r"\1", text)


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{6,}\d)(?!\w)")
_LINK = re.compile(r"\b(?:https?://\S+|www\.\S+|(?:linkedin|github)\.com/\S+)", re.IGNORECASE)


@dataclass
class Checked:
    values: dict[str, Any]
    #: "field: value" for each value taken out because the sources do not have it.
    dropped: list[str] = field(default_factory=list)


def checked(values: dict[str, Any], fields: list[Field], sources: Sources) -> Checked:
    """Only the values the sources hold (and texts written only from them)."""
    kept: dict[str, Any] = {}
    dropped: list[str] = []

    def keep(name: str, value: Any, write: bool = False) -> Any:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            value = str(value)
        if not isinstance(value, str):
            return None
        value = value.strip()
        if not value or value.casefold() in ("null", "none", "n/a", "not given", "unknown", "-"):
            return None
        if PLACEHOLDER.search(value) or re.fullmatch(r"\[[^\]]*\]", value):
            return None
        ok = sources.written_from(value) if write else sources.has(value)
        if not ok:
            dropped.append(f"{name}: {value[:60]}")
            return None
        return as_written(value, sources.text)

    for item in fields:
        raw = values.get(item.name)
        if item.simple_list:
            items = raw if isinstance(raw, list) else ([raw] if isinstance(raw, str) else [])
            # A list the model writes (a proposal's objectives) or copies (skills).
            good = [v for v in (keep(item.name, i, write=item.write) for i in items) if v]
            kept[item.name] = list(dict.fromkeys(good))
        elif item.group:
            entries = raw if isinstance(raw, list) else []
            rows = []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                row: dict[str, Any] = {}
                for sub in item.subfields:
                    value = entry.get(sub)
                    name = f"{item.name}.{sub}"
                    if sub in item.list_subfields:
                        listed = (
                            value
                            if isinstance(value, list)
                            else ([value] if isinstance(value, str) else [])
                        )
                        row[sub] = [v for v in (keep(name, i, write=True) for i in listed) if v]
                    else:
                        row[sub] = keep(name, value, write=_is_written(sub))
                scalars = [s for s in item.subfields if s not in item.list_subfields]
                named = any(row.get(s) for s in scalars) if scalars else True
                # An entry whose name, place and dates were all invented is invented whole.
                if named and any(v for v in row.values()):
                    rows.append(row)
            kept[item.name] = rows
        else:
            kept[item.name] = keep(item.name, raw, write=item.write)
    _found_by_pattern(kept, fields, sources)
    return Checked(kept, dropped)


def _is_written(sub: str) -> bool:
    """An entry's free text (a degree's details, a description) may be shortened in
    the model's words; the facts in it must still be there."""
    return sub in ("details", "description", "text", "summary", "notes")


def _found_by_pattern(values: dict[str, Any], fields: list[Field], sources: Sources) -> None:
    """Emails, phones, links the model left empty, when the sources have exactly one."""
    names = {f.name for f in fields if not f.group}
    for key, pattern in (("email", _EMAIL), ("phone", _PHONE), ("links", _LINK)):
        if key not in names or values.get(key):
            continue
        found = list(
            dict.fromkeys(m.group(0).strip(" .,;") for m in pattern.finditer(sources.text))
        )
        if key == "phone":
            found = [
                f
                for f in found
                if len(re.sub(r"\D", "", f)) >= 7 and not re.fullmatch(r"\d{4}\s*-\s*\d{4}", f)
            ]
        if len(found) == 1:
            values[key] = found[0]


# --- putting the values in ------------------------------------------------------------------


def _put(text: str, values: dict[str, str]) -> str:
    def swap(match: re.Match[str]) -> str:
        value = values.get(match.group(1))
        return match.group(0) if value is None else value

    return PLACEHOLDER.sub(swap, text)


def filled(template: DocState, values: dict[str, Any], *, template_name: str = "") -> DocState:
    """A document made from `template` with `values` put in. Fields left without a value
    keep their placeholder (not drawn) and are listed in `fill.missing`."""
    fields = fields_of(template)
    document = template.model_copy(deep=True)
    document.role = "document"
    scalars = {f.name: values.get(f.name) for f in fields if not f.group and values.get(f.name)}
    missing = [f.name for f in fields if not f.group and not values.get(f.name)]
    groups = {f.name: f for f in fields if f.group}
    for section in document.sections:
        group = section.repeat
        if not group or group not in groups:
            continue
        given = values.get(group) or []
        if not given:
            missing.append(group)
            continue
        if section.kind == "list":
            pattern = section.items or ["{{" + group + "}}"]
            section.items = [_put(p, {group: str(v)}) for v in given for p in pattern]
        elif section.kind == "entries" and section.entries:
            prototype = section.entries[0]
            section.entries = [
                _entry(prototype, group, row, groups[group])
                for row in given
                if isinstance(row, dict)
            ]
        elif section.kind == "table" and section.table is not None and section.table.rows:
            prototype_row = section.table.rows[0]
            section.table.rows = [
                [
                    _put(cell, {f"{group}.{k}": str(v) for k, v in row.items() if v})
                    for cell in prototype_row
                ]
                for row in given
                if isinstance(row, dict)
            ]
        section.repeat = None
    _invoice_sums(document, values, scalars)
    missing = [m for m in missing if m not in scalars]
    given = {k: str(v) for k, v in scalars.items()}
    for owner, name, index in list(walk_texts(document)):
        set_text(owner, name, index, _put(get_text(owner, name, index), given))
    document.fill = FillInfo(
        template=template_name or template.name, missing=list(dict.fromkeys(missing))
    )
    document.name = _name_for(document, template, scalars)
    return document


def _entry(prototype: Entry, group: str, row: dict[str, Any], spec: Field) -> Entry:
    values = {f"{group}.{k}": str(v) for k, v in row.items() if v and not isinstance(v, list)}
    entry = Entry(
        title=_put(prototype.title, values),
        org=_put(prototype.org, values),
        location=_put(prototype.location, values),
        dates=_put(prototype.dates, values),
        text=_put(prototype.text, values),
    )
    bullets: list[str] = []
    for bullet in prototype.bullets:
        names = [m.group(1) for m in PLACEHOLDER.finditer(bullet)]
        listed = [
            n
            for n in names
            if n.startswith(f"{group}.") and n.split(".", 1)[1] in spec.list_subfields
        ]
        if listed:
            sub = listed[0].split(".", 1)[1]
            for item in row.get(sub) or []:
                bullets.append(bullet.replace("{{" + listed[0] + "}}", str(item)))
        else:
            bullets.append(_put(bullet, values))
    entry.bullets = bullets
    return entry


def _money(text: str | None) -> Decimal | None:
    if not text:
        return None
    found = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(text))
    if not found:
        return None
    try:
        return Decimal(found.group(0).replace(",", ""))
    except InvalidOperation:
        return None


def _invoice_sums(document: DocState, values: dict[str, Any], scalars: dict[str, Any]) -> None:
    """An invoice's line amounts and its totals, worked out when the prices are given
    and the amounts are not: arithmetic, not invention."""
    if document.doc_type != "invoice":
        return
    rows = values.get("items") or []
    amounts: list[Decimal] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        amount = _money(row.get("amount"))
        if amount is None:
            quantity, price = _money(row.get("quantity")), _money(row.get("unit_price"))
            if quantity is not None and price is not None:
                amount = quantity * price
                row["amount"] = _like(row.get("unit_price"), amount)
        if amount is not None:
            amounts.append(amount)
    if amounts and len(amounts) == len(rows):
        total = sum(amounts, Decimal(0))
        example = next(
            (r.get("unit_price") for r in rows if isinstance(r, dict) and r.get("unit_price")), None
        )
        scalars.setdefault("subtotal", _like(example, total))
        rate = _percent(values.get("tax"))
        if rate is not None:
            # "11% tax": the tax worked out, the total with it (the night run, 2026-11-09:
            # the invoice said "11%" and left the total empty).
            tax = (total * rate / 100).quantize(Decimal("0.01"))
            scalars["tax"] = f"{_like(example, tax)} ({rate.normalize():f}%)"
            if not values.get("total"):
                scalars["total"] = _like(example, total + tax)
        elif not values.get("tax") and not values.get("total"):
            scalars.setdefault("total", _like(example, total))
    for section in document.sections:
        if section.kind == "table" and section.table is not None and section.id == "items":
            for row_cells, row in zip(section.table.rows, rows, strict=False):
                if isinstance(row, dict) and row.get("amount"):
                    row_cells[:] = [
                        c.replace("{{items.amount}}", str(row["amount"])) for c in row_cells
                    ]


def _percent(text: Any) -> Decimal | None:
    """The rate in "11%", «11٪»; None when it is not a share."""
    found = re.search(r"(\d+(?:\.\d+)?)\s*[%٪]", str(text or ""))
    if not found:
        return None
    try:
        return Decimal(found.group(1))
    except InvalidOperation:
        return None


def _like(example: str | None, amount: Decimal) -> str:
    """`amount` written like the prices are ("$1,200.00", "1200 USD")."""
    text = f"{amount:,.2f}" if amount != amount.to_integral() else f"{int(amount):,}"
    if not example:
        return text
    before = re.match(r"^\s*([^\d\s-]+)\s*", str(example))
    after = re.search(r"\d\s*([^\d\s.,]+)\s*$", str(example))
    if before:
        return f"{before.group(1)}{text}"
    if after:
        return f"{text} {after.group(1)}"
    return text


def _name_for(document: DocState, template: DocState, scalars: dict[str, Any]) -> str:
    """ "CV - Lina Haddad", "Invoice - INV-104", "مقترح مشروع - …": the kind, in the
    document's language, then who or which it is."""
    kind = re.sub(
        r"\s*\(.*\)$", "", template.name or document.doc_type.replace("_", " ").capitalize()
    )
    kind = re.sub(r"\s+template$", "", kind, flags=re.IGNORECASE)  # a document, not a template
    if document.language == "ar":
        from offline_analyzer.builder.arabic import WORDS

        kind = WORDS.get(kind, kind)
    for key in ("full_name", "invoice_number", "recipient_name", "meeting_title", "project_title",
                "report_title", "subject", "student_name", "client_name"):  # fmt: skip
        value = str(scalars.get(key) or "").strip()
        if value and value.casefold() != kind.casefold():
            return _kind_and(kind, value)
    title = document.header.title
    if title and not PLACEHOLDER.search(title) and title.casefold() != kind.casefold():
        return _kind_and(kind, title)
    return kind


def _kind_and(kind: str, what: str) -> str:
    """ "Invoice - INV-104" -- but a title that starts with the kind is not given it twice:
    «محضر اجتماع - محضر اجتماع تقديم مشروع …» (2026-11-10)."""
    if what.casefold().startswith(kind.casefold()):
        return what[:80]
    return f"{kind} - {what}"[:80]


def _script(text: str) -> str | None:
    """ "ar" or "latin" -- what most of `text`'s letters are; None for too few letters."""
    arabic = len(re.findall(r"[\u0600-\u06ff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if arabic + latin < 3:
        return None
    return "ar" if arabic > latin else "latin"
