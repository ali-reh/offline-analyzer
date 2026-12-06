"""A template or document in Arabic: right to left, its headings and fixed words in
Arabic -- when the request (for a template) or the values given (for a document) are
mostly Arabic. The placeholders stay as they are: they are names, not words shown."""

from __future__ import annotations

import re

from offline_analyzer.builder.state import PLACEHOLDER, DocState

_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")

#: Section titles, labels, table columns and fixed words of the library's templates.
WORDS = {
    "Summary": "الملخص",
    "Profile": "نبذة",
    "Experience": "الخبرة",
    "Education": "التعليم",
    "Skills": "المهارات",
    "Languages": "اللغات",
    "Certifications": "الشهادات",
    "Projects": "المشاريع",
    "Contact": "التواصل",
    "Email": "البريد الإلكتروني",
    "Phone": "الهاتف",
    "Location": "الموقع",
    "Links": "الروابط",
    "Attendees": "الحضور",
    "Agenda": "جدول الأعمال",
    "Discussion": "النقاش",
    "Decisions": "القرارات",
    "Action items": "المهام",
    "Next meeting": "الاجتماع القادم",
    "Action": "الإجراء",
    "Owner": "المسؤول",
    "Due": "الموعد",
    "Meeting notes": "محضر اجتماع",
    "Invoice": "فاتورة",
    "Invoice details": "تفاصيل الفاتورة",
    "Invoice number": "رقم الفاتورة",
    "Date": "التاريخ",
    "Due date": "تاريخ الاستحقاق",
    "Bill to": "الفاتورة إلى",
    "Items": "البنود",
    "Description": "الوصف",
    "Quantity": "الكمية",
    "Unit price": "سعر الوحدة",
    "Amount": "المبلغ",
    "Totals": "المجاميع",
    "Subtotal": "المجموع الفرعي",
    "Tax": "الضريبة",
    "Total": "المجموع",
    "Payment": "الدفع",
    "Introduction": "مقدمة",
    "Findings": "النتائج",
    "Analysis": "التحليل",
    "Recommendations": "التوصيات",
    "Conclusion": "الخاتمة",
    "Project proposal": "مقترح مشروع",
    "Problem": "المشكلة",
    "Objectives": "الأهداف",
    "Approach": "المنهجية",
    "Timeline": "الجدول الزمني",
    "Phase": "المرحلة",
    "Dates": "التواريخ",
    "Deliverable": "المخرجات",
    "Budget": "الميزانية",
    "Item": "البند",
    "Cost": "التكلفة",
    "Team": "الفريق",
    "Next steps": "الخطوات التالية",
    "Memo": "مذكرة",
    "To": "إلى",
    "From": "من",
    "Subject": "الموضوع",
    "Actions": "الإجراءات",
    "Internship report": "تقرير تدريب",
    "Acknowledgements": "شكر وتقدير",
    "About the company": "عن الشركة",
    "Supervision": "الإشراف",
    "Supervisor": "المشرف",
    "Department": "القسم",
    "Academic advisor": "المرشد الأكاديمي",
    "Tasks and responsibilities": "المهام والمسؤوليات",
    "Skills gained": "المهارات المكتسبة",
    "Challenges": "التحديات",
    "This is to certify that": "نشهد بأن",
    "Sincerely,": "مع خالص التحية،",
    "Yours sincerely,": "وتفضلوا بقبول فائق الاحترام،",
    "Dear": "حضرة",
    "Awarded on": "مُنحت بتاريخ",
    "by": "من",
    "Certificate of": "شهادة",
    "Notes": "ملاحظات",
    # The kinds, for a document's name («السيرة الذاتية - علي رحوي»).
    "CV": "السيرة الذاتية",
    "Certificate": "شهادة تقدير",
    "Cover letter": "رسالة تغطية",
    "Formal letter": "كتاب رسمي",
    "Report": "تقرير",
}

#: The templates' fields, as an Arabic reply names them («لم أجد: الهاتف، الموقع»).
FIELDS = {
    "job_title": "المسمى الوظيفي", "title": "المسمى", "name": "الاسم",
    "website": "الموقع الإلكتروني",
    "academic_advisor": "المرشد الأكاديمي", "achievement": "الإنجاز",
    "acknowledgements": "الشكر والتقدير", "actions": "الإجراءات", "agenda": "جدول الأعمال",
    "analysis": "التحليل", "approach": "المنهجية", "attendees": "الحضور",
    "author": "المؤلف", "bank_details": "بيانات الحساب المصرفي", "body": "النص",
    "budget": "الميزانية", "certificate_type": "نوع الشهادة",
    "certifications": "الشهادات", "challenges": "التحديات",
    "client_address": "عنوان العميل", "client_email": "بريد العميل",
    "client_name": "اسم العميل", "closing": "الخاتمة", "company": "الشركة",
    "company_address": "عنوان الشركة", "company_email": "بريد الشركة",
    "company_name": "اسم الشركة", "company_overview": "نبذة عن الشركة",
    "company_phone": "هاتف الشركة", "conclusion": "الخاتمة", "date": "التاريخ",
    "decisions": "القرارات", "department": "القسم", "discussion": "النقاش",
    "due_date": "تاريخ الاستحقاق", "education": "التعليم",
    "email": "البريد الإلكتروني", "experience": "الخبرة", "findings": "النتائج",
    "from": "المُرسِل", "full_name": "الاسم الكامل", "headline": "المسمى المهني",
    "internship_dates": "تواريخ التدريب", "introduction": "المقدمة",
    "invoice_date": "تاريخ الفاتورة", "invoice_number": "رقم الفاتورة",
    "items": "البنود", "languages": "اللغات", "links": "الروابط",
    "location": "الموقع", "meeting_title": "عنوان الاجتماع",
    "next_meeting": "الاجتماع القادم", "next_steps": "الخطوات التالية",
    "objectives": "الأهداف", "opening": "الافتتاحية", "organization": "الجهة",
    "payment_terms": "شروط الدفع", "phone": "الهاتف", "position": "المنصب",
    "prepared_by": "إعداد", "problem": "المشكلة", "project_title": "عنوان المشروع",
    "projects": "المشاريع", "recipient_address": "عنوان المرسَل إليه",
    "recipient_name": "اسم المرسَل إليه", "recipient_organization": "جهة المرسَل إليه",
    "recipient_title": "صفة المرسَل إليه", "recommendations": "التوصيات",
    "report_title": "عنوان التقرير", "sender_address": "عنوان المُرسِل",
    "sender_email": "بريد المُرسِل", "sender_name": "اسم المُرسِل",
    "sender_phone": "هاتف المُرسِل", "sender_title": "صفة المُرسِل",
    "signer_name": "اسم الموقِّع", "signer_title": "صفة الموقِّع", "skills": "المهارات",
    "skills_gained": "المهارات المكتسبة", "student_name": "اسم الطالب",
    "subject": "الموضوع", "subtitle": "العنوان الفرعي", "subtotal": "المجموع الفرعي",
    "summary": "الملخص", "supervisor": "المشرف", "tasks": "المهام", "tax": "الضريبة",
    "team": "الفريق", "time": "الوقت", "timeline": "الجدول الزمني", "to": "إلى",
    "total": "المجموع", "university": "الجامعة",
}  # fmt: skip


def field_in_arabic(name: str) -> str:
    """A template field's name in Arabic ("signer_name" -> «اسم الموقِّع»); a field not
    known, its words as they are."""
    key = name.strip().replace(" ", "_").casefold()
    if key in FIELDS:
        return FIELDS[key]
    words = name.replace("_", " ")
    return WORDS.get(words.capitalize(), words)


def mostly_arabic(texts: list[str]) -> bool:
    """More Arabic letters than Latin ones, placeholders aside."""
    joined = PLACEHOLDER.sub("", " ".join(texts))
    arabic, latin = len(_ARABIC.findall(joined)), len(_LATIN.findall(joined))
    return arabic > 0 and arabic >= latin


def in_arabic(state: DocState) -> DocState:
    """`state` right to left, with its fixed words in Arabic."""
    state.language = "ar"
    # Arabic starts on the right: what was left (the start) is now right.
    t = state.typography
    t.align = "right" if t.align == "left" else t.align
    t.title_align = "right" if t.title_align == "left" else t.title_align

    def say(text: str) -> str:
        if text in WORDS:
            return WORDS[text]
        out = text
        for english in (
            "Yours sincerely,",
            "Sincerely,",
            "This is to certify that",
            "Certificate of",
            "Awarded on",
            "Dear",
        ):
            out = out.replace(english, WORDS[english])
        return re.sub(r"(?<=\}\}) by (?=\{\{)", " " + WORDS["by"] + " ", out)

    header = state.header
    header.title, header.subtitle = say(header.title), say(header.subtitle)
    for section in state.sections:
        section.title = say(section.title)
        section.paragraphs = [say(p) for p in section.paragraphs]
        for pair in section.pairs:
            pair.label = say(pair.label)
        if section.table is not None:
            section.table.columns = [say(c) for c in section.table.columns]
    return state


#: Names the model gets wrong in Arabic (2026-11-09: Greek Orthodox written as Syriac
#: Orthodox, Alawites as «الألويتات»): said to it when it writes Arabic.
TERMS = (
    "Sunni = السنة، Shia = الشيعة، Druze = الدروز، Alawites = العلويون، "
    "Ismailis = الإسماعيليون، Maronites = الموارنة، Greek Orthodox = الروم الأرثوذكس، "
    "Greek Catholic (Melkite) = الروم الكاثوليك، Armenian Orthodox = الأرمن الأرثوذكس، "
    "Armenian Catholic = الأرمن الكاثوليك، Syriac = السريان، Protestant = الإنجيليون، "
    "Christians = المسيحيون، Muslims = المسلمون، refugees = اللاجئون."
)
