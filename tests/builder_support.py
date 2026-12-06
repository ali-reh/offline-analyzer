"""What the document builder's tests share: a scripted model, Lina's CV facts, a CV
filled from them."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.builder import library
from offline_analyzer.builder.fill import filled
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.builder.state import DocState


class ScriptedModel:
    """Answers each call with the next scripted reply (or what `reply(prompt)` says),
    and keeps every prompt it was sent."""

    name = "scripted"

    def __init__(self, replies: Sequence[Any] | Callable[[str], Any] = ()) -> None:
        self._replies = replies if callable(replies) else list(replies)
        self.prompts: list[str] = []
        self.schemas: list[dict[str, Any] | None] = []

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, Any] | None = None,
        on_token: Any = None,
        think: bool | None = None,
    ) -> str:
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        self.schemas.append(json_schema)
        if callable(self._replies):
            reply = self._replies(prompt)
        else:
            reply = self._replies.pop(0) if self._replies else "{}"
        return reply if isinstance(reply, str) else json.dumps(reply)


LINA = (
    "Lina Haddad, data analyst in Beirut, Lebanon. Email lina.haddad@example.com, phone "
    "+961 70 123 456. Experience: Data Analyst at Cedar Retail, 2021 - Present: built weekly "
    "sales dashboards in Power BI; cut report time from 2 days to 3 hours; forecasted demand "
    "for 120 stores. Junior Analyst at Byblos Bank, 2018 - 2021: cleaned loan data in SQL; "
    "automated monthly risk reports in Python; trained 5 new hires. Education: BSc Computer "
    "Science, American University of Beirut, 2018. Skills: SQL, Python, pandas, Power BI, "
    "Excel, statistics. Languages: Arabic, English, French. Certifications: Google Data "
    "Analytics, 2022."
)

LINA_VALUES: dict[str, Any] = {
    "full_name": "Lina Haddad",
    "headline": "Data Analyst",
    "email": "lina.haddad@example.com",
    "phone": "+961 70 123 456",
    "location": "Beirut, Lebanon",
    "links": None,
    "summary": (
        "Data analyst who builds Power BI dashboards and automates reports in SQL and Python."
    ),
    "experience": [
        {
            "title": "Data Analyst",
            "company": "Cedar Retail",
            "location": None,
            "dates": "2021 - Present",
            "achievements": [
                "Built weekly sales dashboards in Power BI",
                "Cut report time from 2 days to 3 hours",
                "Forecasted demand for 120 stores",
            ],
        },
        {
            "title": "Junior Analyst",
            "company": "Byblos Bank",
            "location": None,
            "dates": "2018 - 2021",
            "achievements": [
                "Cleaned loan data in SQL",
                "Automated monthly risk reports in Python",
                "Trained 5 new hires",
            ],
        },
    ],
    "education": [
        {
            "degree": "BSc Computer Science",
            "school": "American University of Beirut",
            "dates": "2018",
            "details": None,
        }
    ],
    "skills": ["SQL", "Python", "pandas", "Power BI", "Excel", "statistics"],
    "languages": ["Arabic", "English", "French"],
    "certifications": ["Google Data Analytics, 2022"],
}


def lina_cv(key: str = "cv") -> DocState:
    return filled(library.load(key), LINA_VALUES, template_name="CV")


def builder(model: Any = None) -> DocumentBuilder:
    """A builder with the estimated page count (no LibreOffice needed)."""
    return DocumentBuilder(model, counter=EstimatedPages())


def built_cv(folder: Path, model: Any = None, key: str = "cv") -> tuple[DocumentBuilder, Path]:
    """Lina's CV made by a builder whose model returns her values."""
    made = builder(ScriptedModel([LINA_VALUES]) if model is None else model)
    kind = "a two column cv" if key == "cv_two_column" else "a cv"
    result = made.make_document(f"{kind} for {LINA}", folder)
    if model is None:
        made._model = None  # the rest of the test works without a model
    return made, result.path


def long_cv() -> DocState:
    """Lina's CV with enough experience for two pages or more."""
    state = lina_cv()
    experience = state.section("experience")
    assert experience is not None
    more = []
    for n in range(6):
        entry = experience.entries[n % 2].model_copy(deep=True)
        entry.title = f"{entry.title} {n}"
        entry.bullets = [
            *entry.bullets,
            f"Led a cross-functional project for {n + 2} regional teams across the network",
        ]
        more.append(entry)
    experience.entries = [*experience.entries, *more]
    return state
