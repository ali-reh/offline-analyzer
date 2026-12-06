"""Write the document builder's template library (src/offline_analyzer/builder/library):
one JSON file per template, each checked against DocState.

    python scripts/build_template_library.py src/offline_analyzer/builder/library

The JSON files are what the app reads; change a template here and run this again.
"""

import json
import sys
from pathlib import Path

from offline_analyzer.builder.state import DocState

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)

WRITE = "write: "

CV_HINTS = {
    "full_name": "the person's full name",
    "headline": "their job title or target role, e.g. Data Analyst",
    "email": "email address",
    "phone": "phone number",
    "location": "city, country",
    "links": "LinkedIn, GitHub or portfolio link",
    "summary": WRITE + "2-3 sentences on who they are and what they offer, from the facts given",
    "experience": "jobs, newest first",
    "experience.title": "job title",
    "experience.company": "employer",
    "experience.location": "city of that job, only when the sources say where that job was "
    "(the person's home city is not the job's); else null",
    "experience.dates": "e.g. 2021 - Present",
    "experience.achievements": "what they did and achieved there, one per bullet, as given",
    "education": "degrees and schools, newest first",
    "education.degree": "degree and field",
    "education.school": "school or university",
    "education.dates": "years",
    "education.details": "grade, honours, thesis, if given",
    "skills": "one skill per item",
    "languages": "one language per item, with level if given",
    "certifications": "one certificate per item, with year if given",
}

cv_sections = [
    {"id": "summary", "title": "Summary", "kind": "text", "paragraphs": ["{{summary}}"]},
    {
        "id": "experience",
        "title": "Experience",
        "kind": "entries",
        "repeat": "experience",
        "entries": [
            {
                "title": "{{experience.title}}",
                "org": "{{experience.company}}",
                "location": "{{experience.location}}",
                "dates": "{{experience.dates}}",
                "bullets": ["{{experience.achievements}}"],
            }
        ],
    },
    {
        "id": "education",
        "title": "Education",
        "kind": "entries",
        "repeat": "education",
        "entries": [
            {
                "title": "{{education.degree}}",
                "org": "{{education.school}}",
                "dates": "{{education.dates}}",
                "text": "{{education.details}}",
            }
        ],
    },
    {
        "id": "skills",
        "title": "Skills",
        "kind": "list",
        "repeat": "skills",
        "items": ["{{skills}}"],
        "inline": True,
    },
    {
        "id": "languages",
        "title": "Languages",
        "kind": "list",
        "repeat": "languages",
        "items": ["{{languages}}"],
        "inline": True,
    },
    {
        "id": "certifications",
        "title": "Certifications",
        "kind": "list",
        "repeat": "certifications",
        "items": ["{{certifications}}"],
    },
]

LIBRARY = {
    "cv": {
        "doc_type": "cv",
        "name": "CV",
        "header": {
            "title": "{{full_name}}",
            "subtitle": "{{headline}}",
            "details": ["{{email}}", "{{phone}}", "{{location}}", "{{links}}"],
        },
        "sections": cv_sections,
        "typography": {
            "dividers": True,
            "heading_upper": True,
            "heading_size": 11.5,
            "title_size": 22,
        },
        "layout": {
            "margin_top": 1.8,
            "margin_bottom": 1.8,
            "margin_left": 2.0,
            "margin_right": 2.0,
        },
        "hints": CV_HINTS,
    },
    "cv_two_column": {
        "doc_type": "cv",
        "name": "CV (two columns)",
        "header": {"title": "{{full_name}}", "subtitle": "{{headline}}", "details": []},
        "sections": [
            {
                "id": "contact",
                "title": "Contact",
                "kind": "pairs",
                "column": "side",
                "pairs": [
                    {"label": "Email", "value": "{{email}}"},
                    {"label": "Phone", "value": "{{phone}}"},
                    {"label": "Location", "value": "{{location}}"},
                    {"label": "Links", "value": "{{links}}"},
                ],
            },
            {**cv_sections[3], "column": "side", "inline": False},
            {**cv_sections[4], "column": "side", "inline": False},
            {**cv_sections[5], "column": "side"},
            cv_sections[0],
            cv_sections[1],
            cv_sections[2],
        ],
        "typography": {
            "dividers": True,
            "heading_upper": True,
            "heading_size": 11.5,
            "body_size": 10,
            "title_size": 22,
        },
        "layout": {
            "columns": 2,
            "side_width": 0.32,
            "margin_top": 1.6,
            "margin_bottom": 1.6,
            "margin_left": 1.6,
            "margin_right": 1.6,
        },
        "hints": CV_HINTS,
    },
    "cover_letter": {
        "doc_type": "cover_letter",
        "name": "Cover letter",
        "header": {
            "title": "{{full_name}}",
            "subtitle": "",
            "details": ["{{email}}", "{{phone}}", "{{location}}"],
        },
        "sections": [
            {
                "id": "recipient",
                "title": "Recipient",
                "kind": "text",
                "hide_title": True,
                "paragraphs": [
                    "{{date}}",
                    "{{recipient_name}}",
                    "{{recipient_title}}",
                    "{{company}}",
                    "{{company_address}}",
                ],
            },
            {
                "id": "letter",
                "title": "Letter",
                "kind": "text",
                "hide_title": True,
                "paragraphs": [
                    "**Re:** Application for the {{position}} position",
                    "Dear {{recipient_name}},",
                    "{{opening}}",
                    "{{body}}",
                    "{{closing}}",
                    "Sincerely,",
                    "{{full_name}}",
                ],
            },
        ],
        "typography": {"paragraph_spacing": 8, "title_size": 18},
        "layout": {
            "margin_top": 2.2,
            "margin_bottom": 2.2,
            "margin_left": 2.4,
            "margin_right": 2.4,
        },
        "hints": {
            "full_name": "the applicant's full name",
            "email": "applicant's email",
            "phone": "applicant's phone",
            "location": "applicant's city",
            "date": "the letter's date, as given",
            "recipient_name": "the hiring manager's name, e.g. Ms. Rana Khoury; if none is given leave it empty",
            "recipient_title": "their role",
            "company": "the company applied to",
            "company_address": "its address",
            "position": "the job applied for",
            "opening": WRITE
            + "one or two sentences: the position applied for and why this company",
            "body": WRITE
            + "one paragraph: the applicant's most relevant experience and results, from the facts given",
            "closing": WRITE + "one or two sentences: availability, thanks, and the wish to meet",
        },
    },
    "letter": {
        "doc_type": "letter",
        "name": "Formal letter",
        "header": {
            "title": "{{sender_name}}",
            "subtitle": "",
            "details": ["{{sender_address}}", "{{sender_email}}", "{{sender_phone}}"],
        },
        "sections": [
            {
                "id": "recipient",
                "title": "Recipient",
                "kind": "text",
                "hide_title": True,
                "paragraphs": [
                    "{{date}}",
                    "{{recipient_name}}",
                    "{{recipient_title}}",
                    "{{recipient_organization}}",
                    "{{recipient_address}}",
                ],
            },
            {
                "id": "letter",
                "title": "Letter",
                "kind": "text",
                "hide_title": True,
                "paragraphs": [
                    "**Subject:** {{subject}}",
                    "Dear {{recipient_name}},",
                    "{{body}}",
                    "Yours sincerely,",
                ],
            },
            {
                "id": "signature",
                "title": "Signature",
                "kind": "signature",
                "hide_title": True,
                "signers": ["{{sender_name}}, {{sender_title}}"],
            },
        ],
        "typography": {"paragraph_spacing": 8, "title_size": 16},
        "layout": {
            "margin_top": 2.5,
            "margin_bottom": 2.5,
            "margin_left": 2.5,
            "margin_right": 2.5,
        },
        "hints": {
            "sender_name": "who writes",
            "sender_title": "their role",
            "sender_address": "their address",
            "date": "the date",
            "recipient_name": "who it goes to",
            "recipient_organization": "their organisation",
            "subject": "what the letter is about, in a few words",
            "body": WRITE
            + "the letter: why you write, the details, what you ask or what happens next; only facts given",
        },
    },
    "invoice": {
        "doc_type": "invoice",
        "name": "Invoice",
        "header": {
            "title": "Invoice",
            "subtitle": "{{company_name}}",
            "details": ["{{company_address}}", "{{company_email}}", "{{company_phone}}"],
        },
        "sections": [
            {
                "id": "invoice_details",
                "title": "Invoice details",
                "kind": "pairs",
                "pairs": [
                    {"label": "Invoice number", "value": "{{invoice_number}}"},
                    {"label": "Date", "value": "{{invoice_date}}"},
                    {"label": "Due date", "value": "{{due_date}}"},
                ],
            },
            {
                "id": "bill_to",
                "title": "Bill to",
                "kind": "text",
                "paragraphs": ["{{client_name}}", "{{client_address}}", "{{client_email}}"],
            },
            {
                "id": "items",
                "title": "Items",
                "kind": "table",
                "repeat": "items",
                "table": {
                    "columns": ["Description", "Quantity", "Unit price", "Amount"],
                    "rows": [
                        [
                            "{{items.description}}",
                            "{{items.quantity}}",
                            "{{items.unit_price}}",
                            "{{items.amount}}",
                        ]
                    ],
                },
            },
            {
                "id": "totals",
                "title": "Totals",
                "kind": "pairs",
                "pairs": [
                    {"label": "Subtotal", "value": "{{subtotal}}"},
                    {"label": "Tax", "value": "{{tax}}"},
                    {"label": "Total", "value": "{{total}}"},
                ],
            },
            {
                "id": "payment",
                "title": "Payment",
                "kind": "text",
                "paragraphs": ["{{payment_terms}}", "{{bank_details}}"],
            },
        ],
        "typography": {"title_size": 24},
        "hints": {
            "company_name": "who sends the invoice",
            "client_name": "who pays",
            "invoice_number": "the invoice number",
            "invoice_date": "date issued",
            "due_date": "date payment is due",
            "items": "one row per item billed",
            "items.description": "what was sold or done",
            "items.quantity": "how many",
            "items.unit_price": "price of one",
            "items.amount": "quantity x unit price",
            "subtotal": "sum of amounts",
            "tax": "tax amount or rate, if given",
            "total": "amount to pay",
            "payment_terms": "e.g. Payment within 30 days",
            "bank_details": "bank and account, if given",
        },
    },
    "meeting_notes": {
        "doc_type": "meeting_notes",
        "name": "Meeting notes",
        "header": {
            "title": "{{meeting_title}}",
            "subtitle": "Meeting notes",
            "details": ["{{date}}", "{{time}}", "{{location}}"],
        },
        "sections": [
            {
                "id": "attendees",
                "title": "Attendees",
                "kind": "list",
                "repeat": "attendees",
                "items": ["{{attendees}}"],
            },
            {
                "id": "agenda",
                "title": "Agenda",
                "kind": "list",
                "repeat": "agenda",
                "items": ["{{agenda}}"],
            },
            {
                "id": "discussion",
                "title": "Discussion",
                "kind": "text",
                "paragraphs": ["{{discussion}}"],
            },
            {
                "id": "decisions",
                "title": "Decisions",
                "kind": "list",
                "repeat": "decisions",
                "items": ["{{decisions}}"],
            },
            {
                "id": "action_items",
                "title": "Action items",
                "kind": "table",
                "repeat": "actions",
                "table": {
                    "columns": ["Action", "Owner", "Due"],
                    "rows": [["{{actions.task}}", "{{actions.owner}}", "{{actions.due}}"]],
                },
            },
            {
                "id": "next_meeting",
                "title": "Next meeting",
                "kind": "text",
                "paragraphs": ["{{next_meeting}}"],
            },
        ],
        "typography": {"title_size": 18, "bullet": "dash"},
        "hints": {
            "meeting_title": "what the meeting was, e.g. Weekly product sync",
            "discussion": WRITE + "a short summary of what was discussed, from the notes given",
            "actions": "one row per action",
            "actions.task": "what is to be done",
            "actions.owner": "who does it",
            "actions.due": "by when",
        },
    },
    "report": {
        "doc_type": "report",
        "name": "Report",
        "header": {
            "title": "{{report_title}}",
            "subtitle": "{{subtitle}}",
            "details": ["{{author}}", "{{organization}}", "{{date}}"],
        },
        "sections": [
            {"id": "summary", "title": "Summary", "kind": "text", "paragraphs": ["{{summary}}"]},
            {
                "id": "introduction",
                "title": "Introduction",
                "kind": "text",
                "paragraphs": ["{{introduction}}"],
            },
            {
                "id": "findings",
                "title": "Findings",
                "kind": "list",
                "repeat": "findings",
                "items": ["{{findings}}"],
            },
            {"id": "analysis", "title": "Analysis", "kind": "text", "paragraphs": ["{{analysis}}"]},
            {
                "id": "recommendations",
                "title": "Recommendations",
                "kind": "list",
                "repeat": "recommendations",
                "items": ["{{recommendations}}"],
            },
            {
                "id": "conclusion",
                "title": "Conclusion",
                "kind": "text",
                "paragraphs": ["{{conclusion}}"],
            },
        ],
        "typography": {"title_size": 22, "dividers": True},
        "hints": {
            "report_title": WRITE + "a short title for the report, from the request",
            "summary": WRITE + "3-4 sentences: the purpose and the main findings",
            "introduction": WRITE + "why the report was written and what it covers",
            "analysis": WRITE + "what the findings mean, from the facts given",
            "recommendations": WRITE + "2-4 recommendations that follow from the findings",
            "conclusion": WRITE + "the conclusion in 2-3 sentences",
        },
    },
    "project_proposal": {
        "doc_type": "project_proposal",
        "name": "Project proposal",
        "header": {
            "title": "{{project_title}}",
            "subtitle": "Project proposal",
            "details": ["{{prepared_by}}", "{{organization}}", "{{date}}"],
        },
        "sections": [
            {"id": "summary", "title": "Summary", "kind": "text", "paragraphs": ["{{summary}}"]},
            {"id": "problem", "title": "Problem", "kind": "text", "paragraphs": ["{{problem}}"]},
            {
                "id": "objectives",
                "title": "Objectives",
                "kind": "list",
                "repeat": "objectives",
                "items": ["{{objectives}}"],
            },
            {"id": "approach", "title": "Approach", "kind": "text", "paragraphs": ["{{approach}}"]},
            {
                "id": "timeline",
                "title": "Timeline",
                "kind": "table",
                "repeat": "timeline",
                "table": {
                    "columns": ["Phase", "Dates", "Deliverable"],
                    "rows": [
                        ["{{timeline.phase}}", "{{timeline.dates}}", "{{timeline.deliverable}}"]
                    ],
                },
            },
            {
                "id": "budget",
                "title": "Budget",
                "kind": "table",
                "repeat": "budget",
                "table": {
                    "columns": ["Item", "Cost"],
                    "rows": [["{{budget.item}}", "{{budget.cost}}"]],
                },
            },
            {
                "id": "team",
                "title": "Team",
                "kind": "list",
                "repeat": "team",
                "items": ["{{team}}"],
            },
            {
                "id": "next_steps",
                "title": "Next steps",
                "kind": "text",
                "paragraphs": ["{{next_steps}}"],
            },
        ],
        "typography": {"title_size": 22, "dividers": True},
        "hints": {
            "project_title": WRITE + "a short title for the project, from the request",
            "summary": WRITE + "what is proposed and why, 2-3 sentences",
            "problem": WRITE + "the problem or need, from the facts given",
            "objectives": WRITE + "3-5 objectives the proposal sets out, from the request's idea",
            "approach": WRITE + "how the work will be done",
            "next_steps": WRITE + "what happens next, 1-2 sentences",
        },
    },
    "certificate": {
        "doc_type": "certificate",
        "name": "Certificate",
        "header": {"title": "Certificate of {{certificate_type}}", "subtitle": "", "details": []},
        "sections": [
            {
                "id": "award",
                "title": "Award",
                "kind": "text",
                "hide_title": True,
                "paragraphs": ["This is to certify that"],
                "style": {"space_before": 30},
            },
            {
                "id": "recipient",
                "title": "Recipient",
                "kind": "text",
                "hide_title": True,
                "paragraphs": ["{{recipient_name}}"],
                "style": {"size": 26, "bold": True, "space_before": 8},
            },
            {
                "id": "achievement",
                "title": "Achievement",
                "kind": "text",
                "hide_title": True,
                "paragraphs": ["{{achievement}}", "Awarded on {{date}} by {{organization}}"],
                "style": {"space_before": 14},
            },
            {
                "id": "signature",
                "title": "Signature",
                "kind": "signature",
                "hide_title": True,
                "signers": ["{{signer_name}}, {{signer_title}}"],
                "style": {"space_before": 30},
            },
        ],
        "typography": {
            "align": "center",
            "title_align": "center",
            "title_size": 30,
            "body_size": 13,
            "paragraph_spacing": 12,
        },
        "layout": {
            "orientation": "landscape",
            "margin_top": 3.5,
            "margin_bottom": 2.5,
            "margin_left": 3,
            "margin_right": 3,
        },
        "hints": {
            "certificate_type": "e.g. Completion, Achievement, Participation",
            "achievement": "what it is awarded for, e.g. for completing the Advanced Excel course (20 hours)",
        },
    },
    "memo": {
        "doc_type": "memo",
        "name": "Memo",
        "header": {"title": "Memo", "subtitle": "", "details": []},
        "sections": [
            {
                "id": "memo_details",
                "title": "Details",
                "kind": "pairs",
                "hide_title": True,
                "pairs": [
                    {"label": "To", "value": "{{to}}"},
                    {"label": "From", "value": "{{from}}"},
                    {"label": "Date", "value": "{{date}}"},
                    {"label": "Subject", "value": "{{subject}}"},
                ],
            },
            {
                "id": "message",
                "title": "Message",
                "kind": "text",
                "hide_title": True,
                "paragraphs": ["{{body}}"],
            },
            {
                "id": "actions",
                "title": "Actions",
                "kind": "list",
                "repeat": "actions",
                "items": ["{{actions}}"],
            },
        ],
        "typography": {"title_size": 22, "dividers": True},
        "hints": {
            "body": WRITE + "the message: what, why, and what readers must do; only facts given"
        },
    },
    "internship_report": {
        "doc_type": "internship_report",
        "name": "Internship report",
        "header": {
            "title": "{{report_title}}",
            "subtitle": "Internship report",
            "details": [
                "{{student_name}}",
                "{{university}}",
                "{{company}}",
                "{{internship_dates}}",
            ],
        },
        "sections": [
            {
                "id": "acknowledgements",
                "title": "Acknowledgements",
                "kind": "text",
                "paragraphs": ["{{acknowledgements}}"],
            },
            {
                "id": "introduction",
                "title": "Introduction",
                "kind": "text",
                "paragraphs": ["{{introduction}}"],
            },
            {
                "id": "company",
                "title": "About the company",
                "kind": "text",
                "paragraphs": ["{{company_overview}}"],
            },
            {
                "id": "supervision",
                "title": "Supervision",
                "kind": "pairs",
                "pairs": [
                    {"label": "Supervisor", "value": "{{supervisor}}"},
                    {"label": "Department", "value": "{{department}}"},
                    {"label": "Academic advisor", "value": "{{academic_advisor}}"},
                ],
            },
            {
                "id": "tasks",
                "title": "Tasks and responsibilities",
                "kind": "list",
                "repeat": "tasks",
                "items": ["{{tasks}}"],
            },
            {
                "id": "skills",
                "title": "Skills gained",
                "kind": "list",
                "repeat": "skills_gained",
                "items": ["{{skills_gained}}"],
            },
            {
                "id": "challenges",
                "title": "Challenges",
                "kind": "text",
                "paragraphs": ["{{challenges}}"],
            },
            {
                "id": "conclusion",
                "title": "Conclusion",
                "kind": "text",
                "paragraphs": ["{{conclusion}}"],
            },
        ],
        "typography": {"title_size": 22, "dividers": True},
        "hints": {
            "report_title": "e.g. Internship at Cedar Retail",
            "acknowledgements": WRITE + "thanks to the people named",
            "introduction": WRITE + "the internship: where, when, the role",
            "company_overview": WRITE + "what the company does, from the facts given",
            "challenges": WRITE + "the challenges named and how they were handled",
            "conclusion": WRITE + "what the internship taught, 2-3 sentences",
        },
    },
}

for key, raw in LIBRARY.items():
    state = DocState.model_validate({"role": "template", "source_template": key, **raw}).with_ids()
    data = state.model_dump(mode="json", exclude={"id"})
    (out / f"{key}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(key, len(state.placeholders()), "fields")
