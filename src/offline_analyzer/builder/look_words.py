# ruff: noqa: RUF001, RUF002  (Arabic words, on purpose)

"""Arabic requests about a document's look, said again in the English the rules read
(Ali, 2026-11-06: "i want to be able to edit template and document styling by
prompts"): «اجعل العناوين سوداء» -> "headings black", «وسّط العنوان» -> "center the
title", «الخط Arial حجم 12» -> "font Arial, font size 12".

One grammar for the look: the builder's rules (rules.py) read the English, and so does
the look of a Word file the builder did not make (services/house_style.look_of).
Only the look is said again -- fonts, sizes, colours, alignment, spacing, margins, bold,
the page -- so a request about the content gives "" and is read as it was."""

from __future__ import annotations

import re

_ARABIC = re.compile(r"[؀-ۿ]")


def plain(text: str) -> str:
    """Arabic letters as one spelling: no short vowels or tatweel, one alef, ة as ه,
    ى as ي."""
    text = re.sub(r"[ً-ْٰـ]", "", text)
    text = re.sub(r"[أإآ]", "ا", text)
    return text.replace("ة", "ه").replace("ى", "ي")


def _w(*words: str) -> str:
    """Any of `words`, with the article or a joined preposition before it."""
    return r"(?<!\w)(?:و|ف)?(?:ب|ل|ك)?(?:ال)?(?:" + "|".join(words) + r")(?!\w)"


#: Colours, both genders ("أسود", "سوداء"), darker and lighter ones first.
_COLOURS: tuple[tuple[str, str], ...] = (
    ("dark red", _w("احمر", "حمراء") + r"\s+" + _w("داكن", "داكنه", "غامق", "غامقه")),
    ("dark blue", _w("ازرق", "زرقاء") + r"\s+" + _w("داكن", "داكنه", "غامق", "غامقه")),
    (
        "light blue",
        _w("ازرق", "زرقاء") + r"\s+" + _w("فاتح", "فاتحه") + "|" + _w("سماوي", "سماويه"),
    ),
    ("dark green", _w("اخضر", "خضراء") + r"\s+" + _w("داكن", "داكنه", "غامق", "غامقه")),
    ("light grey", _w("رمادي", "رماديه") + r"\s+" + _w("فاتح", "فاتحه")),
    ("dark grey", _w("رمادي", "رماديه") + r"\s+" + _w("داكن", "داكنه", "غامق", "غامقه")),
    ("black", _w("اسود", "سوداء", "سود")),
    ("white", _w("ابيض", "بيضاء")),
    ("red", _w("احمر", "حمراء")),
    ("navy", _w("كحلي", "كحليه", "كحليا")),
    ("blue", _w("ازرق", "زرقاء")),
    ("green", _w("اخضر", "خضراء")),
    ("grey", _w("رمادي", "رماديه", "رماديا")),
    ("orange", _w("برتقالي", "برتقاليه", "برتقاليا")),
    ("yellow", _w("اصفر", "صفراء")),
    ("purple", _w("بنفسجي", "بنفسجيه", "ارجواني", "ارجوانيه")),
    ("pink", _w("وردي", "ورديه", "ورديا", "زهري", "زهريه")),
    ("brown", _w("بني", "بنيه", "بنيا")),
    ("gold", _w("ذهبي", "ذهبيه", "ذهبيا")),
)
#: The part a colour, size or alignment is for.
_TABLE_HEADER = re.compile(
    _w("راس", "رؤوس", "روس") + r"\s+" + _w("الجدول", "جدول", "الجداول")
    + "|" + _w("عناوين") + r"\s+" + _w("الجدول", "الجداول")
    + "|" + _w("الجدول", "جدول", "الجداول")
)  # fmt: skip
_HEADINGS = re.compile(
    _w("عناوين", "العناوين", "عنوانين") + "|" + _w("عنوان") + r"\s+" + _w("فرعي", "فرعيه")
)
_TITLE = re.compile(_w("عنوان", "العنوان") + r"(?:\s+" + _w("رئيسي", "الرئيسي") + ")?")
_TEXT = re.compile(_w("نص", "نصوص", "كتابه", "متن", "كلام", "فقرات", "فقره", "محتوي"))
#: Fonts by their Arabic names, and the ones a request names in Latin letters.
_FONT_NAMES = (
    ("Times New Roman", r"تايمز(?:\s+نيو)?(?:\s+رومان)?"),
    ("Traditional Arabic", r"(?:ال)?عربي(?:ه)?\s+(?:ال)?تقليدي(?:ه)?|تراديشنال\s+ارابيك"),
    ("Simplified Arabic", r"(?:ال)?عربي(?:ه)?\s+(?:ال)?مبسط(?:ه)?|سمبليفايد\s+ارابيك"),
    ("Sakkal Majalla", r"(?:سكال\s+)?مجلي|مجله"),
    ("Arial", r"اريال|ايريال|ارييل"),
    ("Calibri", r"كاليبري|كاليبرى"),
    ("Tahoma", r"تاهوما"),
    ("Georgia", r"جورجيا"),
    ("Cambria", r"كامبريا"),
    ("Verdana", r"فيردانا"),
    ("Dubai", r"دبي"),
)
_LATIN_FONTS = (
    "Times New Roman", "Traditional Arabic", "Simplified Arabic", "Sakkal Majalla",
    "Arabic Typesetting", "Segoe UI", "Book Antiqua", "Arial", "Calibri", "Cambria",
    "Georgia", "Tahoma", "Verdana", "Garamond", "Dubai",
)  # fmt: skip
_FONT_WORD = re.compile(_w("خط", "الخط", "خطوط", "فونت"))
_NUMBER = r"(\d{1,2}(?:[.,]\d)?)"
_SIZE = re.compile(
    r"(?:" + _w("حجم", "مقاس") + r"(?:\s+" + _w("خط", "الخط") + r")?|" + _w("بحجم", "بمقاس")
    + r")\s*" + _NUMBER + r"|" + _NUMBER + r"\s*(?:" + _w("نقطه", "نقاط", "بوينت") + r"|pt)"
)  # fmt: skip
_BIGGER = re.compile(_w("كبر", "اكبر", "تكبير", "كبير", "كبيره", "زد", "زياده", "ضخم"))
_SMALLER = re.compile(_w("صغر", "اصغر", "تصغير", "صغير", "صغيره", "قلل", "انقص", "نقص"))
_CENTER = re.compile(_w("وسط", "توسيط", "الوسط", "المنتصف", "منتصف", "وسطه", "متوسط"))
_RIGHT = re.compile(_w("يمين", "اليمين", "يمينه"))
#: "بالنص": in the middle (Levantine), of a title or headings -- not "the text".
_MIDDLE = re.compile(r"(?<!\w)بال?نص(?!\w)")
_LEFT = re.compile(_w("يسار", "اليسار", "يساره", "شمال"))
_JUSTIFY = re.compile(
    _w("ضبط", "مضبوط", "مضبوطه", "مضبوطا", "ساوي", "متساوي", "متساويه")
    + "|" + r"محاذاه\s+كامله|" + _w("justify")
)  # fmt: skip
_LINES = re.compile(_w("اسطر", "الاسطر", "سطور", "السطور", "سطر", "السطر"))
_SPACING = re.compile(_w("تباعد", "مسافه", "مسافات", "المسافه", "المسافات", "فراغ", "فراغات"))
_MORE = re.compile(_w("اكبر", "اوسع", "اكثر", "زد", "وسع", "زياده", "واسع", "واسعه"))
_LESS = re.compile(_w("اقل", "اضيق", "قلل", "ضيق", "ضيقه", "اصغر", "صغر"))
_MARGINS = re.compile(_w("هوامش", "هامش", "حواف", "حافه"))
_NARROW = re.compile(_w("ضيقه", "ضيق", "صغيره", "اضيق", "اقل"))
_WIDE = re.compile(_w("عريضه", "عريض", "واسعه", "واسع", "كبيره", "اوسع", "اكبر"))
_NORMAL = re.compile(_w("عاديه", "عادي", "طبيعيه", "طبيعي", "افتراضيه"))
_CM = re.compile(_NUMBER + r"\s*(?:" + _w("سم", "سنتيمتر", "سنتمتر", "سانتي", "سنتي") + r"|cm)")
_BOLD = re.compile(
    _w("عريض", "عريضه", "عريضا", "بولد", "سميك", "سميكه", "سميكا", "داكن", "غامق", "غامقه", "غامقا")
)
#: "dark" is bold only said of the font («خط غامق»); «الشاشة غامقة» is the theme.
_DARK_ONLY = re.compile(_w("داكن", "داكنه", "غامق", "غامقه"))
#: The app, not a document: «خلّي الشاشة غامقة», «الوضع الليلي».
_THE_APP = re.compile(
    _w(
        "شاشه",
        "الشاشه",
        "تطبيق",
        "التطبيق",
        "برنامج",
        "البرنامج",
        "واجهه",
        "الواجهه",
        "ثيم",
        "الثيم",
        "وضع",
        "الوضع",
        r"مظهر\s+التطبيق",
    )
)
_NOT_BOLD = re.compile(
    r"(?<!\w)(?:بدون|بلا|من\s+غير|غير|ليس|ليست|مش)\s+(?:(?:ب)?(?:ال)?خط\s+)?" + _BOLD.pattern
)
_ITALIC = re.compile(_w("مائل", "مائله", "مائلا", "مايل", "مايله", "مايلا"))
_A4 = re.compile(r"\b[aA]4\b")
_LETTER = re.compile(r"\b(?:letter|Letter)\b|" + _w("ليتر", "ليتير"))
#: Words that ask for the content changed, not only the look.
_CONTENT = re.compile(
    _w("اضف", "اضافه", "احذف", "حذف", "امسح", "شيل", "اكتب", "اعد", "ترجم", "لخص")
)


#: A section named: «قسم الشروط», «القسم الثاني», «فقرة الأهداف».
_SECTION_WORD = re.compile(r"(?<!\w)(?:و|ف)?(?:ب|ل|ك|في\s+)?(?:ال)?(?:قسم|فقره|جزء)(?!\w)")
_ORDINALS_AR = {
    "الاول": "first", "الثاني": "second", "الثالث": "third", "الرابع": "fourth",
    "الخامس": "fifth", "السادس": "sixth", "السابع": "seventh", "الثامن": "eighth",
    "التاسع": "ninth", "العاشر": "tenth", "الاخير": "last",
}  # fmt: skip
#: Words that end a section's name: what is asked of it, and the little words between.
_NAME_ENDS = re.compile(
    r"^(?:ب|ل|في|الى|على|من|و|ان|يكون|تكون|اجعل|اجعله|اجعلها|خلي|خليه|خليها|بحيث|لون|باللون"
    r"|بلون|بخط|خط|الخط|حجم|بحجم|عريض\w*|غامق\w*|مائل\w*|سميك\w*|اكبر|اصغر|كبير\w*|صغير\w*)$"
)


def _section_of(clause: str) -> str | None:
    """The section a clause names, in the rules' English: "the الشروط section", "the
    second section"; None when it names none."""
    found = _SECTION_WORD.search(clause)
    if found is None or _CONTENT.search(clause[: found.start()]):
        return None  # «أضف قسم المهارات»: a section to add, not one to style
    words = clause[found.end() :].split()
    if words and words[0] in _ORDINALS_AR:
        return f"the {_ORDINALS_AR[words[0]]} section"
    name: list[str] = []
    for word in words[:4]:
        if _NAME_ENDS.match(word) or any(re.search(p, word) for _, p in _COLOURS):
            break
        name.append(word)
    return f"the {' '.join(name)} section" if name else None


def has_arabic(text: str) -> bool:
    return _ARABIC.search(text) is not None


def in_english(request: str) -> str:
    """The look `request` asks for, in the rules' English ("headings black, center the
    title"); "" when it asks nothing of the look, or is not Arabic."""
    if not has_arabic(request):
        return ""
    text = plain(request)
    said: list[str] = []
    # Each clause on its own: «العناوين سوداء والنص رمادي» is two colours.
    for clause in re.split(
        r"[,،؛;\n]|(?<!\d)\.|\.(?!\d)|\s+و(?=(?:ال)?(?:نص|عناوين|عنوان|خط|هوامش|جدول|راس|تباعد|حجم)\w*)"
        r"|\s+و(?=(?:اضف|احذف|امسح|اكتب|شيل|ترجم)(?!\w))",
        text,
    ):
        said.extend(_clause(clause.strip()))
    return ", ".join(dict.fromkeys(said))


def _without_name(rest: str) -> str:
    """What a clause asks of a section, its name taken off: «الشروط عريضا» -> «عريضا»."""
    words = rest.split()
    if words and words[0] in _ORDINALS_AR:
        return " ".join(words[1:])
    for n, word in enumerate(words[:4]):
        if _NAME_ENDS.match(word) or any(re.search(p, word) for _, p in _COLOURS):
            return " ".join(words[n:])
    return " ".join(words[4:])


def _part(clause: str, default: str = "text") -> str:
    """Which part a clause is about: the table's header, the headings, the title or the
    text."""
    if _TABLE_HEADER.search(clause):
        return "table header"
    if _HEADINGS.search(clause):
        return "headings"
    if _TITLE.search(clause):
        return "title"
    if _TEXT.search(clause) or _FONT_WORD.search(clause):
        return "text"
    return default


def asks_content(request: str) -> bool:
    """Whether an Arabic request also asks for words added, removed or written."""
    return _CONTENT.search(plain(request)) is not None


def _clause(clause: str, *, in_section: bool = False) -> list[str]:
    if not clause or _THE_APP.search(clause):
        return []
    section = _section_of(clause)
    if section is not None:
        # «اجعل قسم الشروط عريضا»: that section's text, said as the rules read it.
        named = _SECTION_WORD.split(clause, maxsplit=1)
        rest = named[1] if len(named) > 1 else clause
        asked = _clause(_without_name(rest), in_section=True)
        return [f"{phrase} in {section}" for phrase in asked if phrase]
    said: list[str] = []
    part = _part(clause)
    # A colour: «العناوين سوداء», «لون النص رمادي», «رأس الجدول رمادي فاتح».
    rest = clause
    for name, pattern in _COLOURS:
        if re.search(pattern, rest):
            # A colour said alone is the headings'; said of a section, its text.
            target = _part(clause, default="text" if in_section else "headings")
            said.append(f"{target} {name}" if target != "text" else f"text color {name}")
            rest = re.sub(pattern, " ", rest)
            break
    # A font: «الخط Arial», «بخط تايمز نيو رومان», «استخدم خط العربي التقليدي».
    family = next((f for f in _LATIN_FONTS if f.casefold() in clause.casefold()), None)
    if family is None and _FONT_WORD.search(clause):
        family = next((f for f, p in _FONT_NAMES if re.search(p, clause)), None)
    if family is not None:
        said.append(f"{'headings ' if part == 'headings' else ''}font {family}")
    # A size: «حجم 12», «بحجم 14 للعناوين», «12 نقطة».
    if size := _SIZE.search(clause):
        number = (size.group(1) or size.group(2)).replace(",", ".")
        said.append(f"{part if part != 'text' else 'font'} size {number}")
    elif family is None or _BIGGER.search(clause) or _SMALLER.search(clause):
        spacing = _SPACING.search(clause) or _MARGINS.search(clause)
        if (
            not spacing
            and _BIGGER.search(clause)
            and (part != "text" or _FONT_WORD.search(clause) or _TEXT.search(clause))
        ):
            said.append(f"bigger {part}")
        elif (
            not spacing
            and _SMALLER.search(clause)
            and (part != "text" or _FONT_WORD.search(clause) or _TEXT.search(clause))
        ):
            said.append(f"smaller {part}")
    # Alignment: «وسط العنوان», «النص مضبوط», «العناوين على اليمين».
    if not _MARGINS.search(clause):
        middle = part in ("title", "headings") and _MIDDLE.search(clause)
        aligned = (("center", _CENTER), ("justify", _JUSTIFY), ("right", _RIGHT), ("left", _LEFT))
        for align, found in aligned:
            if found.search(clause) or (middle and align == "center"):
                said.append(
                    f"{align} the {part}"
                    if align in ("center", "justify")
                    else f"align the {part} {align}"
                )
                break
    # Line spacing: «تباعد الأسطر 1.5», «مسافات أكبر بين السطور».
    if _SPACING.search(clause) and not _MARGINS.search(clause):
        number = re.search(r"(?<![\d.])(\d(?:[.,]\d{1,2})?)(?![\d.])", clause)
        if number and _LINES.search(clause):
            said.append(f"line spacing {number.group(1).replace(',', '.')}")
        elif _MORE.search(clause):
            said.append("more spacing")
        elif _LESS.search(clause):
            said.append("tighter spacing")
    # Margins: «هوامش ضيقة», «الهوامش 2 سم».
    if _MARGINS.search(clause):
        if cm := _CM.search(clause):
            said.append(f"margins {cm.group(1).replace(',', '.')} cm")
        elif _NARROW.search(clause):
            said.append("narrow margins")
        elif _WIDE.search(clause):
            said.append("wide margins")
        elif _NORMAL.search(clause):
            said.append("normal margins")
    # Bold and italic: «العناوين بخط عريض», «النص بدون خط عريض», «العنوان مائل».
    if _NOT_BOLD.search(clause):
        said.append(f"{part} not bold")
    elif (
        _BOLD.search(rest)
        and not _MARGINS.search(clause)
        and not any(re.search(p, clause) for _, p in _COLOURS[:6])
        and not (
            _DARK_ONLY.search(rest)
            and not _FONT_WORD.search(clause)
            and not _BOLD.search(_DARK_ONLY.sub(" ", rest))
        )
    ):
        said.append(f"bold {part}")
    if _ITALIC.search(clause):
        said.append(f"italic {part}")
    # The page: «ورق A4», «مقاس Letter».
    if _A4.search(clause):
        said.append("A4 page")
    elif _LETTER.search(clause) and not family:
        said.append("letter size page")
    return said


#: A new look asked for in general words, no colour or font named: "give this a new style",
#: "different colors and new styling", "another look", «ستايل جديد», «ألوان مختلفة».
NEW_LOOK = re.compile(
    r"\b(?:new|different|another|other|fresh|nicer|better|modern|more\s+modern)\s+"
    r"(?:style|styling|look|design|colou?rs?|colou?r\s+scheme|theme|layout|format(?:ting)?)\b"
    r"|\b(?:redesign|re-design)\b"
    r"|\bchange\s+(?:the\s+|its\s+)?(?:style|styling|look|design|colou?rs?|theme)\b(?!\s+(?:to|into)\b)"
    r"|(?<!\w)(?:ستايل|تصميم|شكل|ألوان|الوان)\s+(?:جديد|جديدة|مختلف|مختلفة|آخر|ثاني)(?!\w)"
    # "make it prettier", «خليه أحلى شكلاً», «غيّر الألوان» (the night run, 2026-11-09: the
    # model re-applied the same colour -- nothing changed).
    r"|\b(?:make\s+it\s+|look\s+)?(?:prettier|nicer|more\s+beautiful|better[- ]looking)\b"
    r"|(?<!\w)(?:أحلى|احلى|أجمل|اجمل)\s+(?:شكلا|شكلاً|شكل|بالشكل)(?!\w)"
    r"|(?<!\w)(?:خليه|خليها|اجعله|اجعلها)\s+(?:أحلى|احلى|أجمل|اجمل)(?!\w)"
    r"|(?<!\w)(?:غير|غيّر|بدل|بدّل)\s+(?:ال)?(?:ألوان|الوان|ستايل|تصميم)(?!\s+(?:إلى|الى|ل)\b)(?!\w)",
    re.IGNORECASE,
)
