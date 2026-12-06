from __future__ import annotations

import pytest

from offline_analyzer.analysis.classifier import Classifier
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import NEEDS_REVIEW
from tests.fakes import SummarizingFakeModel


def classify(model: SummarizingFakeModel, settings: Settings | None = None):  # type: ignore[no-untyped-def]
    settings = settings or Settings()
    return Classifier(model, llm=settings.llm, summary=settings.summary).classify(
        "A lease", "A lease between ACME and the tenant."
    )


def test_a_confident_answer_is_taken() -> None:
    verdict = classify(SummarizingFakeModel(category="Invoice", confidence=0.88))

    assert verdict.category == "Invoice"
    assert verdict.confidence == pytest.approx(0.88)
    assert verdict.needs_review is False


def test_an_unsure_answer_becomes_needs_review() -> None:
    verdict = classify(SummarizingFakeModel(category="Invoice", confidence=0.3))

    assert verdict.category == NEEDS_REVIEW
    assert verdict.needs_review is True


def test_the_rejected_guess_is_kept_in_the_reason() -> None:
    """A person reviewing the queue should see what the model thought, not just that
    it was unsure."""
    verdict = classify(SummarizingFakeModel(category="Invoice", confidence=0.3))

    assert "Invoice" in verdict.reason
    assert "0.30" in verdict.reason


def test_the_confidence_is_reported_even_when_rejected() -> None:
    """The number is what a person needs to judge the queue; blanking it would hide
    the difference between "nearly sure" and "no idea"."""
    verdict = classify(SummarizingFakeModel(confidence=0.42))

    assert verdict.confidence == pytest.approx(0.42)


@pytest.mark.parametrize("reply", ["not json at all", "", "[1,2]", '{"category": "X"}'])
def test_an_unreadable_reply_is_treated_as_unsure(reply: str) -> None:
    """A model that answers with nonsense must not end the import: the document is
    still filed, in the queue."""
    verdict = classify(SummarizingFakeModel(reply=reply))

    assert verdict.category == NEEDS_REVIEW
    assert verdict.confidence == 0.0


def test_a_confidence_out_of_range_is_clamped() -> None:
    """Asked for 0..1, models sometimes answer 95. Taken as certainty rather than as
    a number that beats every threshold by accident."""
    model = SummarizingFakeModel(reply='{"category":"Report","confidence":95}')

    verdict = classify(model)

    assert verdict.confidence == 1.0
    assert verdict.category == "Report"


def test_an_empty_category_is_not_accepted() -> None:
    verdict = classify(SummarizingFakeModel(reply='{"category":"  ","confidence":0.99}'))

    assert verdict.category == NEEDS_REVIEW


def test_the_configured_categories_are_offered_to_the_model() -> None:
    settings = Settings()
    settings.summary.categories = ["Contract", "Receipt"]
    model = SummarizingFakeModel()

    classify(model, settings)

    assert "Contract, Receipt" in model.prompts[0]


def test_the_threshold_is_configurable() -> None:
    settings = Settings()
    settings.summary.min_category_confidence = 0.95

    verdict = classify(SummarizingFakeModel(category="Report", confidence=0.9), settings)

    assert verdict.category == NEEDS_REVIEW, "0.9 should be too low when the bar is 0.95"


def test_needs_review_is_not_one_of_the_configured_categories() -> None:
    """It is a state, not a kind of document; a category list containing it would let
    the model file things there directly."""
    assert NEEDS_REVIEW not in Settings().summary.categories
