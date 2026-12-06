"""python scripts/eval_builder.py [--suites fill,fit] [--out data/eval/builder] [--limit N]

The document builder measured with the real model (Task 28): create, fill, edit-styling,
edit-structure, fit-to-pages, change-awareness chains, in-place replacement, export.

Each case runs the builder as the chat does -- the local model for what no rule reads,
LibreOffice for the pages -- in its own folder, and checks the result automatically:
the facts asked for are there, no number appears that was not given, no placeholder is
left, the page count is the one asked, the change landed, there is one file per
document. Results go one line each to `results.jsonl` (a run can be resumed), and the
pass rate of each suite to `summary.json` / `summary.md`.

The requests are made from seeded personas -- formal, casual, misspelt, Arabic and
English mixed -- so every fact a check needs is known.
"""

from __future__ import annotations

import json
import random
import re
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.builder import library, render, store
from offline_analyzer.builder.ops import unfilled
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.builder.state import PLACEHOLDER, DocState

SUITES = ("create", "fill", "edit-styling", "edit-structure", "fit", "chains", "in-place", "export")


@dataclass
class Case:
    suite: str
    id: str
    run: Callable[[DocumentBuilder, Path], list[str]]
    #: What it asks, for the report.
    said: str = ""


@dataclass
class Outcome:
    suite: str
    id: str
    said: str
    ok: bool
    problems: list[str] = field(default_factory=list)
    seconds: float = 0.0


# --- personas ------------------------------------------------------------------------------------

_FIRST = ["Lina", "Omar", "Sara", "Karim", "Maya", "Hadi", "Rana", "Fadi", "Nour", "Ziad", "Leila",
          "Sami", "Dina", "Tarek", "Yara", "Jad", "Mira", "Elie", "Hiba", "Rami", "Aya", "Bilal",
          "Carla", "Nadim", "Joelle"]  # fmt: skip
_LAST = ["Haddad", "Saad", "Khoury", "Nassar", "Aoun", "Fares", "Mansour", "Zein", "Hayek", "Salem",
         "Daher", "Rizk", "Karam", "Abboud", "Najjar"]  # fmt: skip
_CITIES = ["Beirut", "Byblos", "Tripoli", "Sidon", "Zahle", "Dubai", "Amman", "Doha"]
_ROLES: list[tuple[str, list[str], list[str]]] = [
    ("Data Analyst", ["SQL", "Python", "Power BI", "Excel", "Tableau"], ["built {n} dashboards", "cut reporting time by {p}%", "cleaned data for {n} branches"]),
    ("Registered Nurse", ["patient care", "triage", "IV therapy", "EMR systems"], ["cared for {n} patients a shift", "trained {n} new nurses", "cut medication errors by {p}%"]),
    ("Accountant", ["IFRS", "QuickBooks", "Excel", "auditing"], ["closed the books for {n} entities", "reduced late payments by {p}%", "prepared {n} tax filings"]),
    ("Software Engineer", ["Python", "Java", "Docker", "PostgreSQL", "React"], ["shipped {n} features", "cut page load time by {p}%", "mentored {n} juniors"]),
    ("Teacher", ["lesson planning", "classroom management", "Google Classroom"], ["taught {n} students", "raised exam pass rates by {p}%", "ran {n} school trips"]),
    ("Graphic Designer", ["Figma", "Illustrator", "Photoshop", "branding"], ["designed {n} brand identities", "grew social engagement by {p}%", "delivered {n} campaigns"]),
    ("Civil Engineer", ["AutoCAD", "Revit", "site supervision", "cost estimation"], ["supervised {n} sites", "cut material waste by {p}%", "managed {n} contractors"]),
    ("Marketing Specialist", ["SEO", "Google Ads", "content writing", "HubSpot"], ["ran {n} campaigns", "grew leads by {p}%", "wrote {n} blog posts"]),
    ("HR Officer", ["recruitment", "onboarding", "payroll", "labor law"], ["hired {n} people", "cut time to hire by {p}%", "ran {n} trainings"]),
    ("Pharmacist", ["dispensing", "inventory", "patient counseling"], ["served {n} patients a day", "cut stock losses by {p}%", "trained {n} assistants"]),
]  # fmt: skip
_COMPANIES = ["Cedar Retail", "Byblos Bank", "Nexa Labs", "Murex", "Zain", "Alfa Telecom", "Medco",
              "Spinneys", "Anghami", "Bank Audi", "Saint George Hospital", "IDAL", "Fransabank",
              "Touch", "Aramex"]  # fmt: skip
_SCHOOLS = ["American University of Beirut", "Lebanese American University", "Saint Joseph University",
            "Lebanese University", "Notre Dame University"]  # fmt: skip
_DEGREES = ["BSc Computer Science", "BA Business Administration", "BSc Nursing", "BE Civil Engineering",
            "BA Graphic Design", "BS Accounting", "BA Education", "PharmD Pharmacy"]  # fmt: skip
_LANGUAGES = [
    ["Arabic", "English"],
    ["Arabic", "English", "French"],
    ["Arabic", "French"],
    ["English", "Spanish"],
]


@dataclass
class Persona:
    name: str
    email: str
    phone: str
    city: str
    role: str
    jobs: list[dict[str, Any]]
    degree: str
    school: str
    year: str
    skills: list[str]
    languages: list[str]

    def facts(self) -> list[str]:
        found = [self.name, self.email, *(j["company"] for j in self.jobs), self.school]
        return found


def persona(seed: int) -> Persona:
    pick = random.Random(seed)
    first, last = _FIRST[seed % len(_FIRST)], pick.choice(_LAST)
    role, skills, wins = _ROLES[seed % len(_ROLES)]
    companies = pick.sample(_COMPANIES, 2)
    end = pick.choice([2022, 2023, 2024])
    jobs = []
    years = [(end - pick.randint(1, 3), "Present"), (end - pick.randint(5, 8), str(end))]
    for (start, stop), company in zip(years, companies, strict=True):
        achieved = [
            w.format(n=pick.randint(3, 40), p=pick.randint(10, 60)) for w in pick.sample(wins, 2)
        ]
        title = role if stop == "Present" else f"Junior {role}"
        jobs.append(
            {"title": title, "company": company, "start": str(start), "end": stop, "wins": achieved}
        )
    return Persona(
        name=f"{first} {last}",
        email=f"{first.lower()}.{last.lower()}@example.com",
        phone=f"+961 {pick.randint(70, 79)} {pick.randint(100, 999)} {pick.randint(100, 999)}",
        city=pick.choice(_CITIES),
        role=role,
        jobs=jobs,
        degree=pick.choice(_DEGREES),
        school=pick.choice(_SCHOOLS),
        year=str(int(years[1][0]) - pick.randint(0, 1)),
        skills=pick.sample(skills, min(4, len(skills))),
        languages=pick.choice(_LANGUAGES),
    )


def cv_request(p: Persona, style: str) -> str:
    jobs = "; ".join(
        f"{j['title']} at {j['company']} ({j['start']} - {j['end']}): {', '.join(j['wins'])}"
        for j in p.jobs
    )
    if style == "casual":
        first = p.jobs[0]
        return (
            f"hey can you make me a resume? im {p.name}, i work as a {p.role.lower()} in {p.city}. "
            f"email {p.email}, phone {p.phone}. right now im at {first['company']} as {first['title']} since "
            f"{first['start']}, where i {' and '.join(first['wins'])}. before that i was {p.jobs[1]['title']} at "
            f"{p.jobs[1]['company']} from {p.jobs[1]['start']} to {p.jobs[1]['end']} and {' and '.join(p.jobs[1]['wins'])}. "
            f"i studied {p.degree} at {p.school}, graduated {p.year}. skills: {', '.join(p.skills)}. "
            f"i speak {' and '.join(p.languages)}."
        )
    if style == "misspelled":
        return (
            f"creat a resumee for {p.name}, {p.role} in {p.city}. emial {p.email}, phone {p.phone}. "
            f"experiance: {jobs}. educaton: {p.degree}, {p.school}, {p.year}. skils: {', '.join(p.skills)}. "
            f"languges: {', '.join(p.languages)}."
        )
    if style == "arabic":
        return (
            f"اعمل لي سيرة ذاتية باللغة الإنجليزية. الاسم: {p.name}، {p.role}، {p.city}. البريد: {p.email}، "
            f"الهاتف: {p.phone}. الخبرة: {jobs}. التعليم: {p.degree}, {p.school}, {p.year}. "
            f"المهارات: {', '.join(p.skills)}. اللغات: {', '.join(p.languages)}."
        )
    return (
        f"Create a CV for {p.name}, {p.role} based in {p.city}. Email: {p.email}. Phone: {p.phone}. "
        f"Experience: {jobs}. Education: {p.degree}, {p.school}, {p.year}. Skills: {', '.join(p.skills)}. "
        f"Languages: {', '.join(p.languages)}."
    )


# --- checks --------------------------------------------------------------------------------------


def text_of(state: DocState) -> str:
    return render.plain_text(render.drawn(state))


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def invented_numbers(document: DocState, given: str, allowed: set[str] | None = None) -> list[str]:
    """Numbers drawn in the document that the request does not have."""
    known = _numbers(given) | _numbers(given.replace(" ", "")) | (allowed or set())
    drawn = _numbers(text_of(document))
    return sorted(n for n in drawn if n not in known and n.lstrip("0") not in known)


def one_file(folder: Path) -> list[str]:
    files = [p.name for p in folder.iterdir() if p.is_file()]
    return [] if len(files) == 1 else [f"{len(files)} files: {files}"]


def facts_missing(document: DocState, facts: list[str]) -> list[str]:
    shown = text_of(document).casefold()
    return [f"missing: {f}" for f in facts if f.casefold() not in shown]


def _done(result: Any) -> list[str]:
    """Changed -- or already as asked, and said so."""
    if result.changed or "already like that" in result.reply:
        return []
    return [f"not changed: {result.reply[:160]}"]


# --- create --------------------------------------------------------------------------------------

_CREATE_LIBRARY = {
    "cv": ["create a cv template", "I need a resume template", "cv tempalte pls", "a clean modern CV template for a fresh graduate", "اعمل لي قالب سيرة ذاتية", "template for my curriculum vitae"],
    "cv_two_column": ["two column cv template", "a resume template with a sidebar", "2 colum resume template", "cv template in two columns, modern"],
    "cover_letter": ["cover letter template", "a template for a job application letter", "covr letter template", "قالب رسالة تغطية", "a motivation letter template"],
    "letter": ["formal letter template", "a template for official letters", "letter template for the municipality", "خطاب رسمي قالب"],
    "invoice": ["invoice template", "an invioce template for my design business", "a simple bill template for clients", "قالب فاتورة"],
    "meeting_notes": ["meeting notes template", "template for meeting minutes", "a minutes template for our weekly sync", "قالب محضر اجتماع"],
    "report": ["report template", "a monthly report template", "template for a progress report", "قالب تقرير"],
    "project_proposal": ["project proposal template", "a proposal template for a new website project", "propsal template"],
    "certificate": ["certificate template", "a certificate of completion template", "template for an employee of the month award", "قالب شهادة"],
    "memo": ["memo template", "an internal memorandum template", "office memo template for all staff"],
    "internship_report": ["internship report template", "a template for my training report for university", "قالب تقرير التدريب"],
}  # fmt: skip
_CREATE_DESIGNED = [
    "a template for a rental agreement", "a lab report template", "a purchase order template",
    "a job description template", "a leave request form template", "a recommendation letter template for a student",
    "an event invitation template", "a travel itinerary template", "a weekly timesheet template",
    "an incident report template", "an expense report template", "a lesson plan template",
    "a course syllabus template", "a non-disclosure agreement template", "a price quotation template",
    "a resignation letter template", "a reference check form template", "a volunteer application form template",
    "a recipe card template", "a project status update template",
    "a gym membership form template", "a delivery note template", "a client onboarding checklist template",
    "a performance review template",
]  # fmt: skip
_CREATE_WISHES: list[tuple[str, str, Callable[[DocState], bool]]] = [
    ("a cv template with a publications section", "publications section", lambda s: s.section("publications") is not None),
    ("a cv template in Georgia font", "font Georgia", lambda s: s.typography.body_font == "Georgia"),
    ("an invoice template in landscape", "landscape", lambda s: s.layout.orientation == "landscape"),
    ("a cv template with a volunteering section and a references section", "two sections", lambda s: s.section("volunteering") is not None and s.section("references") is not None),
    ("a report template using Arial", "Arial", lambda s: s.typography.body_font == "Arial"),
    ("a cv template without the certifications section", "no certifications", lambda s: s.section("certifications") is None),
    ("a memo template in Times New Roman with narrow margins", "TNR, narrow", lambda s: s.typography.body_font == "Times New Roman" and s.layout.margin_left <= 1.3),
    ("a cover letter template on letter size paper", "Letter", lambda s: s.layout.page_size == "Letter"),
    ("a meeting notes template with dashes for bullets", "dashes", lambda s: s.typography.bullet == "dash"),
    ("a two column cv template with an awards section", "awards", lambda s: s.section("awards") is not None and s.layout.columns == 2),
]  # fmt: skip


def _create_cases() -> Iterator[Case]:
    for key, asks in _CREATE_LIBRARY.items():
        for n, said in enumerate(asks):

            def run(
                builder: DocumentBuilder, folder: Path, said: str = said, key: str = key
            ) -> list[str]:
                result = builder.create_template(said, folder)
                state = result.state
                problems = (
                    []
                    if state.source_template == key
                    else [f"template {state.source_template}, not {key}"]
                )
                problems += _template_problems(state) + one_file(folder)
                return problems

            yield Case("create", f"create-{key}-{n}", run, said)
    for key, asks in _CREATE_LIBRARY.items():
        for fmt in ("pdf", "md"):

            def run_format(
                builder: DocumentBuilder,
                folder: Path,
                said: str = asks[0],
                key: str = key,
                fmt: str = fmt,
            ) -> list[str]:
                result = builder.create_template(said, folder, fmt)
                problems = (
                    [] if result.path.suffix == f".{fmt}" else [f"a {result.path.suffix} file"]
                )
                problems += (
                    []
                    if result.state.source_template == key
                    else [f"template {result.state.source_template}"]
                )
                return problems + _template_problems(result.state) + one_file(folder)

            yield Case("create", f"create-{key}-as-{fmt}", run_format, f"{asks[0]} (as .{fmt})")
    for n, said in enumerate(_CREATE_DESIGNED):

        def run_designed(builder: DocumentBuilder, folder: Path, said: str = said) -> list[str]:
            result = builder.create_template(said, folder)
            state = result.state
            problems = _template_problems(state, minimum=3) + one_file(folder)
            if len(state.sections) < 2:
                problems.append(f"only {len(state.sections)} sections")
            return problems

        yield Case("create", f"create-designed-{n}", run_designed, said)
    for n, (said, what, check) in enumerate(_CREATE_WISHES):

        def run_wish(
            builder: DocumentBuilder,
            folder: Path,
            said: str = said,
            what: str = what,
            check: Callable[[DocState], bool] = check,
        ) -> list[str]:
            result = builder.create_template(said, folder)
            problems = _template_problems(result.state) + one_file(folder)
            if not check(result.state):
                problems.append(f"wish not applied: {what}")
            return problems

        yield Case("create", f"create-wish-{n}", run_wish, said)


def _template_problems(state: DocState, minimum: int = 5) -> list[str]:
    problems = []
    if state.role != "template":
        problems.append("not a template")
    if len(state.placeholders()) < minimum:
        problems.append(f"only {len(state.placeholders())} placeholders")
    for text in state.texts():
        bare = PLACEHOLDER.sub("", text)
        if re.search(r"\d{2,}|@", bare):
            problems.append(f"sample data: {text[:60]!r}")
            break
    if state.typography.accent is not None:
        problems.append("not plain")
    return problems


# --- fill ------------------------------------------------------------------------------------------

_STYLES = ["formal", "casual", "misspelled", "arabic"]


def _fill_cv_cases() -> Iterator[Case]:
    for seed in range(25):
        p = persona(seed)
        for style in _STYLES:
            said = cv_request(p, style)

            def run(
                builder: DocumentBuilder, folder: Path, p: Persona = p, said: str = said
            ) -> list[str]:
                result = builder.make_document(said, folder)
                state = result.state
                problems = facts_missing(state, p.facts())
                skills_shown = sum(s.casefold() in text_of(state).casefold() for s in p.skills)
                if skills_shown < len(p.skills) - 1:
                    problems.append(f"only {skills_shown}/{len(p.skills)} skills")
                problems += [f"invented number {n}" for n in invented_numbers(state, said)]
                if unfilled(render.drawn(state)):
                    problems.append("placeholders left")
                return problems + one_file(folder)

            yield Case("fill", f"fill-cv-{seed}-{style}", run, said)


_OTHER_FILLS: list[tuple[str, str, list[str]]] = [
    ("cover-1", "Write a cover letter for Omar Saad (omar.saad@example.com, +961 71 222 333) applying for the Backend Developer job at Nexa Labs. The hiring manager is Ms. Rana Khoury. Omar has 4 years of experience building payment APIs in Go at Murex and cut latency by 40%.", ["Omar Saad", "Nexa Labs", "Rana Khoury", "Backend Developer"]),
    ("cover-2", "cover letter for Sara Nassar, applying to be a Registered Nurse at Saint George Hospital. She worked 5 years at Medco in the emergency unit. email sara.nassar@example.com", ["Sara Nassar", "Saint George Hospital"]),
    ("cover-3", "write me a covering letter: Karim Aoun, accountant, applying for Senior Accountant at Bank Audi, 6 years at Fransabank doing IFRS reporting, karim.aoun@example.com", ["Karim Aoun", "Bank Audi", "Senior Accountant"]),
    ("invoice-1", "Make an invoice from Cedar Web to Byblos Bakery, invoice number INV-104, dated 3 November 2026, due 3 December 2026: website design 1 x $1200, hosting 12 months x $15.", ["Cedar Web", "Byblos Bakery", "INV-104", "1,380"]),
    ("invoice-2", "invoice for Maya Design Studio billing Zahle Hotel: logo design 2 x $300, business cards 500 x $0.20, number 2026-017, date 1 Nov 2026", ["Maya Design Studio", "Zahle Hotel", "2026-017"]),
    ("invoice-3", "فاتورة: من شركة Nour Tech إلى Saad Trading، رقم INV-9، صيانة أجهزة 3 x $50", ["Nour Tech", "Saad Trading", "INV-9"]),
    ("minutes-1", "Meeting notes for the weekly product sync on 4 November 2026 at 10:00 in Room 3. Attendees: Lina, Omar, Sara. Agenda: release date, bug triage. Decided: release on 20 November. Actions: Omar fixes the login bug by 10 November; Sara writes the release notes by 15 November.", ["Lina", "Omar", "20 November", "login bug"]),
    ("minutes-2", "minutes of the board meeting, 2 Nov 2026: present Karim Aoun, Dina Fares, Elie Rizk. we approved the 2027 budget and agreed to hire 2 engineers. Dina will post the job ads by 9 Nov.", ["Karim Aoun", "Dina Fares", "2027 budget"]),
    ("memo-1", "Write a memo to all staff from Hadi Mansour, HR Manager, dated 5 November 2026, subject: office closure. The office is closed on 22 November for maintenance; work from home that day.", ["Hadi Mansour", "22 November", "office closure"]),
    ("memo-2", "memo to the sales team from Rana Zein about the new commission plan starting 1 January 2027: 5% on all sales above $10,000", ["Rana Zein", "1 January 2027"]),
    ("certificate-1", "A certificate of completion for Yara Salem for completing the Advanced Excel course (20 hours), awarded on 30 October 2026 by IDAL Training, signed by Fadi Najjar, Director.", ["Yara Salem", "Advanced Excel", "IDAL Training", "Fadi Najjar"]),
    ("certificate-2", "employee of the month certificate for Jad Hayek, October 2026, Anghami, signed Mira Daher, CEO", ["Jad Hayek", "Anghami", "Mira Daher"]),
    ("letter-1", "A formal letter from Ziad Karam, 12 Hamra Street, Beirut, to the Beirut Municipality, subject: request for a parking permit for his shop at 12 Hamra Street, dated 5 November 2026.", ["Ziad Karam", "Beirut Municipality", "parking permit"]),
    ("letter-2", "letter from Leila Abboud to Mr. Sami Daher, Principal of Zahle High School, asking to visit the school library on 12 November with 15 students", ["Leila Abboud", "Sami Daher"]),
    ("internship-1", "Internship report for Nour Rizk, Lebanese American University, internship at Aramex from June to August 2026, supervised by Tarek Salem in the logistics department. Tasks: tracked 300 shipments a week, built a delay dashboard in Excel. Skills gained: Excel, teamwork.", ["Nour Rizk", "Aramex", "Tarek Salem", "Lebanese American University"]),
    ("proposal-1", "Project proposal: a new booking website for Zahle Hotel by Cedar Web, prepared by Elie Fares, 5 November 2026. Problem: bookings are by phone only. Objectives: online booking, payments. Budget: design $2,000, development $5,000. Timeline: design in December 2026, launch in February 2027.", ["Zahle Hotel", "Cedar Web", "Elie Fares", "2,000"]),
    ("report-1", "Monthly sales report for October 2026 by Bilal Haddad, Spinneys Byblos: sales were $120,000, up 8% on September; the bakery grew most; recommend longer weekend hours.", ["Bilal Haddad", "120,000", "October 2026"]),
]  # fmt: skip


def _fill_other_cases() -> Iterator[Case]:
    for key, said, facts in _OTHER_FILLS:

        def run(
            builder: DocumentBuilder, folder: Path, said: str = said, facts: list[str] = facts
        ) -> list[str]:
            result = builder.make_document(said, folder)
            state = result.state
            problems = facts_missing(state, facts)
            # An invoice's amounts and sums, worked out (12 x $15, 2 x $300, 500 x $0.20 ...).
            allowed = {"1380", "1380.00", "180", "600", "100", "700", "150"}
            problems += [f"invented number {n}" for n in invented_numbers(state, said, allowed)]
            if unfilled(render.drawn(state)):
                problems.append("placeholders left")
            return problems + one_file(folder)

        yield Case("fill", f"fill-{key}", run, said)


# --- edits on a CV ----------------------------------------------------------------------------------


def _cv(builder: DocumentBuilder, folder: Path, seed: int = 0) -> Path:
    """A persona's CV, made with the real model (the edit cases start from it)."""
    cached = _CV_CACHE.get(seed)
    if cached is None:
        made = builder.make_document(cv_request(persona(seed), "formal"), folder)
        _CV_CACHE[seed] = made.state.model_dump(mode="json")
        return made.path
    state = DocState.model_validate(cached)
    path = folder / f"{state.name}.docx"
    record = store.Record(state)
    record.logged("made", ["made"])
    render.write(state, path)
    store.save(path, record)
    return path


_CV_CACHE: dict[int, dict[str, Any]] = {}


def _lina(folder: Path) -> Path:
    """Lina's CV (tests/builder_support.py), as built -- the CV the deterministic edit
    cases were written for."""
    from tests.builder_support import lina_cv

    state = lina_cv()
    path = folder / f"{state.name}.docx"
    record = store.Record(state)
    record.logged("made", ["made"])
    render.write(state, path)
    store.save(path, record)
    return path


_STYLING_VAGUE: list[tuple[str, Callable[[DocState, DocState], bool]]] = [
    ("the text is too small, I can't read it", lambda b, a: a.typography.body_size > b.typography.body_size),
    ("everything looks cramped", lambda b, a: a.typography.paragraph_spacing > b.typography.paragraph_spacing or a.typography.line_height > b.typography.line_height or a.typography.section_spacing > b.typography.section_spacing),
    ("the headings are too big", lambda b, a: a.typography.heading_size < b.typography.heading_size),
    ("use a classic newspaper font", lambda b, a: a.typography.body_font in ("Times New Roman", "Georgia", "Garamond", "Cambria", "Book Antiqua")),
    ("خلي الخط أكبر شوي", lambda b, a: a.typography.body_size > b.typography.body_size),
    ("les marges sont trop grandes", lambda b, a: a.layout.margin_left < b.layout.margin_left),
    ("make my name really big", lambda b, a: a.typography.title_size > b.typography.title_size),
    ("I'd like it in Arial please", lambda b, a: a.typography.body_font == "Arial"),
    ("can the font be bigger", lambda b, a: a.typography.body_size > b.typography.body_size),
    ("too much white space between the sections", lambda b, a: a.typography.section_spacing < b.typography.section_spacing),
    ("put a bit of colour in the headings", lambda b, a: a.typography.accent is not None),
    ("no colours, keep it black", lambda b, a: a.typography.accent is None),
    ("lines between the parts would be nice", lambda b, a: a.typography.dividers is True),
    ("the bullets should be dashes", lambda b, a: a.typography.bullet == "dash"),
    ("center my name at the top", lambda b, a: a.typography.title_align == "center"),
    ("make it landscape i guess", lambda b, a: a.layout.orientation == "landscape"),
    ("switch to us letter", lambda b, a: a.layout.page_size == "Letter"),
    ("spacing between lines 1.5 please", lambda b, a: a.typography.line_height == 1.5),
    ("i want the cv in 2 colums", lambda b, a: a.layout.columns == 2),
    ("headings in capital letters", lambda b, a: a.typography.heading_upper is True),
]  # fmt: skip


def _styling_cases() -> Iterator[Case]:
    from tests.unit.test_builder_edit_styling import CASES  # the deterministic set, run for real

    def at(state: DocState, path: str) -> Any:
        if path.startswith("section:"):
            name, _, rest = path[len("section:") :].partition(".")
            target: Any = state.section(name)
        else:
            target, rest = state, path
        for part in rest.split("."):
            target = getattr(target, part)
        return target

    for n, (said, path, expected) in enumerate(CASES):

        def run(
            builder: DocumentBuilder,
            folder: Path,
            said: str = said,
            path: str = path,
            expected: Any = expected,
        ) -> list[str]:
            doc = _lina(folder)  # the cases were written for Lina's CV
            result = builder.edit(doc, said)
            if (
                "section:" in path
                and builder.state(doc).section(path.split(":")[1].split(".")[0]) is None
            ):
                return [f"no section for {path}"]
            value = at(builder.state(doc), path)
            ok = abs(value - expected) < 0.01 if isinstance(expected, float) else value == expected
            return (
                ([] if ok else [f"{path} = {value!r}, not {expected!r}"])
                + _done(result)
                + one_file(folder)
            )

        yield Case("edit-styling", f"style-{n}", run, said)
    for n, (said, check) in enumerate(_STYLING_VAGUE):

        def run_vague(
            builder: DocumentBuilder,
            folder: Path,
            said: str = said,
            check: Callable[[DocState, DocState], bool] = check,
        ) -> list[str]:
            doc = _cv(builder, folder)
            before = builder.state(doc)
            result = builder.edit(doc, said)
            after = builder.state(doc)
            problems = [] if check(before, after) else ["the change asked for is not there"]
            problems += _lost(before, after) + one_file(folder)
            return problems + _done(result)

        yield Case("edit-styling", f"style-vague-{n}", run_vague, said)


def _lost(before: DocState, after: DocState) -> list[str]:
    gone = [
        t
        for t in before.texts()
        if t.strip() and t not in after.texts() and not PLACEHOLDER.search(t)
    ]
    return [f"lost: {gone[:2]}"] if gone else []


_STRUCTURE_MODEL: list[tuple[str, Callable[[DocState, DocState], bool]]] = [
    ("I also speak German", lambda b, a: "German" in " ".join(a.texts())),
    ("add my internship at Zain as a sales intern in summer 2017", lambda b, a: "Zain" in " ".join(a.texts())),
    ("I got a new job at Anghami as Lead Analyst since March 2025", lambda b, a: "Anghami" in " ".join(a.texts()) and "March 2025" in " ".join(a.texts())),
    ("remove my first job", lambda b, a: len(_entries(a)) == len(_entries(b)) - 1),
    ("add a line to the summary saying I mentor juniors", lambda b, a: "mentor" in " ".join(a.texts()).casefold()),
    ("make the summary more punchy", lambda b, a: _summary(a) != _summary(b)),
    ("rewrite the summary to sound more confident", lambda b, a: _summary(a) != _summary(b)),
    ("put the education before the experience", lambda b, a: _order(a, "education") < _order(a, "experience")),
    ("i dont need the languages part", lambda b, a: a.section("languages") is None),
    ("add a hobbies section with chess and hiking", lambda b, a: "chess" in " ".join(a.texts()).casefold()),
    ("rename skills to Technical skills", lambda b, a: any(s.title == "Technical skills" for s in a.sections)),
    ("add a projects section about my sales dashboard project", lambda b, a: a.section("projects") is not None),
    ("my linkedin is linkedin.com/in/someone", lambda b, a: "linkedin.com/in/someone" in " ".join(a.texts())),
    ("change my job title at the top to Senior Analyst", lambda b, a: a.header.subtitle == "Senior Analyst"),
    ("add Kubernetes to my skills", lambda b, a: "Kubernetes" in " ".join(a.texts())),
    ("take Excel out of the skills", lambda b, a: "Excel" not in " ".join(s for x in a.sections if x.id == "skills" for s in x.items)),
    ("add a references section saying available on request", lambda b, a: a.section("references") is not None),
    ("shorten the summary", lambda b, a: len(_summary(a)) < len(_summary(b))),
    ("احذف قسم اللغات", lambda b, a: a.section("languages") is None),
    ("move skills to the top", lambda b, a: a.sections[0].id == "skills"),
    ("I finished a PMP certification in 2024", lambda b, a: "PMP" in " ".join(a.texts())),
    ("my phone number changed to +961 76 555 444", lambda b, a: "+961 76 555 444" in " ".join(a.texts())),
]  # fmt: skip


def _entries(state: DocState) -> list[Any]:
    section = state.section("experience")
    return section.entries if section is not None else []


def _summary(state: DocState) -> str:
    section = state.section("summary")
    return " ".join(section.paragraphs) if section is not None else ""


def _order(state: DocState, ref: str) -> int:
    for n, section in enumerate(state.sections):
        if section.id == ref:
            return n
    return 99


def _structure_cases() -> Iterator[Case]:
    from tests.unit.test_builder_edit_structure import CASES

    for n, (said, check) in enumerate(CASES):

        def run(
            builder: DocumentBuilder, folder: Path, said: str = said, check: Any = check
        ) -> list[str]:
            doc = _lina(folder)  # the cases were written for Lina's CV
            result = builder.edit(doc, said)
            return (
                ([] if check(builder.state(doc)) else ["the change is not there"])
                + one_file(folder)
                + (
                    []
                    if result.changed or not result.question
                    else [f"asked: {result.question[:100]}"]
                )
            )

        yield Case("edit-structure", f"structure-{n}", run, said)
    for n, (said, check) in enumerate(_STRUCTURE_MODEL):

        def run_model(
            builder: DocumentBuilder,
            folder: Path,
            said: str = said,
            check: Callable[[DocState, DocState], bool] = check,
        ) -> list[str]:
            doc = _cv(builder, folder, seed=0)
            before = builder.state(doc)
            result = builder.edit(doc, said)
            after = builder.state(doc)
            problems = (
                [] if check(before, after) else [f"the change is not there ({result.reply[:120]})"]
            )
            return problems + one_file(folder)

        yield Case("edit-structure", f"structure-model-{n}", run_model, said)
    # The same requests on other personas' CVs: more of the model's work.
    for seed in range(1, 4):
        for n, (said, check) in enumerate(_STRUCTURE_MODEL[:12]):

            def run_other(
                builder: DocumentBuilder,
                folder: Path,
                said: str = said,
                check: Callable[[DocState, DocState], bool] = check,
                seed: int = seed,
            ) -> list[str]:
                doc = _cv(builder, folder, seed=seed)
                before = builder.state(doc)
                result = builder.edit(doc, said)
                after = builder.state(doc)
                problems = (
                    []
                    if check(before, after)
                    else [f"the change is not there ({result.reply[:120]})"]
                )
                return problems + one_file(folder)

            yield Case("edit-structure", f"structure-model-{seed}-{n}", run_other, said)


# --- fit ---------------------------------------------------------------------------------------------


def _long_cv(
    builder: DocumentBuilder, folder: Path, seed: int, extra: int
) -> tuple[Path, DocState]:
    doc = _cv(builder, folder, seed=seed)
    state = builder.state(doc)
    experience = state.section("experience")
    if experience is not None and experience.entries:
        more = []
        for n in range(extra):
            entry = experience.entries[n % len(experience.entries)].model_copy(deep=True)
            entry.title = f"{entry.title} ({n + 1})"
            entry.bullets = [
                *entry.bullets,
                f"Led a cross-functional initiative with {n + 3} teams across the region",
            ]
            more.append(entry)
        experience.entries = [*experience.entries, *more]
    record = store.load(doc)
    assert record is not None
    record.state = state
    render.write(state, doc)
    store.save(doc, record)
    return doc, state


def _fit_cases() -> Iterator[Case]:
    from tests.unit.test_builder_fit import ONE_PAGE, TWO_PAGES

    asks = [(s, 1) for s in ONE_PAGE] + [(s, 2) for s in TWO_PAGES]
    n = 0
    for seed in range(4):
        for extra in (3, 6):
            for said, target in asks[(seed * 7) % len(asks) :][:13]:

                def run(
                    builder: DocumentBuilder,
                    folder: Path,
                    said: str = said,
                    target: int = target,
                    seed: int = seed,
                    extra: int = extra,
                ) -> list[str]:
                    doc, before = _long_cv(builder, folder, seed, extra + (4 if target == 2 else 0))
                    counter = builder._counter
                    assert counter is not None
                    pages_before = counter.pages(before)
                    result = builder.edit(doc, said)
                    after = builder.state(doc)
                    pages = counter.pages(after)
                    problems = _lost(before, after) + one_file(folder)
                    if after.typography.body_size < 9:
                        problems.append(f"font {after.typography.body_size} pt")
                    if pages > target:
                        if (
                            result.fit is None
                            or result.fit.fits
                            or "without removing content" not in result.reply
                        ):
                            problems.append(f"{pages} pages after (was {pages_before}), not said")
                    return problems

                yield Case("fit", f"fit-{n}", run, f"{said} (CV {seed}, +{extra} jobs)")
                n += 1


# --- chains ------------------------------------------------------------------------------------------


Step = Callable[[DocState, DocState], bool]


def _ids(state: DocState) -> list[str]:
    return [s.id for s in state.sections]


def _words_in(state: DocState) -> str:
    return " ".join(state.texts())


#: The chain's steps, each checked against the document just before it: relative
#: changes ("a bit smaller") are measured from where it was, whatever came first.
CHAIN_STEPS: list[tuple[str, Step]] = [
    ("make the font Georgia", lambda b, a: a.typography.body_font == "Georgia"),
    ("font size 11", lambda b, a: a.typography.body_size == 11),
    (
        "make the headings a bit bigger",
        lambda b, a: a.typography.heading_size == b.typography.heading_size + 0.5,
    ),
    (
        "move skills above experience",
        lambda b, a: (
            _ids(a).index("skills") < _ids(a).index("experience")
            if "experience" in _ids(a)
            else True
        ),
    ),
    (
        "rename summary to Profile",
        lambda b, a: any(s.title == "Profile" for s in a.sections) or b.section("summary") is None,
    ),
    ("add Tableau to skills", lambda b, a: "Tableau" in _words_in(a)),
    ("margins 1.5 cm", lambda b, a: a.layout.margin_left == 1.5),
    (
        "tighter spacing",
        lambda b, a: (
            a.typography.paragraph_spacing < b.typography.paragraph_spacing
            or b.typography.paragraph_spacing <= 0.5
        ),
    ),
    ("use dashes for bullets", lambda b, a: a.typography.bullet == "dash"),
    ("make the headings navy", lambda b, a: a.typography.accent == "#1F3864"),
    ("remove the certifications section", lambda b, a: a.section("certifications") is None),
    (
        "add a section called Volunteering",
        lambda b, a: any(s.title == "Volunteering" for s in a.sections),
    ),
    (
        "change Beirut to Dubai",
        lambda b, a: "Dubai" in _words_in(a) and "Beirut" not in _words_in(a),
    ),
    ("center the name", lambda b, a: a.typography.title_align == "center"),
    (
        "make the font a bit smaller",
        lambda b, a: a.typography.body_size == max(6.0, b.typography.body_size - 0.5),
    ),
    ("two columns", lambda b, a: a.layout.columns == 2),
    (
        "put languages in the sidebar",
        lambda b, a: a.section("languages") is not None and a.section("languages").column == "side",
    ),  # type: ignore[union-attr]
    ("line spacing 1.2", lambda b, a: a.typography.line_height == 1.2),
    (
        "remove Excel from skills",
        lambda b, a: (
            "Excel" not in " ".join(a.section("skills").items if a.section("skills") else [])
        ),
    ),  # type: ignore[union-attr]
    ("letter size", lambda b, a: a.layout.page_size == "Letter"),
    (
        "make the name stand out",
        lambda b, a: (
            a.typography.title_size == min(72.0, b.typography.title_size + 4)
            and a.typography.title_bold
        ),
    ),
    ("single column", lambda b, a: a.layout.columns == 1),
    ("black and white please", lambda b, a: a.typography.accent is None),
    ("move education to the top", lambda b, a: _ids(a)[0] == "education"),
    (
        "set the headline to Senior Data Analyst",
        lambda b, a: a.header.subtitle == "Senior Data Analyst",
    ),
]
_MODEL_STEPS: list[tuple[str, Step]] = [
    ("I also speak Spanish", lambda b, a: "Spanish" in _words_in(a)),
    (
        "make the summary shorter",
        lambda b, a: (
            len(" ".join(a.section("summary").paragraphs))
            < len(" ".join(b.section("summary").paragraphs))
            if a.section("summary") and b.section("summary")
            else True
        ),
    ),  # type: ignore[union-attr]
    (
        "add a hobbies section with photography",
        lambda b, a: "photography" in _words_in(a).casefold(),
    ),
    ("what did you change?", lambda b, a: a.model_dump() == b.model_dump()),
    ("undo", lambda b, a: "photography" not in _words_in(a).casefold()),
]


def _chain_cases() -> Iterator[Case]:
    """Five chains of 25-27 edits on Lina's CV, in five orders, each step checked
    against the document just before it."""
    for chain in range(5):
        steps = CHAIN_STEPS[chain * 3 :] + CHAIN_STEPS[: chain * 3]
        steps = steps[:17] + _MODEL_STEPS[: 3 if chain % 2 else 5] + steps[17:]
        for n in range(len(steps)):

            def run(
                builder: DocumentBuilder,
                folder: Path,
                chain: int = chain,
                upto: int = n,
                steps: list[Any] = steps,
            ) -> list[str]:
                if upto == 0 or _CHAIN_STATE.get((chain, upto - 1)) is None:
                    doc = _lina(folder)
                    for said, _ in steps[:upto]:
                        builder.edit(doc, said)
                else:
                    doc = Path(_CHAIN_STATE[(chain, upto - 1)])
                said, check = steps[upto]
                before = builder.state(doc)
                result = builder.edit(doc, said)
                after = builder.state(doc)
                _CHAIN_STATE[(chain, upto)] = str(doc)
                problems = (
                    []
                    if check(before, after)
                    else [f"step {upto + 1} {said!r} not there ({result.reply[:100]})"]
                )
                return problems + _lost_unasked(before, after, said) + one_file(doc.parent)

            yield Case("chains", f"chain-{chain}-step-{n + 1}", run, steps[n][0])


def _lost_unasked(before: DocState, after: DocState, said: str) -> list[str]:
    """Words gone that the step did not ask to remove or change."""
    if re.search(r"remove|undo|change|rename|shorter|set the headline", said):
        return []
    return _lost(before, after)


_CHAIN_STATE: dict[tuple[int, int], str] = {}


# --- in place ----------------------------------------------------------------------------------------


def _in_place_cases() -> Iterator[Case]:
    edits = [
        "make the font Georgia",
        "make the headings a bit bigger",
        "tighter spacing",
        "add a section called Notes",
        "undo",
    ]
    for key in library.names():
        for fmt in ("docx", "pdf", "md", "html"):

            def run(
                builder: DocumentBuilder, folder: Path, key: str = key, fmt: str = fmt
            ) -> list[str]:
                made = builder.create_template(f"a {key.replace('_', ' ')} template", folder, fmt)
                path, first = made.path, made.state.id
                problems: list[str] = []
                for said in edits:
                    result = builder.edit(path, said)
                    if result.path != path:
                        problems.append(f"{said!r} moved it to {result.path.name}")
                if builder.state(path).id != first:
                    problems.append("a new id")
                return problems + one_file(folder)

            yield Case("in-place", f"in-place-{key}-{fmt}", run, f"{key} as .{fmt}, 5 edits")
        for target in ("pdf", "md"):

            def run_convert(
                builder: DocumentBuilder, folder: Path, key: str = key, target: str = target
            ) -> list[str]:
                made = builder.create_template(f"a {key.replace('_', ' ')} template", folder)
                moved = builder.convert(made.path, target).path
                back = builder.convert(moved, "docx").path
                problems = [] if builder.state(back).id == made.state.id else ["a new id"]
                return problems + one_file(folder)

            yield Case(
                "in-place",
                f"in-place-{key}-to-{target}-and-back",
                run_convert,
                f"{key}: .docx -> .{target} -> .docx",
            )
        for said in ("make it styled", "make it one page", "rename the first section to Overview"):

            def run_more(
                builder: DocumentBuilder, folder: Path, key: str = key, said: str = said
            ) -> list[str]:
                made = builder.create_template(f"a {key.replace('_', ' ')} template", folder)
                if said == "make it styled":
                    result = builder.restyle(made.path, "styled")
                else:
                    if said.startswith("rename"):
                        said = f"rename {made.state.sections[0].title} to Overview"
                    result = builder.edit(made.path, said)
                problems = [] if result.path == made.path else [f"moved to {result.path.name}"]
                return problems + one_file(folder)

            slug = "-".join(said.split()[:3])
            yield Case("in-place", f"in-place-{key}-{slug}", run_more, f"{key}: {said}")
    for seed in range(1):

        def run_mixed(builder: DocumentBuilder, folder: Path, seed: int = seed) -> list[str]:
            doc = _cv(builder, folder, seed=seed)
            first = builder.state(doc).id
            problems: list[str] = []
            for said in (
                "I also speak German",
                "make the font Georgia",
                "make the summary shorter",
                "make it one page",
                "undo",
                "two columns",
                "add Tableau to skills",
                "what did you change?",
                "redo",
                "now as a pdf",
            ):
                result = (
                    builder.convert(doc, "pdf")
                    if said == "now as a pdf"
                    else builder.edit(doc, said)
                )
                doc = result.path
            if builder.state(doc).id != first:
                problems.append("a new id")
            return problems + one_file(folder)

        yield Case(
            "in-place",
            f"in-place-cv-{seed}-ten-mixed",
            run_mixed,
            "a CV: ten mixed edits, then as a PDF",
        )


# --- export ------------------------------------------------------------------------------------------


def _export_cases() -> Iterator[Case]:
    for seed in range(9):
        for fmt in ("docx", "pdf", "md", "html", "txt"):

            def run(
                builder: DocumentBuilder, folder: Path, seed: int = seed, fmt: str = fmt
            ) -> list[str]:
                doc = _cv(builder, folder / "chat", seed=seed)
                p = persona(seed)
                copy = builder.export(doc, fmt, folder / "out")
                text = _read(copy)
                problems = [
                    f"missing: {f}"
                    for f in (p.name, p.jobs[0]["company"], p.school)
                    if f not in text
                ]
                if "{{" in text:
                    problems.append("placeholder in the export")
                return problems + one_file(folder / "chat")

            yield Case("export", f"export-cv-{seed}-{fmt}", run, f"CV {seed} as .{fmt}")
    for key in library.names():
        for fmt in ("docx", "pdf", "md", "html", "txt"):

            def run_template(
                builder: DocumentBuilder, folder: Path, key: str = key, fmt: str = fmt
            ) -> list[str]:
                made = builder.create_template(
                    f"a {key.replace('_', ' ')} template", folder / "chat"
                )
                copy = builder.export(made.path, fmt, folder / "out")
                text = _read(copy)
                title = made.state.header.title
                return [] if title.split()[0] in text else [f"title {title!r} not in the .{fmt}"]

            yield Case("export", f"export-{key}-{fmt}", run_template, f"{key} template as .{fmt}")


def _read(path: Path) -> str:
    if path.suffix == ".docx":
        from docx import Document

        document = Document(str(path))
        cells = [c.text for t in document.tables for r in t.rows for c in r.cells]
        return "\n".join([p.text for p in document.paragraphs] + cells)
    if path.suffix == ".pdf":
        import pymupdf

        opened = pymupdf.open
        with opened(str(path)) as pdf:  # type: ignore[no-untyped-call]
            return "\n".join(page.get_text() for page in pdf)
    return path.read_text(encoding="utf-8")


# --- running -----------------------------------------------------------------------------------------


def cases(suites: tuple[str, ...] = SUITES) -> list[Case]:
    makers: dict[str, Callable[[], Iterator[Case]]] = {
        "create": _create_cases,
        "fill": lambda: iter([*_fill_cv_cases(), *_fill_other_cases()]),
        "edit-styling": _styling_cases,
        "edit-structure": _structure_cases,
        "fit": _fit_cases,
        "chains": _chain_cases,
        "in-place": _in_place_cases,
        "export": _export_cases,
    }
    return [case for suite in suites for case in makers[suite]()]


def run(
    builder: DocumentBuilder,
    out: Path,
    suites: tuple[str, ...] = SUITES,
    *,
    limit: int | None = None,
    only: set[str] | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, dict[str, Any]]:
    """Run the cases not yet in `out/results.jsonl`, then write the summary."""
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    done = (
        {
            json.loads(line)["id"]
            for line in results.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        if results.is_file()
        else set()
    )
    todo = [c for c in cases(suites) if c.id not in done and (only is None or c.id in only)]
    if limit is not None:
        todo = todo[:limit]
    log(f"{len(todo)} cases to run ({len(done)} done before)")
    for n, case in enumerate(todo, 1):
        folder = out / "work" / case.id
        if folder.exists():
            import shutil

            shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        try:
            problems = case.run(builder, folder)
        except Exception as exc:  # noqa: BLE001 -- a crash is a failed case, reported
            problems = [
                f"crashed: {type(exc).__name__}: {exc}"[:300],
                traceback.format_exc()[-400:],
            ]
        outcome = Outcome(
            case.suite,
            case.id,
            case.said[:300],
            not problems,
            problems,
            round(time.monotonic() - started, 1),
        )
        with results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(outcome.__dict__, ensure_ascii=False) + "\n")
        log(
            f"[{n}/{len(todo)}] {case.id}: {'ok' if outcome.ok else 'FAIL ' + '; '.join(problems)[:200]} ({outcome.seconds}s)"
        )
    return summary(out)


def summary(out: Path) -> dict[str, dict[str, Any]]:
    rows = [
        json.loads(line)
        for line in (out / "results.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_suite: dict[str, dict[str, Any]] = {}
    for suite in SUITES:
        mine = [r for r in rows if r["suite"] == suite]
        if not mine:
            continue
        passed = sum(r["ok"] for r in mine)
        by_suite[suite] = {
            "run": len(mine),
            "passed": passed,
            "rate": round(100 * passed / len(mine), 1),
            "seconds": round(sum(r["seconds"] for r in mine)),
            "failures": [
                {"id": r["id"], "said": r["said"][:120], "problems": r["problems"][:3]}
                for r in mine
                if not r["ok"]
            ],
        }
    (out / "summary.json").write_text(
        json.dumps(by_suite, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    lines = ["| Suite | Run | Passed | Rate | Time |", "|---|---|---|---|---|"]
    for suite, s in by_suite.items():
        lines.append(f"| {suite} | {s['run']} | {s['passed']} | {s['rate']}% | {s['seconds']} s |")
    for suite, s in by_suite.items():
        if s["failures"]:
            lines.append(f"\n## {suite}: failures\n")
            lines.extend(
                f"- `{f['id']}` {f['said']!r}: {'; '.join(f['problems'])[:300]}"
                for f in s["failures"]
            )
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return by_suite


def main() -> None:
    import argparse
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the tests' tables
    parser = argparse.ArgumentParser(
        description="The document builder, measured with the real model."
    )
    parser.add_argument(
        "--suites", default=",".join(SUITES), help="comma-separated: " + ", ".join(SUITES)
    )
    parser.add_argument("--out", type=Path, default=Path("data/eval/builder"))
    parser.add_argument("--limit", type=int, default=None, help="at most this many cases this run")
    parser.add_argument("--think", action="store_true", help="let the model reason first (slower)")
    parser.add_argument("--only", default="", help="comma-separated case ids: run just these")
    args = parser.parse_args()

    from offline_analyzer.bootstrap import _with_model
    from offline_analyzer.builder.measure import best_counter
    from offline_analyzer.config.settings import get_settings
    from offline_analyzer.llm.factory import build_language_model
    from offline_analyzer.templates.pdf_converter import LibreOfficeConverter

    settings = get_settings()
    model = build_language_model(_with_model(settings, settings.templates.model))
    builder = DocumentBuilder(
        model,
        counter=best_counter(settings.templates.soffice_path),
        converter=LibreOfficeConverter(settings.templates.soffice_path),
        think=args.think,
    )
    suites = tuple(s.strip() for s in args.suites.split(",") if s.strip())

    def log(line: str) -> None:
        print(line, flush=True)

    only = {c.strip() for c in args.only.split(",") if c.strip()} or None
    result = run(builder, args.out, suites, limit=args.limit, only=only, log=log)
    for suite, s in result.items():
        log(f"{suite}: {s['passed']}/{s['run']} ({s['rate']}%)")


if __name__ == "__main__":
    main()
