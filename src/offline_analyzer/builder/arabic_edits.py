"""Arabic edits said the way the builder's rules already read them in English (the night
run, 2026-11-09: «شيل أرقام الصفحات» added page numbers, «حط ترويسة فيها …», «خلي الصفحة
بالعرض», «زيد الهوامش», «غيّر العنوان إلى …» were not read at all). One clause in, the
English clause out -- or the clause as it was when none of these says it."""

from __future__ import annotations

import re

_MARKS = re.compile(r"[ً-ْـ]")  # harakat and tatweel


def _plain(text: str) -> str:
    return " ".join(_MARKS.sub("", text).split())


_VERB_PUT = r"(?:حط|حطلي|ضع|أضف|اضف|ضيف|ضيفلي|زيد|اكتب|اكتبلي|خلي)"
_REMOVE = r"(?:شيل|شيلي|احذف|إحذف|امسح|ازل|أزل|الغ|إلغ|بلا|بدون)"

_PAGE_NUMBERS_OFF = re.compile(rf"^{_REMOVE}\s+(?:ال)?(?:ارقام|أرقام|ترقيم)\s+(?:ال)?صفحات$")
_PAGE_NUMBERS = re.compile(
    rf"^(?:{_VERB_PUT}\s+)?(?:ال)?(?:ارقام|أرقام|ترقيم)\s+(?:ال)?صفحات(?P<where>.*)$"
)
_HEADER = re.compile(
    rf"^{_VERB_PUT}\s+(?:(?:ال)?(?P<part>ترويس[ةه]|تذييل|هيدر|فوتر))\s+(?:فيها|فيه|مكتوب\s+فيها|مكتوب"
    r"\s+فيه|تقول|بعنوان|:)?\s*[«\"']?(?P<text>[^»\"']+?)[»\"']?$"
    rf"|^{_VERB_PUT}\s+[«\"']?(?P<text2>[^»\"']+?)[»\"']?\s+(?:بال|في\s+ال|عال)(?P<part2>ترويس[ةه]|تذييل|هيدر|فوتر)$"
)
_UNDERLINE = re.compile(
    r"^(?:حط|ضع|أضف|اضف|ضيف)\s+خط\s+(?:تحت|اسفل|أسفل)\s+(?:ال)?(?P<what>عناوين|العنوان|عنوان)$"
    r"|^(?:سطر|سطّر)\s+(?:ال)?(?P<what2>عناوين)$"
)
_LANDSCAPE = re.compile(
    r"^(?:خلي|اجعل|حول|حوّل)\s+(?:ال)?صفح(?:[ةه]|ات)\s+(?:بالعرض|افقي[ةه]?|أفقي[ةه]?)$"
)
_PORTRAIT = re.compile(
    r"^(?:خلي|اجعل|رجع|حول|حوّل)\s+(?:ال)?صفح(?:[ةه]|ات)\s+(?:بالطول|عمودي[ةه]?)$"
)
_MARGINS = re.compile(r"^(?P<verb>زيد|كبر|كبّر|وسع|وسّع|صغر|صغّر|قلل|قلّل|ضيق|ضيّق)\s+(?:ال)?هوامش$")
_TITLE = re.compile(
    r"^(?:غير|غيّر|بدل|بدّل|خلي|اجعل)\s+(?:ال)?عنوان(?:\s+(?:ال)?رئيسي)?\s+(?:الى|إلى|ل|لـ|ليصير|ليكون|يكون|:)?\s*"
    r"[«\"']?(?P<new>[^»\"']+?)[»\"']?$"
)
_SWAP = re.compile(
    r"^(?:بدل|بدّل|استبدل|غير|غيّر)\s+(?:كلم[ةه]\s+)?[«\"']?(?P<old>[^»\"']+?)[»\"']?\s+"
    r"(?:ب|بـ|الى|إلى|ل|لـ|مكانها)\s*[«\"']?(?P<new>[^»\"']+?)[»\"']?$"
)


#: The name (on a CV) or the title, as the English rules call it.
_THE_NAME = r"(?:ال)?(?:اسم|عنوان)(?:\s+(?:ال)?رئيسي)?"
_NAME_BIGGER = re.compile(
    rf"^(?:كبر|كبّر|زيد|زود|كبرلي)\s+(?:حجم\s+)?(?:خط\s+)?(?P<what>{_THE_NAME})$"
)
_NAME_SMALLER = re.compile(rf"^(?:صغر|صغّر|قلل|قلّل)\s+(?:حجم\s+)?(?:خط\s+)?(?P<what>{_THE_NAME})$")
_NAME_CENTRED = re.compile(
    rf"^(?:(?:حط|خلي|اجعل|ضع)\s+(?P<what>{_THE_NAME})\s+(?:بالنص|بالوسط|بالمنتصف|بالنصف|في\s+الوسط"
    rf"|في\s+المنتصف|بنص\s+الصفح[ةه]|عالنص)|(?:وسط|وسّط)\s+(?P<what2>{_THE_NAME}))$"
)
#: «... وكبّر خطه»: "its" font -- the thing named before it in the message.
_ITS = re.compile(r"(?<!\w)(?P<and>و?)(?P<verb>كبر|كبّر|صغر|صغّر|زيد|زود)\s+(?:حجم\s+)?خطه(?!\w)")


def _english_part(what: str) -> str:
    return "the title" if "عنوان" in what else "the name"


def resolved(request: str) -> str:
    """«حط الاسم بالنص وكبّر خطه» -> «حط الاسم بالنص وكبّر خط الاسم»: a pronoun said
    of the name or the title named earlier in the same message, said in full."""
    text = _plain(request)
    named = re.search(r"(?<!\w)(?:ال)?(?:اسم|عنوان)(?!\w)", text)
    if not named or not _ITS.search(text):
        return request
    return _ITS.sub(lambda m: f"{m.group('and')}{m.group('verb')} خط {named.group(0)}", text)


def _where(words: str) -> str:
    """«تحت عاليمين» -> "bottom right"."""
    vertical = "top" if re.search(r"فوق|اعلى|أعلى|بالراس|بالرأس", words) else "bottom"
    side = (
        "right" if re.search(r"يمين", words)
        else "left" if re.search(r"يسار|شمال", words)
        else "center"
    )  # fmt: skip
    return f"{vertical} {side}"


def in_english(clause: str) -> str:
    """`clause` as the English edit the rules read, when it says one of these in Arabic;
    else `clause` unchanged."""
    text = _plain(clause).strip(" .،!")
    if not re.search(r"[؀-ۿ]", text):
        return clause
    if _PAGE_NUMBERS_OFF.match(text):
        return "remove the page numbers"
    found = _PAGE_NUMBERS.match(text)
    if found:
        return f"page numbers {_where(found.group('where'))}"
    found = _HEADER.match(text)
    if found:
        part = found.group("part") or found.group("part2") or ""
        said = (found.group("text") or found.group("text2") or "").strip()
        if said and not re.fullmatch(r"(?:ال)?صفح(?:[ةه]|ات)", said):
            english = "footer" if re.search(r"تذييل|فوتر", part) else "header"
            return f"put a {english} saying {said}"
    found = _NAME_BIGGER.match(text)
    if found:
        return f"make {_english_part(found.group('what'))} bigger"
    found = _NAME_SMALLER.match(text)
    if found:
        return f"make {_english_part(found.group('what'))} smaller"
    found = _NAME_CENTRED.match(text)
    if found:
        return f"center {_english_part(found.group('what') or found.group('what2') or '')}"
    if _UNDERLINE.match(text):
        return "underline the headings"
    if _LANDSCAPE.match(text):
        return "make the page landscape"
    if _PORTRAIT.match(text):
        return "make the page portrait"
    found = _MARGINS.match(text)
    if found:
        wider = found.group("verb").replace("ّ", "") in ("زيد", "كبر", "وسع")
        return f"make the margins {'wider' if wider else 'narrower'}"
    found = _TITLE.match(text)
    if found and found.group("new").strip():
        return f"change the title to {found.group('new').strip()}"
    found = _SWAP.match(text)
    if found and not re.match(r"(?:ال)?(?:لون|خط|حجم)", found.group("old")):
        return f"replace {found.group('old').strip()} with {found.group('new').strip()}"
    return clause
