"""Styling by prompt, checked on real files (Ali, 2026-11-06: "i want to be able to
edit template and document styling by prompts"; "more enhancements and checks and
testing needed").

    python scripts/eval_styling.py <lab folder>     # e.g. ../doc-lab/styling

Each case starts from a fresh copy of a file -- a Word template of the person's (Arabic,
with fields, a heading made bold by hand, a table), an English Word document of theirs,
or a proposal the builder made (English and Arabic) -- sends its prompts through the
chat's own path (the assistant reads each with the file open; the delivery changes it),
then reads the Word file back and checks what was asked: colours, fonts, sizes,
alignment, margins, spacing, the table's header, bold -- and that the fields are all
still there and the person's own file was not touched.

Writes cases.json and ours/<id>/{the file, metrics.json} in the lab folder, in the shape
scripts/eval_to_app.py saves into the app (the checks shown in place of judges' scores).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

Check = tuple[str, Callable[[Path], bool]]


# --- the files a case starts from -----------------------------------------------------


def _their_arabic_template(path: Path) -> Path:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.shared import RGBColor

    document = Document()
    for text, style in (
        ("تقرير عن التنوع السكاني في {{city}}", "Title"),
        ("المقدمة", "Heading 1"),
    ):
        paragraph = document.add_paragraph(text, style=style)
        paragraph._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    for text in ("يقدم هذا التقرير {{summary}} عن سكان {{city}}.", "أعده {{author}} في {{date}}."):
        paragraph = document.add_paragraph(text)
        paragraph._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    hand = document.add_paragraph()
    hand._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    run = hand.add_run("النتائج")
    run.bold = True
    run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
    document.add_paragraph("{{findings}}")
    table = document.add_table(rows=2, cols=3)
    for i, header in enumerate(("الفئة", "العدد", "النسبة")):
        table.cell(0, i).text = header
    for i, field in enumerate(("{{group}}", "{{count}}", "{{share}}")):
        table.cell(1, i).text = field
    document.save(str(path))
    return path


def _their_english_letter(path: Path) -> Path:
    from docx import Document

    document = Document()
    document.add_paragraph("Offer of employment", style="Title")
    document.add_paragraph("Dear {{candidate_name}},")
    document.add_paragraph("Terms", style="Heading 1")
    document.add_paragraph(
        "We are pleased to offer you the role of {{position}} starting {{start_date}}."
    )
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Item", "Amount"
    table.cell(1, 0).text, table.cell(1, 1).text = "Salary", "{{salary}}"
    document.add_paragraph("Sincerely, {{manager_name}}")
    document.save(str(path))
    return path


# --- reading a Word file back ---------------------------------------------------------


def _doc(path: Path) -> Any:
    from docx import Document

    return Document(str(path))


def _qn(tag: str) -> str:
    from docx.oxml.ns import qn

    return str(qn(tag))


def _heading_colours(path: Path) -> set[str]:
    """The colours headings are drawn in: their style's, and each heading run's own --
    a heading made bold by hand included."""
    document = _doc(path)
    found: set[str] = set()
    style = document.styles["Heading 1"].font.color
    if style.type is not None:
        found.add(str(style.rgb))
    for paragraph in document.paragraphs:
        name = paragraph.style.name if paragraph.style is not None else ""
        hand_made = paragraph.runs and all(r.bold for r in paragraph.runs if r.text.strip())
        if name.startswith("Heading") or (hand_made and len(paragraph.text.split()) <= 6):
            for run in paragraph.runs:
                if run.text.strip() and run.font.color.type is not None:
                    found.add(str(run.font.color.rgb))
    return found


def heading_colour_is(hexed: str) -> Check:
    def check(path: Path) -> bool:
        colours = _heading_colours(path)
        return bool(colours) and colours == {hexed}

    return (f"headings drawn in #{hexed}", check)


def _alignment(paragraph: Any) -> str | None:
    properties = paragraph._p.pPr
    jc = properties.find(_qn("w:jc")) if properties is not None else None
    if jc is not None:
        return str(jc.get(_qn("w:val")))
    style_alignment = paragraph.style.paragraph_format.alignment if paragraph.style else None
    return {0: "left", 1: "center", 2: "right", 3: "both"}.get(
        int(style_alignment) if style_alignment is not None else -1
    )


def title_is(align: str) -> Check:
    def check(path: Path) -> bool:
        titles = [p for p in _doc(path).paragraphs if p.style and p.style.name == "Title"]
        return bool(titles) and all(_alignment(p) == align for p in titles)

    return (f"title aligned {align}", check)


def body_is(align: str) -> Check:
    def check(path: Path) -> bool:
        body = [
            p
            for p in _doc(path).paragraphs
            if p.style and p.style.name == "Normal" and len(p.text.split()) > 4
        ]
        return bool(body) and all(_alignment(p) == align for p in body)

    return (f"text aligned {align}", check)


def text_font_is(name: str, size: float | None = None) -> Check:
    def check(path: Path) -> bool:
        normal = _doc(path).styles["Normal"]
        fonts = normal.element.rPr.find(_qn("w:rFonts")) if normal.element.rPr is not None else None
        cs = fonts.get(_qn("w:cs")) if fonts is not None else None
        ok = normal.font.name == name and cs in (None, name)
        return ok and (size is None or (normal.font.size and normal.font.size.pt == size))

    return (f"text font {name}" + (f" {size:g} pt" if size else ""), check)


def text_colour_is(hexed: str) -> Check:
    def check(path: Path) -> bool:
        colour = _doc(path).styles["Normal"].font.color
        return colour.type is not None and str(colour.rgb) == hexed

    return (f"text drawn in #{hexed}", check)


def heading_size_is(size: float) -> Check:
    def check(path: Path) -> bool:
        heading = _doc(path).styles["Heading 1"].font.size
        return heading is not None and heading.pt == size

    return (f"headings {size:g} pt", check)


def heading_bold() -> Check:
    def check(path: Path) -> bool:
        return bool(_doc(path).styles["Heading 1"].font.bold)

    return ("headings bold", check)


def margins_are(cm: float) -> Check:
    def check(path: Path) -> bool:
        section = _doc(path).sections[0]
        return abs(section.left_margin.cm - cm) < 0.05 and abs(section.top_margin.cm - cm) < 0.05

    return (f"margins {cm:g} cm", check)


def line_spacing_is(value: float) -> Check:
    def check(path: Path) -> bool:
        spacing = _doc(path).styles["Normal"].paragraph_format.line_spacing
        return isinstance(spacing, float) and abs(spacing - value) < 0.01

    return (f"line spacing {value:g}", check)


def table_header_is(hexed: str) -> Check:
    def check(path: Path) -> bool:
        tables = _doc(path).tables
        if not tables:
            return False
        shading = tables[0].rows[0].cells[0]._tc.tcPr
        found = shading.find(_qn("w:shd")) if shading is not None else None
        return found is not None and found.get(_qn("w:fill")) == hexed

    return (f"table header #{hexed}", check)


def _section_runs(path: Path, heading: str) -> tuple[list[Any], list[Any]]:
    """(the runs under `heading`, the runs everywhere else but headings), to the next
    heading."""
    inside, outside, current = [], [], None
    for paragraph in _doc(path).paragraphs:
        name = paragraph.style.name if paragraph.style is not None else ""
        hand_made = paragraph.runs and all(r.bold for r in paragraph.runs if r.text.strip())
        if name.startswith(("Heading", "Title")) or (hand_made and len(paragraph.text.split()) <= 4):
            current = paragraph.text.strip()
            continue
        runs = [r for r in paragraph.runs if r.text.strip()]
        (inside if current == heading else outside).extend(runs)
    return inside, outside


def section_bold(heading: str) -> Check:
    def check(path: Path) -> bool:
        inside, outside = _section_runs(path, heading)
        return bool(inside) and all(r.bold for r in inside) and not any(r.bold for r in outside)

    return (f"only the {heading} section bold", check)


def section_colour(heading: str, hexed: str) -> Check:
    def check(path: Path) -> bool:
        inside, outside = _section_runs(path, heading)
        coloured = [r for r in inside if r.font.color.type is not None]
        others = [r for r in outside if r.font.color.type is not None and str(r.font.color.rgb) == hexed]
        return bool(inside) and len(coloured) == len(inside) and all(
            str(r.font.color.rgb) == hexed for r in coloured
        ) and not others

    return (f"only the {heading} section #{hexed}", check)


def unchanged_from_start(start: Path) -> Check:
    def check(path: Path) -> bool:
        return hashlib.sha256(path.read_bytes()).hexdigest() == hashlib.sha256(
            start.read_bytes()
        ).hexdigest()

    return ("the file left as it was", check)


def replied(words: str) -> Check:
    return (f"the reply says \u201c{words}\u201d", lambda _path: True)


def landscape() -> Check:
    def check(path: Path) -> bool:
        section = _doc(path).sections[0]
        return section.page_width > section.page_height

    return ("pages landscape", check)


def _fields(path: Path) -> list[str]:
    document = _doc(path)
    texts = [p.text for p in document.paragraphs]
    texts += [c.text for t in document.tables for row in t.rows for c in row.cells]
    return sorted(m for text in texts for m in re.findall(r"\{\{[^}]+\}\}", text))


# --- the cases ------------------------------------------------------------------------

ARABIC_TEMPLATE, ENGLISH_LETTER = "their Arabic template", "their English letter"
BUILT_EN, BUILT_AR = "a proposal the app made", "an Arabic proposal the app made"

CASES: list[dict[str, Any]] = [
    # A template of theirs, in Arabic: the person's own file -- a styled copy.
    {"id": "t01-headers-black", "start": ARABIC_TEMPLATE, "prompts": ["make the headers black"],
     "checks": [heading_colour_is("000000")]},
    {"id": "t02-ar-headers-black", "start": ARABIC_TEMPLATE, "prompts": ["اجعل العناوين سوداء"],
     "checks": [heading_colour_is("000000")]},
    {"id": "t03-ar-font-size", "start": ARABIC_TEMPLATE, "prompts": ["الخط Arial حجم 12"],
     "checks": [text_font_is("Arial", 12)]},
    {"id": "t04-ar-center-title", "start": ARABIC_TEMPLATE, "prompts": ["وسط العنوان"],
     "checks": [title_is("center")]},
    {"id": "t05-ar-justify", "start": ARABIC_TEMPLATE, "prompts": ["اجعل النص مضبوطا"],
     "checks": [body_is("both")]},
    {"id": "t06-ar-narrow-margins", "start": ARABIC_TEMPLATE, "prompts": ["هوامش ضيقة"],
     "checks": [margins_are(1.27)]},
    {"id": "t07-ar-table-header", "start": ARABIC_TEMPLATE, "prompts": ["لون رأس الجدول رمادي فاتح"],
     "checks": [table_header_is("D9D9D9")]},
    {"id": "t08-ar-bold-headings", "start": ARABIC_TEMPLATE, "prompts": ["العناوين بخط عريض"],
     "checks": [heading_bold()]},
    {"id": "t09-ar-line-spacing", "start": ARABIC_TEMPLATE, "prompts": ["تباعد الأسطر 1.5"],
     "checks": [line_spacing_is(1.5)]},
    {"id": "t10-ar-text-grey", "start": ARABIC_TEMPLATE, "prompts": ["النص باللون الرمادي"],
     "checks": [text_colour_is("7F7F7F")]},
    {"id": "t11-ar-arabic-font", "start": ARABIC_TEMPLATE, "prompts": ["استخدم خط Traditional Arabic"],
     "checks": [text_font_is("Traditional Arabic")]},
    {"id": "t12-ar-two-at-once", "start": ARABIC_TEMPLATE,
     "prompts": ["العناوين سوداء والنص رمادي، وسط العنوان"],
     "checks": [heading_colour_is("000000"), text_colour_is("7F7F7F"), title_is("center")]},
    {"id": "t13-chain-then-undo", "start": ARABIC_TEMPLATE,
     "prompts": ["make the headers black", "make the headings dark red", "undo"],
     "checks": [heading_colour_is("000000")]},
    # A Word document of theirs, in English.
    {"id": "l01-font-size", "start": ENGLISH_LETTER, "prompts": ["font Times New Roman 11"],
     "checks": [text_font_is("Times New Roman", 11)]},
    {"id": "l02-center-title", "start": ENGLISH_LETTER, "prompts": ["center the title"],
     "checks": [title_is("center")]},
    {"id": "l03-margins-cm", "start": ENGLISH_LETTER, "prompts": ["margins 2 cm"],
     "checks": [margins_are(2.0)]},
    {"id": "l04-table-header", "start": ENGLISH_LETTER, "prompts": ["make the table header light grey"],
     "checks": [table_header_is("D9D9D9")]},
    {"id": "l05-landscape", "start": ENGLISH_LETTER, "prompts": ["landscape pages"],
     "checks": [landscape()]},
    {"id": "l06-heading-size", "start": ENGLISH_LETTER, "prompts": ["headings size 16"],
     "checks": [heading_size_is(16)]},
    {"id": "l07-several", "start": ENGLISH_LETTER,
     "prompts": ["make the headings dark blue, justify the text and use narrow margins"],
     "checks": [heading_colour_is("1F3864"), body_is("both"), margins_are(1.27)]},
    # Proposals the app made: the builder changes them in place.
    {"id": "b01-headers-black", "start": BUILT_EN, "prompts": ["make the headers black"],
     "checks": [heading_colour_is("000000")]},
    {"id": "b02-ar-headings-blue", "start": BUILT_AR, "prompts": ["اجعل العناوين زرقاء"],
     "checks": [("headings blue (not black)", lambda p: bool(_heading_colours(p) - {"000000"}))]},
    {"id": "b03-ar-center-title", "start": BUILT_AR, "prompts": ["وسط العنوان"],
     "checks": [title_is("center")]},
    {"id": "b04-ar-font-size", "start": BUILT_AR, "prompts": ["الخط Arial حجم 12"],
     "checks": [text_font_is("Arial", 12)]},
    {"id": "b05-ar-margins", "start": BUILT_AR, "prompts": ["هوامش ضيقة"],
     "checks": [margins_are(1.27)]},
    {"id": "b06-text-colour", "start": BUILT_EN, "prompts": ["text color dark grey"],
     "checks": [("text not black", lambda p: str(_doc(p).styles["Normal"].font.color.rgb) != "000000")]},
    # One section, by its name or its place; one the file has not; tables' headers.
    {"id": "s01-section-bold", "start": ENGLISH_LETTER, "prompts": ["make the Terms section bold"],
     "checks": [section_bold("Terms")]},
    {"id": "s02-ar-section-bold", "start": ARABIC_TEMPLATE, "prompts": ["اجعل قسم المقدمة عريضا"],
     "checks": [section_bold("المقدمة")]},
    {"id": "s03-ar-second-section-red", "start": ARABIC_TEMPLATE,
     "prompts": ["القسم الثاني باللون الأحمر"], "checks": [section_colour("النتائج", "C00000")]},
    {"id": "s04-missing-section", "start": ENGLISH_LETTER, "prompts": ["make the Pricing section bold"],
     "checks": [("nothing bold", lambda p: not any(r.bold for par in _doc(p).paragraphs for r in par.runs if par.style.name == "Normal"))],
     "reply_has": "has no section called"},
    {"id": "s05-built-section-red", "start": BUILT_EN, "prompts": ["make the Problem section red"],
     "checks": [section_colour("Problem", "C00000")]},
    {"id": "s06-built-table-header", "start": BUILT_EN, "prompts": ["make the table header light grey"],
     "checks": [table_header_is("D9D9D9")]},
    {"id": "s07-ar-built-table-header", "start": BUILT_AR, "prompts": ["لون رأس الجدول رمادي فاتح"],
     "checks": [table_header_is("D9D9D9")]},
]  # fmt: skip


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    lab = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import logging

    logging.disable(logging.CRITICAL)
    from offline_analyzer.builder.service import DocumentBuilder
    from offline_analyzer.services.assistant import Assistant, Intent
    from offline_analyzer.services.file_delivery import FileDelivery, MadeFile

    if lab.exists():
        shutil.rmtree(lab)
    starts_folder = lab / "start"
    starts_folder.mkdir(parents=True)
    builder = DocumentBuilder(None)
    delivery = FileDelivery(None, None, None, builder=builder)
    made_en = builder.create_template("proposal template", starts_folder / "built-en").path
    made_ar = builder.create_template("قالب مقترح مشروع", starts_folder / "built-ar").path
    starts = {
        ARABIC_TEMPLATE: _their_arabic_template(starts_folder / "تقرير التنوع السكاني.docx"),
        ENGLISH_LETTER: _their_english_letter(starts_folder / "Offer letter.docx"),
        BUILT_EN: made_en,
        BUILT_AR: made_ar,
    }
    theirs = {ARABIC_TEMPLATE, ENGLISH_LETTER}
    passed_cases = 0
    shown_cases = []
    for case in CASES:
        out = lab / "ours" / case["id"]
        chat = out / "chat"
        chat.mkdir(parents=True)
        start = starts[case["start"]]
        if case["start"] in theirs:
            source = out / "theirs" / start.name
            source.parent.mkdir()
            shutil.copyfile(start, source)
        else:  # the app's own: in the chat's folder, with what the builder keeps
            source = chat / start.name
            shutil.copyfile(start, source)
            kept = start.parent / ".builder" / f"{start.name}.json"
            (chat / ".builder").mkdir()
            shutil.copyfile(kept, chat / ".builder" / kept.name)
        before_sha = hashlib.sha256(source.read_bytes()).hexdigest()
        fields_before = _fields(source)

        def edits(_name: str, message: str, path: Path = source) -> bool:
            return builder.handles(path) and builder.reads_as_change(path, message)

        assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
        assistant.set_editor(edits)
        current, routes, replies, error = source, [], [], ""
        started = time.monotonic()
        for prompt in case["prompts"]:
            plan = assistant.plan(prompt, current=current.name)
            routes.append(plan.intent.value)
            try:
                if plan.intent is Intent.CHANGE_ARTIFACT:
                    result = delivery.revise(current, prompt, chat)
                elif plan.intent is Intent.RESTYLE and plan.look:
                    result = delivery.look_file(current, plan.look, chat, prompt)
                else:
                    replies.append(f"(read as {plan.intent.value}: nothing changed)")
                    continue
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                break
            if result.path is not None:
                current = result.path
            replies.append(
                (result.summary if isinstance(result, MadeFile) else result.question) or "(changed)"
            )
        seconds = round(time.monotonic() - started, 2)
        checks = [{"what": what, "ok": bool(check(current))} for what, check in case["checks"]]
        if case.get("reply_has"):
            checks.append(
                {"what": f"the reply says \u201c{case['reply_has']}\u201d",
                 "ok": any(case["reply_has"] in r for r in replies)}
            )  # fmt: skip
        checks.append(
            {"what": "every {{field}} still there", "ok": _fields(current) == fields_before}
        )
        if case["start"] in theirs:
            untouched = hashlib.sha256(source.read_bytes()).hexdigest() == before_sha
            checks.append({"what": "their own file untouched", "ok": untouched})
        ok = all(c["ok"] for c in checks) and not error
        passed_cases += ok
        shown = out / current.name
        shutil.copyfile(current, shown)
        metrics = {
            "id": case["id"], "kind": case["start"], "prompt": " → ".join(case["prompts"]),
            "route": " → ".join(routes), "seconds": seconds, "error": error,
            "file": shown.name, "reply": " | ".join(replies), "checks": checks, "passed": ok,
            "start_file": str(source if case["start"] in theirs else start),
        }  # fmt: skip
        (out / "metrics.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        shown_cases.append(
            {
                "id": case["id"],
                "kind": case["start"],
                "prompt": metrics["prompt"],
                "source": f"{case['start']}: {start.name}",
            }
        )
        mark = "PASS" if ok else "FAIL"
        failed = [c["what"] for c in checks if not c["ok"]]
        print(f"{mark} {case['id']:24} {metrics['route']:40} {failed or ''} {error}", flush=True)
    (lab / "cases.json").write_text(
        json.dumps(shown_cases, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"\n{passed_cases}/{len(CASES)} cases passed every check")


if __name__ == "__main__":
    main()
