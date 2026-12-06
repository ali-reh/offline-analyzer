# ruff: noqa: RUF001
"""The difference a question asked for, worked out when the answer gave both figures
and stopped there.

«قديش زاد عدد المدارس الرسمية ببيروت بين سنة 1886 وسنة 1914؟» was answered «زاد من 153
مدرسة في سنة 1886 إلى 359 مدرسة في سنة 1914» by qwen3:8b and by qwen3:14b, with
reasoning on and off (the history benchmark, 2026-11-11): right, and not what was asked.
The subtraction is done here and added as a line that says it is calculated.
"""

from __future__ import annotations

import re

#: "how much did it rise / fall", after nlp/dialect.py has put «قديش» as «كم».
_ASKED = re.compile(
    r"(?:^|\s)ب?كم\s+(?:زاد|ارتفع|نقص|انخفض|تراجع|هبط)"
    r"|\b(?:by\s+)?how\s+much\s+(?:did|has|have)\b.*\b(?:increase|grow|rise|risen|grown|fall|fallen|drop|dropped|decrease|decline)"
    r"|\bby\s+how\s+much\b",
    re.IGNORECASE | re.DOTALL,
)
_NUMBER = r"[0-9٠-٩]+(?:[,٬][0-9٠-٩]{3})*"
#: A figure that is a year says when, not how much.
_YEAR_WORD = r"(?:سنة|عام|السنة|العام|year|in)\s+$"
_FROM_TO = re.compile(
    rf"(?:(?<!\w)من|\bfrom)\s+(?P<a>{_NUMBER})(?P<mid>[^.\n]*?)(?:(?<!\w)[إا]لى|\bto)\s+(?P<b>{_NUMBER})",
    re.IGNORECASE,
)
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _value(written: str) -> int:
    return int(written.translate(_DIGITS).replace(",", "").replace("٬", ""))


def with_difference(question: str, reply: str, language: str | None) -> str:
    """`reply`, with the difference between its two figures added when `question` asked
    how much something rose or fell and `reply` says "from A to B" once and no more."""
    if not _ASKED.search(question):
        return reply
    pairs = [
        m
        for m in _FROM_TO.finditer(reply)
        if not re.search(_YEAR_WORD, reply[: m.start("a")][-12:] + " ", re.IGNORECASE)
        and not re.search(_YEAR_WORD, reply[: m.start("b")][-12:] + " ", re.IGNORECASE)
    ]
    if len(pairs) != 1:
        return reply
    first, second = _value(pairs[0]["a"]), _value(pairs[0]["b"])
    difference = abs(second - first)
    said = reply.translate(_DIGITS).replace(",", "").replace("٬", "")
    if difference == 0 or re.search(rf"(?<!\d){difference}(?!\d)", said):
        return reply
    high, low = max(first, second), min(first, second)
    if language == "ar":
        line = f"الفرق: {high:,} − {low:,} = {difference:,} (محسوب، غير مذكور نصًا في المستند)."
    else:
        line = (
            f"The difference: {high:,} − {low:,} = {difference:,} "
            "(calculated, not stated in the document)."
        )
    return reply.rstrip() + "\n\n" + line
