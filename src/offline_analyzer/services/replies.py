# ruff: noqa: E501
"""The chat's own words in the language the person writes in (Ali, 2026-11-09: "all must
be in Arabic" -- "Writing it now...", "Changing ...", "Done: Replaced ..." came back in
English to Arabic messages). The builder words its replies in English; their fixed parts
are put in Arabic here, what they quote kept as it is."""

from __future__ import annotations

import re

_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")


def is_arabic(text: str) -> bool:
    """Written mostly in Arabic letters."""
    return len(_ARABIC.findall(text)) > len(_LATIN.findall(text)) * 0.6


_FRAMES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"I could not make that change: (.*?)\.? Can you say it another way\?"),
        r"لم أستطع إجراء هذا التغيير: \1. هل تقولها بطريقة أخرى؟",
    ),
    (re.compile(r"^I did not do that: "), "لم أفعل ذلك: "),
    (re.compile(r"^It is already like that: "), "هو كذلك أصلًا: "),
    (re.compile(r"^Done: "), "تمّ: "),
    (re.compile(r"Undone: [“\"](.*?)[”\"]\."), r"تراجعت عن: «\1»."),
    (re.compile(r"Renamed '(.*?)' -> '(.*?)'"), r"غيّرت اسم «\1» إلى «\2»"),
    (re.compile(r"Replaced '(.*?)' with '(.*?)' \((\d+) places?\)"), r"استبدلت «\1» بـ«\2» (\3)"),
    (re.compile(r"Removed the section '(.*?)'"), r"حذفت قسم «\1»"),
    (re.compile(r"Line under the title '(.*?)' -> '(.*?)'"), r"السطر تحت الاسم: «\1» ← «\2»"),
    (re.compile(r"Title '(.*?)' -> '(.*?)'"), r"العنوان: «\1» ← «\2»"),
    (re.compile(r"Translated into Arabic \((\d+) parts?\)"), r"ترجمته إلى العربية (\1 أجزاء)"),
    (re.compile(r"Translated into English \((\d+) parts?\)"), r"ترجمته إلى الإنجليزية (\1 أجزاء)"),
    (re.compile(r"; and (\d+) more changes?"), r"؛ و\1 تغييرات أخرى"),
    (re.compile(r"It is (\d+) pages?\."), r"عدد الصفحات: \1."),
    (
        re.compile(
            r"(\d+) parts? could not be changed; say [“\"]what did you change\?[”\"] to see what was\."
        ),
        r"تعذّر تغيير \1 جزء؛ قل «شو غيّرت؟» لترى ما تغيّر.",
    ),
    (re.compile(r"Still missing: (.*?)\.(\s|$)"), r"ما زال ناقصًا: \1.\2"),
    (re.compile(r"^Nothing changed\.?$"), "لم يتغيّر شيء."),
    (re.compile(r"^Nothing to change\.?$"), "لا شيء لتغييره."),
    (re.compile(r"^Details: "), "التفاصيل: "),
    # The builder's change lines (the night run, 2026-11-09: "Done: Added the section ...").
    (re.compile(r"Added the section '(.*?)'"), r"أضفت قسم «\1»"),
    (re.compile(r"Removed the line '(.*?)'"), r"حذفت السطر «\1»"),
    (re.compile(r"Moved '(.*?)' (?:before|after|to) .*?(?=;|\.|$)"), r"نقلت «\1»"),
    (re.compile(r"Heading font (\S+) -> (\S+)"), r"خط العناوين: \1 ← \2"),
    (re.compile(r"Body font (\S+) -> (\S+)"), r"خط النص: \1 ← \2"),
    (re.compile(r"Font (\S+) -> (\S+) \(everywhere\)"), r"الخط في كل المستند: \1 ← \2"),
    (
        re.compile(r"Font size ([\d.]+) -> ([\d.]+) pt \(headings and title with it\)"),
        r"حجم الخط: \1 ← \2 نقطة (والعناوين معه)",
    ),
    (re.compile(r"Accent colour (\S+) -> (\S+)"), r"لون العناوين: \1 ← \2"),
    (re.compile(r"Text colour (\S+) -> (\S+)"), r"لون النص: \1 ← \2"),
    (re.compile(r"Title aligned (\w+)"), r"محاذاة العنوان: \1"),
    (re.compile(r"Text aligned (\w+)"), r"محاذاة النص: \1"),
    (re.compile(r"Columns (\d+) -> (\d+)"), r"الأعمدة: \1 ← \2"),
    (re.compile(r"Document name '(.*?)' -> '(.*?)'"), r"اسم المستند: «\1» ← «\2»"),
    # The Word formatting said (templates/word_format.describe).
    (re.compile(r"no page break after “(.*?)”"), r"أزلت فاصل الصفحات بعد «\1»"),
    (re.compile(r"page break after “(.*?)”"), r"فاصل صفحات بعد «\1»"),
    (re.compile(r"no page break before “(.*?)”"), r"أزلت فاصل الصفحات قبل «\1»"),
    (re.compile(r"“(.*?)” starts on a new page"), r"«\1» يبدأ في صفحة جديدة"),
    (re.compile(r"headings starts on a new page"), "كل قسم يبدأ في صفحة جديدة"),
    (re.compile(r"no page numbers"), "بلا أرقام صفحات"),
    (re.compile(r"page numbers at the bottom center"), "أرقام الصفحات في أسفل الوسط"),
    (re.compile(r"page numbers at the bottom right"), "أرقام الصفحات في أسفل اليمين"),
    (re.compile(r"page numbers at the bottom left"), "أرقام الصفحات في أسفل اليسار"),
    (re.compile(r"page numbers at the top (\w+)"), r"أرقام الصفحات في الأعلى (\1)"),
    (re.compile(r"\bheader: “(.*?)”"), r"الترويسة: «\1»"),
    (re.compile(r"\bfooter: “(.*?)”"), r"التذييل: «\1»"),
    (re.compile(r"\bheader text removed"), "أزلت نص الترويسة"),
    (re.compile(r"\bfooter text removed"), "أزلت نص التذييل"),
    (re.compile(r"headings: underline"), "خط تحت العناوين"),
    (re.compile(r"^Spacing: "), "التباعد: "),
    (re.compile(r"^Page: "), "الصفحة: "),
    (re.compile(r"^Nothing has been changed since it was made\."), "لم يتغيّر شيء منذ إنشائه."),
    (re.compile(r"^The changes so far, newest last:"), "التغييرات حتى الآن، الأحدث في الآخر:"),
    (
        re.compile(r"^Names, titles and places are already tidy\."),
        "الأسماء والعناوين والأماكن مرتّبة أصلًا.",
    ),
    (re.compile(r"^It is already a \.(\w+) file\."), r"هو ملف .\1 أصلًا."),
    (
        re.compile(r"^It is a \.(\w+) file now \(the same document\)\."),
        r"أصبح ملف .\1 الآن (المستند نفسه).",
    ),
    (
        re.compile(r"^I'm not sure what to change\. Say what should be different -- .*$"),
        "لم أفهم ما الذي تريد تغييره. قل لي ما الذي يجب أن يختلف: قسم، أو الصياغة، أو الخط، أو الطول.",
    ),
    (re.compile(r"; "), "؛ "),
]


#: "phone set to '+961 ...'", "Still missing: headline, location." -- the fields named in
#: Arabic.
_FIELD_SET = re.compile(r"\b([a-z][a-z ]*?) set to '(.*?)'")
#: "The phone already says '+961 ...'", "It already says 'CCE'" (5-after C2).
_ALREADY_SAYS = re.compile(r"\b(?:The ([a-z][a-z ]*?)|It) already says ['\"](.*?)['\"]\.?")
_STILL_MISSING = re.compile(r"Still (?:missing|empty): (.*?)\.(\s|$)")


def in_language(text: str, arabic: bool) -> str:
    """`text` (a builder reply) with its fixed English parts in Arabic, when `arabic`."""
    if not arabic or not text:
        return text
    from offline_analyzer.builder.arabic import field_in_arabic

    out = _FIELD_SET.sub(lambda m: f"«{field_in_arabic(m.group(1))}» أصبح «{m.group(2)}»", text)
    out = _ALREADY_SAYS.sub(
        lambda m: (
            f"«{field_in_arabic(m.group(1))}» فيه «{m.group(2)}» أصلًا."
            if m.group(1)
            else f"فيه «{m.group(2)}» أصلًا."
        ),
        out,
    )
    out = _STILL_MISSING.sub(
        lambda m: (
            "ما زال ناقصًا: "
            + "، ".join(field_in_arabic(f.strip()) for f in m.group(1).split(","))
            + "."
            + m.group(2)
        ),
        out,
    )
    for pattern, replacement in _FRAMES:
        out = pattern.sub(replacement, out)
    return out


#: The chat's own lines, by what they say.
LINES = {
    "writing": (
        "Writing it now. It shows beside the chat when it is ready -- then tell me what to "
        "change, as often as you like",
        "أكتبه الآن. سيظهر بجانب المحادثة عندما يجهز، ثم قل لي ما تريد تغييره متى شئت",
    ),
    "writing_from_documents": (
        "Writing it now, from what your documents say. It shows beside the chat when it "
        "is ready -- then tell me what to change.",
        "أكتبه الآن مما تقوله مستنداتك. سيظهر بجانب المحادثة عندما يجهز، ثم قل لي ما تريد تغييره.",
    ),
    "styles": (
        " (say “make it styled” or “use my house style” for another look).",
        " (قل «اجعله منسّقًا» أو «طبّق نمطي الخاص» لشكل آخر).",
    ),
    "writing_template": (
        "Writing it now in the {0} template. It shows beside the chat when it is ready "
        "-- then tell me what to change.",
        "أكتبه الآن بنموذج «{0}». سيظهر بجانب المحادثة عندما يجهز، ثم قل لي ما تريد تغييره.",
    ),
    "changing": ("Changing {0}: {1}", "أعدّل «{0}»: {1}"),
    "changing_look": ("Changing the look of {0}: {1}", "أغيّر شكل «{0}»: {1}"),
    "last_answer": ("Here is the last answer as {0}.", "هذا آخر جواب بصيغة {0}."),
}


#: The formats as an Arabic line names them ("a Word file" -> «ملف Word»; 5-after D2).
_FORMATS_AR = {
    "a PDF": "ملف PDF",
    "a Word file": "ملف Word",
    "a Markdown file": "ملف Markdown",
    "a text file": "ملف نصي",
    "a web page": "صفحة ويب",
    "an Excel file": "ملف Excel",
    "a CSV file": "ملف CSV",
    "a PowerPoint deck": "عرض PowerPoint",
}


def line(key: str, arabic: bool, *values: str) -> str:
    english, arabic_text = LINES[key]
    if arabic:
        return arabic_text.format(*(_FORMATS_AR.get(v, v) for v in values))
    return english.format(*values)
