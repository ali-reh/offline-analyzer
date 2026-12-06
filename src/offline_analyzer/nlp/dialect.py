"""Questions typed in spoken Arabic, written in standard Arabic for the search and the
answer.

Most of Ali's questions are Levantine: «قديش كلّف الحكم عبد الله باشا؟», «مين أسّس
الاتحاد اللبناني وإيمتى؟». The books are in standard Arabic, and qwen3:8b read the
question words as words of the subject: it answered «القديش كان شخصية بارزة في التاريخ
المصري» and said not found to 8 questions whose answer was in the passages it had
(the history benchmark, 2026-11-11). The spoken words are put in their standard form,
word for word -- the question words, the relative «يلي», a few verbs and particles --
and nothing else is touched: the model still sees the question as typed beside it.
"""

from __future__ import annotations

import re

#: Spoken word -> standard word. Whole words only, after an optional و / ف (and ب / ل
#: where the spoken form takes them: «بقديش», «لمين»).
_WORDS: dict[str, str] = {
    # how much / how many
    "قديش": "كم",
    "قدّيش": "كم",
    "قديه": "كم",
    "اديش": "كم",
    "أديش": "كم",
    "إديش": "كم",
    "قداش": "كم",
    "كام": "كم",
    # who
    "مين": "من",
    "مينو": "من",
    # not «منو»: «رجع منو» is "from it" as often as "who"
    # when
    "إيمتى": "متى",
    "ايمتى": "متى",
    "إيمتا": "متى",
    "ايمتا": "متى",
    "إمتى": "متى",
    "امتى": "متى",
    "أمتى": "متى",
    "إمتا": "متى",
    "امتا": "متى",
    # where
    "وين": "أين",
    "فين": "أين",
    "منين": "من أين",
    "لوين": "إلى أين",
    # what
    "شو": "ما",
    "شنو": "ما",
    "إيش": "ما",
    "ايش": "ما",
    "إيه": "ما",
    "ايه": "ما",
    # why / how
    "ليش": "لماذا",
    "ليه": "لماذا",
    "إزاي": "كيف",
    "ازاي": "كيف",
    "كيفاش": "كيف",
    # which / that
    "يلي": "الذي",
    "يللي": "الذي",
    "اللي": "الذي",
    "إللي": "الذي",
    "الّي": "الذي",
    "اللّي": "الذي",
    # this, so, now
    "هيدا": "هذا",
    "هيدي": "هذه",
    "هاد": "هذا",
    "هادا": "هذا",
    "هادي": "هذه",
    "هيك": "هكذا",
    "هلق": "الآن",
    "هلأ": "الآن",
    "هلّق": "الآن",
    # until, second, money
    "لحد": "حتى",
    "لحدّ": "حتى",
    "تاني": "ثاني",
    "تانية": "ثانية",
    "التاني": "الثاني",
    "التانية": "الثانية",
    "مصاري": "أموال",
    # verbs as Ali types them
    "انولد": "ولد",
    "انقتل": "قتل",
    "انذكر": "ذكر",
    "انذكرت": "ذكرت",
    "انكلف": "كلف",
    "انكلّف": "كلف",
    "انعلنت": "أعلنت",
    "انعلن": "أعلن",
    "انعمل": "عمل",
    "انبنى": "بني",
    "انبنت": "بنيت",
    "أخد": "أخذ",
    "اخد": "أخذ",
    "أخده": "أخذه",
    "اخده": "أخذه",
    "أخدوا": "أخذوا",
    "اخدوا": "أخذوا",
    "أخدت": "أخذت",
    "اخدت": "أخذت",
    "رتّبلي": "رتب لي",
    "رتبلي": "رتب لي",
    "قلّي": "قل لي",
    # not «قلي»: also "fry"
    "خبّرني": "أخبرني",
    "خبرني": "أخبرني",
    "عطيني": "أعطني",
    "اعطيني": "أعطني",
    "بدي": "أريد",
}

#: The words that also take ب / ل: «بقديش» (for how much), «لمين» (for whom).
_PREFIXED = ("قديش", "قدّيش", "اديش", "أديش", "كام", "مين", "مينو")

#: What a word is made of: letters, and the Arabic vowel marks -- not «؟» or «،», which
#: are in the Arabic block too.
_IN_WORD = "[\\w" + "".join(map(chr, range(0x064B, 0x0660))) + chr(0x0670) + "]"


def _either(words: tuple[str, ...] | list[str]) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_WORD = re.compile(
    f"(?<!{_IN_WORD})"
    f"(?P<pre>[وف]?(?:[بل](?=(?:{_either(_PREFIXED)})(?!{_IN_WORD})))?)"
    f"(?P<word>{_either(list(_WORDS))})"
    f"(?!{_IN_WORD})"
)


def standard_arabic(text: str) -> str:
    """`text` with the spoken Arabic words in it put in their standard form; text with
    none comes back as it was."""
    if not any(0x0600 <= ord(ch) <= 0x06FF for ch in text):
        return text
    return _WORD.sub(lambda m: m["pre"] + _WORDS[m["word"]], text)
