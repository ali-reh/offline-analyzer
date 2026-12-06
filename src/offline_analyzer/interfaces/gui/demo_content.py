# ruff: noqa: RUF001  (Arabic text and Arabic-Indic digits, on purpose)
"""The design's sample content, as plain data, for `gui --demo`.

Taken from `Offline Analyzer UI.dc.html`: eight documents in English and Arabic (one a
scan read at 84%, one a scan so faint it needs review), the import run with its
password-protected file, the entities with their timelines and a possible duplicate.
`demo_data.py` writes it through the real repositories; nothing here knows about
storage or Qt.

In page text, «word» marks what the design highlights as a search match (the markers
are dropped) and [word] marks a word the OCR was unsure of.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from offline_analyzer.core.models import FileType


def _day(text: str) -> datetime:
    return datetime.strptime(text, "%d %b %Y").replace(tzinfo=UTC)


@dataclass(frozen=True)
class DemoDocument:
    key: str
    title: str
    path: str
    file_type: FileType
    language: str  # "en" | "ar"
    category: str
    #: How sure the classifier was of `category`.
    confidence: float
    pages: int
    #: The page `blocks` are on; other pages carry a line of filler.
    page: int
    blocks: tuple[str, ...]
    short: str
    key_points: tuple[str, ...]
    keywords: tuple[str, ...]
    modified: datetime
    #: Mean OCR confidence of a scan; None for a file with a text layer.
    ocr: float | None = None
    needs_review: bool = False


DOCUMENTS: tuple[DemoDocument, ...] = (
    DemoDocument(
        key="msa",
        title="Master Services Agreement — Redline v4.pdf",
        path="C:/Documents/Legal/2026/MSA-redline-v4.pdf",
        file_type=FileType.PDF,
        language="en",
        category="Contracts",
        confidence=0.92,
        pages=61,
        page=28,
        blocks=(
            "12.3  The Supplier shall indemnify and hold harmless the Client, its officers "
            "and employees against any claim, loss or expense arising from the «indemnity» "
            "obligations set out in Schedule 4.",
            "12.4  The aggregate liability of the Supplier under this clause shall not "
            "exceed the total fees paid in the twelve months preceding the claim, save in "
            "respect of death, personal injury or fraud.",
            "12.5  The Client shall notify the Supplier in writing within thirty days of "
            "becoming aware of any circumstance likely to give rise to a claim under the "
            "«indemnity», and shall not settle any such claim without prior written consent.",
        ),
        short="A redlined services agreement. Changes concentrate on liability: indemnity "
        "in 12.3, a cap at twelve months' fees in 12.4, and a thirty-day notice rule.",
        key_points=(
            "Supplier indemnifies the Client for Schedule 4 obligations",
            "Liability capped at twelve months of fees",
            "Claims must be notified within thirty days",
        ),
        keywords=("indemnity", "liability cap", "notice", "Schedule 4"),
        modified=_day("4 Sep 2026"),
    ),
    DemoDocument(
        key="lease",
        title="عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf",
        path="C:/Documents/العقود/إيجار-المستودع-٢.pdf",
        file_type=FileType.PDF,
        language="ar",
        category="Contracts",
        confidence=0.88,
        pages=14,
        page=3,
        blocks=(
            "٧/٣  يتعهد المستأجر بتعويض المالك عن أي «ضرر أو مطالبة» تنشأ عن استخدام "
            "المستودع أو عن إخلاله بأي من التزاماته الواردة في هذا العقد.",
            "٧/٤  لا تتجاوز مسؤولية المستأجر قيمة الإيجار السنوي المتفق عليه في البند "
            "الرابع، ما لم يثبت التعدي أو الإهمال الجسيم.",
            "٧/٥  يخطر المالك المستأجر كتابةً خلال ثلاثين يوماً من تاريخ علمه بأي واقعة قد "
            "تؤدي إلى مطالبة بموجب هذا البند.",
        ),
        short="عقد إيجار المستودع الرئيسي لمدة ثلاث سنوات، مع تعويض محدود بقيمة الإيجار "
        "السنوي ومهلة إخطار ثلاثين يوماً.",
        key_points=(
            "يعوّض المستأجر المالك عن الضرر الناشئ عن الاستخدام",
            "المسؤولية محدودة بقيمة الإيجار السنوي",
            "الإخطار كتابةً خلال ثلاثين يوماً",
        ),
        keywords=("تعويض", "مسؤولية", "إيجار", "مستودع"),
        modified=_day("1 Sep 2026"),
    ),
    DemoDocument(
        key="audit",
        title="تقرير التدقيق الداخلي ٢٠٢٥ (نسخة ممسوحة).pdf",
        path="C:/Documents/التدقيق/تقرير-٢٠٢٥-ممسوح.pdf",
        file_type=FileType.PDF,
        language="ar",
        category="Audit",
        confidence=0.71,
        pages=96,
        page=41,
        blocks=(
            "٤.٢  أوصت لجنة التدقيق بمراجعة بنود «التعويض» في عقود المورّدين، حيث لوحظ غياب "
            "حد أعلى للمسؤولية في سبعة عقود من أصل اثنين وعشرين.",
            "ولم تتضمن العقود المذكورة أي [إشعارٍ] مسبق بالمطالبة، وهو ما يخالف السياسة "
            "المعتمدة في مارس ٢٠٢٤.",
            "وتقترح اللجنة إدراج صيغة موحّدة للتعويض في جميع العقود الجديدة، على أن تراجعها "
            "الإدارة القانونية قبل التوقيع.",
        ),
        short="تقرير التدقيق الداخلي لعام ٢٠٢٥: سبعة عقود مورّدين بلا حد أعلى للمسؤولية، "
        "وتوصية بصيغة تعويض موحّدة.",
        key_points=(
            "سبعة عقود من اثنين وعشرين بلا حد أعلى للمسؤولية",
            "غياب الإشعار المسبق بالمطالبة",
            "صيغة تعويض موحّدة تراجعها الإدارة القانونية",
        ),
        keywords=("تدقيق", "تعويض", "عقود المورّدين"),
        modified=_day("20 Jan 2026"),
        ocr=0.84,
    ),
    DemoDocument(
        key="minutes",
        title="Board Minutes — 14 May 2026.docx",
        path="C:/Documents/Governance/minutes-2026-05-14.docx",
        file_type=FileType.DOCX,
        language="en",
        category="Minutes",
        confidence=0.95,
        pages=6,
        page=2,
        blocks=(
            "Item 5 — Vendor risk. The Board asked Legal to report back on the «indemnity» "
            "exposure across the vendor portfolio before the September meeting.",
            "It was noted that two renewals fall due in August and that neither contract "
            "carries a liability cap. The Chair asked for a one-page summary of the worst case.",
            "Action: Head of Legal, by 1 September 2026.",
        ),
        short="Board minutes. Legal to report on indemnity exposure across vendors before "
        "September; two uncapped renewals fall due in August.",
        key_points=(
            "Legal to report on vendor indemnity exposure",
            "Two August renewals carry no liability cap",
            "Action owner: Head of Legal, by 1 September",
        ),
        keywords=("vendor risk", "indemnity", "renewals"),
        modified=_day("15 May 2026"),
    ),
    DemoDocument(
        key="procurement",
        title="Procurement Policy Update — Q3 briefing.pptx",
        path="C:/Documents/Policy/procurement-q3.pptx",
        file_type=FileType.PPTX,
        language="en",
        category="Policy",
        confidence=0.84,
        pages=19,
        page=7,
        blocks=(
            "Slide 7 — What changes in Q3. Every new supplier contract must carry a "
            "«liability cap» and a mutual hold-harmless clause.",
            "Contracts above 500,000 go to Legal review regardless of category. Existing "
            "contracts are reviewed at renewal, not reopened.",
            "Owner: Procurement, with Legal sign-off.",
        ),
        short="Q3 procurement changes: every new supplier contract needs a liability cap "
        "and mutual hold-harmless; contracts over 500,000 go to Legal.",
        key_points=(
            "Liability cap required in new supplier contracts",
            "Legal review above 500,000",
            "Existing contracts reviewed at renewal",
        ),
        keywords=("procurement", "liability cap", "hold harmless"),
        modified=_day("22 Jul 2026"),
    ),
    DemoDocument(
        key="authorisation",
        title="خطاب تفويض بالتوقيع (صورة ممسوحة).jpg",
        path="C:/Documents/التفويضات/تفويض-توقيع.jpg",
        file_type=FileType.IMAGE,
        language="ar",
        category="Authorisations",
        confidence=0.58,
        pages=1,
        page=1,
        blocks=(
            "نفوّض السيد المذكور أدناه بالتوقيع على «العقود والتعهدات» التي لا تتجاوز "
            "قيمتها مئة ألف، اعتباراً من تاريخ هذا [الحطاب].",
            "ويسري هذا التفويض حتى نهاية السنة المالية، ولا [يحوز] تجزئته أو تحويله إلى الغير.",
        ),
        short="خطاب تفويض بالتوقيع على العقود حتى مئة ألف حتى نهاية السنة المالية.",
        key_points=("تفويض بالتوقيع حتى مئة ألف", "لا يجوز تجزئة التفويض أو تحويله"),
        keywords=("تفويض", "توقيع"),
        modified=_day("12 Aug 2026"),
        ocr=0.61,
        needs_review=True,
    ),
    DemoDocument(
        key="insurance",
        title="Insurance Renewal Schedule 2026.pdf",
        path="C:/Documents/Finance/insurance-2026.pdf",
        file_type=FileType.PDF,
        language="en",
        category="Finance",
        confidence=0.90,
        pages=23,
        page=9,
        blocks=(
            "Professional «indemnity» cover is renewed annually at a limit of 5,000,000 per "
            "claim, subject to the exclusions listed in Appendix B.",
            "The broker has flagged that cyber exposure sits outside this policy and is "
            "quoted separately.",
            "Renewal date: 30 November 2026.",
        ),
        short="Insurance renewal schedule: professional indemnity at 5,000,000 per claim; "
        "cyber cover quoted separately; renews 30 November.",
        key_points=(
            "Professional indemnity limit 5,000,000 per claim",
            "Cyber exposure outside this policy",
            "Renewal on 30 November 2026",
        ),
        keywords=("insurance", "professional indemnity", "renewal"),
        modified=_day("12 Jun 2026"),
    ),
    DemoDocument(
        key="hr",
        title="لائحة الموارد البشرية المعدلة.docx",
        path="C:/Documents/السياسات/لائحة-الموارد-البشرية.docx",
        file_type=FileType.DOCX,
        language="ar",
        category="Policy",
        confidence=0.86,
        pages=34,
        page=9,
        blocks=(
            "المادة ٢٢  يستحق الموظف «تعويضاً» عن إجازاته غير المستخدمة عند انتهاء الخدمة، "
            "وفقاً لآخر راتب أساسي تقاضاه.",
            "ولا يُحتسب هذا التعويض عن أكثر من رصيد سنتين، ما لم يوجد اتفاق خطي مخالف.",
        ),
        short="لائحة الموارد البشرية المعدلة: تعويض الإجازات غير المستخدمة عند انتهاء "
        "الخدمة بحد أقصى رصيد سنتين.",
        key_points=("تعويض الإجازات غير المستخدمة", "الحد الأقصى رصيد سنتين"),
        keywords=("موارد بشرية", "إجازات", "تعويض"),
        modified=_day("3 Aug 2026"),
    ),
)


@dataclass(frozen=True)
class SourceDocument:
    """A document an entity's timeline cites that is not one of the eight above."""

    key: str
    title: str
    path: str
    file_type: FileType
    language: str
    category: str
    modified: datetime
    text: str


SOURCES: tuple[SourceDocument, ...] = (
    SourceDocument(
        "registration",
        "Commercial registration.pdf",
        "C:/Documents/Legal/registration.pdf",
        FileType.PDF,
        "en",
        "Registrations",
        _day("12 Mar 2019"),
        "Al-Mutawa Trading Company is registered as a limited liability company.",
    ),
    SourceDocument(
        "resolution",
        "Board resolution 2022-14.pdf",
        "C:/Documents/Governance/resolution-2022-14.pdf",
        FileType.PDF,
        "en",
        "Minutes",
        _day("4 Jul 2022"),
        "Resolved that Al Mutawa Trading Co. changes its name to Al-Mutawa Trading Company.",
    ),
    SourceDocument(
        "vendor-approval",
        "Vendor approval 2021-88.pdf",
        "C:/Documents/Procurement/approval-2021-88.pdf",
        FileType.PDF,
        "en",
        "Policy",
        _day("3 Jun 2021"),
        "Approved by Noura Al-Sabah, procurement manager.",
    ),
    SourceDocument(
        "engagement",
        "Engagement letter.pdf",
        "C:/Documents/Legal/engagement-letter.pdf",
        FileType.PDF,
        "en",
        "Contracts",
        _day("14 Jan 2020"),
        "Khalid Haddad is engaged as legal counsel.",
    ),
    SourceDocument(
        "framework",
        "Framework agreement 2022.pdf",
        "C:/Documents/Contracts/framework-2022.pdf",
        FileType.PDF,
        "en",
        "Contracts",
        _day("2 Aug 2022"),
        "Gulf Logistics W.L.L. is appointed as a freight supplier.",
    ),
    SourceDocument(
        "minutes-2023",
        "Board Minutes — 11 May 2023.docx",
        "C:/Documents/Governance/minutes-2023-05-11.docx",
        FileType.DOCX,
        "en",
        "Minutes",
        _day("11 May 2023"),
        "Faisal Al-Rumaihi is elected Chair of the Board.",
    ),
    SourceDocument(
        "register",
        "السجل التجاري.pdf",
        "C:/Documents/العقود/السجل-التجاري.pdf",
        FileType.PDF,
        "ar",
        "Registrations",
        _day("12 Mar 2019"),
        "أصدرت وزارة التجارة السجل التجاري لشركة المطوع للتجارة.",
    ),
    SourceDocument(
        "regulation",
        "لائحة التسجيل.pdf",
        "C:/Documents/السياسات/لائحة-التسجيل.pdf",
        FileType.PDF,
        "ar",
        "Policy",
        _day("9 Feb 2024"),
        "حدّثت وزارة التجارة لائحة التسجيل المطبقة على العقود الجديدة.",
    ),
)


@dataclass(frozen=True)
class DemoEvent:
    date: datetime
    what: str
    source: str  # a DemoDocument or SourceDocument key
    page: int = 1


@dataclass(frozen=True)
class DemoEntity:
    key: str
    name: str
    kind: str  # PERSON | ORG | PLACE, as the extractor labels them
    aliases: tuple[str, ...]
    events: tuple[DemoEvent, ...]
    #: Documents it is mentioned in, by key.
    mentioned_in: tuple[str, ...] = ()
    related: tuple[tuple[str, str], ...] = field(default_factory=tuple)  # (entity key, how)


ENTITIES: tuple[DemoEntity, ...] = (
    DemoEntity(
        "mutawa",
        "Al-Mutawa Trading Company",
        "ORG",
        ("Al Mutawa Trading Co.", "شركة المطوع للتجارة", "AMTC"),
        (
            DemoEvent(
                _day("12 Mar 2019"), "Registered as a limited liability company", "registration"
            ),
            DemoEvent(
                _day("4 Jul 2022"),
                "Name changed from Al Mutawa Trading Co. to Al-Mutawa Trading Company",
                "resolution",
                2,
            ),
            DemoEvent(
                _day("18 Jan 2025"), "Managing director changed to Noura Al-Sabah", "audit", 41
            ),
            DemoEvent(
                _day("1 Sep 2026"), "Named as tenant on the main warehouse lease", "lease", 3
            ),
        ),
        ("msa", "lease", "audit", "minutes", "insurance"),
        (
            ("sabah", "Managing director since January 2025"),
            ("ministry", "Registration authority"),
            ("gulf", "Named together in 4 contracts"),
            ("warehouse", "Tenant since September 2026"),
        ),
    ),
    DemoEntity(
        "sabah",
        "Noura Al-Sabah",
        "PERSON",
        ("نورة الصباح", "N. Al-Sabah"),
        (
            DemoEvent(
                _day("3 Jun 2021"), "First appears as procurement manager", "vendor-approval"
            ),
            DemoEvent(
                _day("18 Jan 2025"),
                "Appointed managing director of Al-Mutawa Trading Company",
                "audit",
                41,
            ),
            DemoEvent(
                _day("12 Aug 2026"), "Granted signing authority up to 100,000", "authorisation"
            ),
        ),
        ("audit", "authorisation", "procurement"),
        (("mutawa", "Managing director"), ("haddad", "Counter-signed 6 documents")),
    ),
    DemoEntity(
        "ministry",
        "وزارة التجارة",
        "ORG",
        ("Ministry of Commerce", "MoC"),
        (
            DemoEvent(_day("12 Mar 2019"), "أصدرت السجل التجاري للشركة", "register"),
            DemoEvent(
                _day("9 Feb 2024"), "حدّثت لائحة التسجيل المطبقة على العقود الجديدة", "regulation"
            ),
        ),
        ("lease",),
        (("mutawa", "صاحبة السجل التجاري"),),
    ),
    DemoEntity(
        "haddad",
        "Khalid Haddad",
        "PERSON",
        ("خالد حداد", "K. Haddad"),
        (
            DemoEvent(_day("14 Jan 2020"), "First appears as legal counsel", "engagement"),
            DemoEvent(
                _day("14 May 2026"),
                "Named action owner for the vendor indemnity review",
                "minutes",
                2,
            ),
        ),
        ("minutes", "msa"),
        (("rumaihi", "Reports to the Board"), ("sabah", "Counter-signed 6 documents")),
    ),
    DemoEntity(
        "gulf",
        "Gulf Logistics W.L.L.",
        "ORG",
        ("Gulf Logistics", "خليج لوجستيكس"),
        (
            DemoEvent(_day("2 Aug 2022"), "First named as a freight supplier", "framework"),
            DemoEvent(_day("30 Nov 2026"), "Listed as a named insured party", "insurance", 9),
        ),
        ("insurance", "msa"),
        (("mutawa", "Named together in 4 contracts"),),
    ),
    DemoEntity(
        "warehouse",
        "Warehouse 7, Industrial Area",
        "PLACE",
        ("مستودع ٧", "Unit 7"),
        (
            DemoEvent(
                _day("1 Sep 2026"),
                "Leased to Al-Mutawa Trading Company for three years",
                "lease",
                3,
            ),
        ),
        ("lease",),
        (("mutawa", "Tenant"),),
    ),
    DemoEntity(
        "rumaihi",
        "Faisal Al-Rumaihi",
        "PERSON",
        ("فيصل الرميحي",),
        (DemoEvent(_day("11 May 2023"), "Elected Chair of the Board", "minutes-2023"),),
        ("minutes",),
        (("haddad", "Requested the indemnity summary"),),
    ),
)

#: The possible duplicate the Entities screen offers to merge or keep separate.
DUPLICATE = DemoEntity(
    "mutawa-wll",
    "Al Mutawa Trading Co. W.L.L.",
    "ORG",
    ("Al Mutawa Trading Co. WLL",),
    (DemoEvent(_day("2 Aug 2022"), "Signs the freight framework agreement", "framework"),),
    ("framework",),
)
DUPLICATE_OF = "mutawa"
DUPLICATE_REASON = (
    "Same name apart from the legal suffix; both appear in the 2022 framework agreement"
)
