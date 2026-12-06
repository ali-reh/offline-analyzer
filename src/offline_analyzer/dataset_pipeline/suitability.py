"""Training-suitability rules: measured evidence in, a verdict with reasons out.

Rules are deliberately conservative and explicit. A verdict is never READY because a
dataset is large; every task names what it needs (images, labels, reference
summaries, instruction pairs, relevance judgments) and checks whether the data has it.
Thresholds are module constants so the reasoning can be read and changed in one place.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501, RUF001

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

READY, IMPROVE, NOT_READY = "READY", "READY WITH IMPROVEMENTS", "NOT READY"
_RANK = {READY: 0, IMPROVE: 1, NOT_READY: 2}

TASKS = {
    "document_ingestion": "Document ingestion",
    "ocr_evaluation": "OCR evaluation",
    "information_retrieval": "Information retrieval",
    "semantic_search": "Semantic search",
    "document_classification": "Document classification",
    "summarization": "Summarization",
    "llm_fine_tuning": "LLM fine-tuning",
}

# Thresholds (share of documents unless stated).
MAX_MALFORMED_READY = 0.01
MAX_MALFORMED_IMPROVE = 0.05
MAX_DUPLICATE_READY = 0.02
MAX_NEAR_DUP_READY = 0.05
MIN_DOCS_RETRIEVAL = 500
MIN_PER_CLASS_IMPROVE = 30  # below this a class cannot give a stable test split
MIN_PER_CLASS_READY = 200
MAX_IMBALANCE_READY = 10.0  # largest class / smallest class
MIN_WORDS_FINE_TUNING = 1_000_000


@dataclass
class Assessment:
    task: str
    verdict: str
    reasons: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    def worse(self, verdict: str, reason: str) -> None:
        if _RANK[verdict] > _RANK[self.verdict]:
            self.verdict = verdict
        self.reasons.append(reason)


def assess(m: dict[str, Any]) -> dict[str, Assessment]:
    """`m` is the metrics dictionary built by evaluation.py (all measured values)."""
    return {
        name: fn(m)
        for name, fn in (
            ("document_ingestion", _ingestion),
            ("ocr_evaluation", _ocr),
            ("information_retrieval", _retrieval),
            ("semantic_search", _semantic),
            ("document_classification", _classification),
            ("summarization", _summarization),
            ("llm_fine_tuning", _fine_tuning),
        )
    }


def _share(m: dict[str, Any], key: str) -> float:
    return m["quality"][key]["share"]


def _ingestion(m: dict[str, Any]) -> Assessment:
    a = Assessment(
        "document_ingestion",
        READY,
        evidence={
            "corrupted_files": m["quality"]["corrupted_files"]["count"],
            "malformed_share": _share(m, "malformed_records"),
            "encoding_problem_share": _share(m, "encoding_problems"),
            "documents": m["overview"]["documents"],
        },
    )
    bad = _share(m, "malformed_records") + _share(m, "encoding_problems")
    if m["quality"]["corrupted_files"]["count"]:
        a.worse(IMPROVE, f"{m['quality']['corrupted_files']['count']} file(s) could not be read.")
        a.next_steps.append("Re-download or repair the unreadable files listed under Data quality.")
    if bad > MAX_MALFORMED_IMPROVE:
        a.worse(NOT_READY, f"{bad:.1%} of records are malformed or badly encoded.")
    elif bad > MAX_MALFORMED_READY:
        a.worse(IMPROVE, f"{bad:.1%} of records are malformed or badly encoded.")
        a.next_steps.append(
            "Fix or drop the records in rejected/ marked malformed or invalid_encoding."
        )
    if not a.reasons:
        a.reasons.append(
            f"All {m['overview']['files']['supported']} supported files parsed; "
            f"{bad:.2%} malformed or badly encoded records. The cleaned set imports as-is."
        )
    a.next_steps.append(
        "Import cleaned/ through the Offline Analyzer's normal ingestion and spot-check a sample in the app."
    )
    return a


def _ocr(m: dict[str, Any]) -> Assessment:
    images = m["overview"]["files"]["image_or_pdf"]
    a = Assessment("ocr_evaluation", NOT_READY, evidence={"image_or_pdf_files": images})
    if images == 0:
        a.reasons.append(
            "The dataset is born-digital text: it has no scanned pages or images, so there is nothing to OCR "
            "and no page images to compare OCR output against."
        )
        a.next_steps.append(
            "For OCR evaluation, collect scanned pages or PDFs together with their verified transcriptions "
            "(the text here could serve as ground truth only for scans of these exact documents)."
        )
    else:
        a.reasons.append(
            "Images/PDFs are present, but no ground-truth transcriptions are paired with them."
        )
        a.next_steps.append(
            "Pair each scanned page with a verified transcription before measuring OCR accuracy."
        )
    return a


def _corpus_checks(a: Assessment, m: dict[str, Any]) -> None:
    docs = m["cleaned"]["documents"]
    dup, near = _share(m, "duplicate_documents"), _share(m, "near_duplicate_documents")
    a.evidence.update(
        {
            "cleaned_documents": docs,
            "duplicate_share": dup,
            "near_duplicate_share": near,
            "languages": m["composition"]["language"],
        }
    )
    if docs < MIN_DOCS_RETRIEVAL:
        a.worse(
            IMPROVE,
            f"Only {docs:,} documents after cleaning; ranking metrics on a corpus this small are unstable.",
        )
    if dup > MAX_DUPLICATE_READY:
        a.worse(IMPROVE, f"{dup:.1%} exact duplicates in the original data (removed in cleaned/).")
    if near > MAX_NEAR_DUP_READY:
        a.worse(
            IMPROVE,
            f"{near:.1%} of documents are near-duplicates; they crowd result lists with the same content.",
        )
        a.next_steps.append(
            "Collapse near-duplicate clusters (set filtering.drop_near_duplicates = true) or group them at query time."
        )


def _retrieval(m: dict[str, Any]) -> Assessment:
    a = Assessment("information_retrieval", READY)
    _corpus_checks(a, m)
    a.worse(
        IMPROVE,
        "The corpus can be indexed now, but there are no queries with relevance judgments, so retrieval "
        "quality cannot be measured on it.",
    )
    a.next_steps.append(
        "Write a set of real questions (e.g. 50–100) and mark which documents answer each one."
    )
    if m["composition"]["date_coverage"] >= 0.9:
        a.reasons.append(
            f"{m['composition']['date_coverage']:.0%} of documents carry a date, so time-filtered search can be tested."
        )
    return a


def _semantic(m: dict[str, Any]) -> Assessment:
    a = Assessment("semantic_search", READY)
    _corpus_checks(a, m)
    langs = m["composition"]["language"]
    main = max(langs.values()) / max(1, sum(langs.values())) if langs else 0
    a.evidence["main_language_share"] = round(main, 4)
    if main < 0.9:
        a.worse(
            IMPROVE,
            "Several languages are mixed; check that the embedding model covers each of them.",
        )
    a.worse(
        IMPROVE,
        "Embeddings can be built now, but without query/relevant-document pairs semantic search cannot be "
        "evaluated, only demonstrated.",
    )
    a.next_steps.append(
        "Create paraphrased queries per topic and record the expected documents to measure recall@k."
    )
    return a


def _classification(m: dict[str, Any]) -> Assessment:
    labels = m["labels"]
    a = Assessment(
        "document_classification",
        READY,
        evidence={"label_fields": labels["fields"], "classes": labels["distribution"]},
    )
    if not labels["fields"]:
        a.worse(
            NOT_READY,
            "No label field is configured, and none is invented here: there is nothing to train or score against.",
        )
        a.next_steps.append(
            "Name the field that holds a trustworthy category in evaluation.label_fields, or label a sample by hand."
        )
        return a
    dist = {k: v for k, v in labels["distribution"].items() if k not in ("", "None", None)}
    coverage = labels["coverage"]
    a.evidence["label_coverage"] = coverage
    if coverage < 0.95:
        a.worse(IMPROVE, f"Only {coverage:.0%} of documents have a label.")
    if not dist:
        a.worse(NOT_READY, "The label field is empty on every document.")
        return a
    smallest, largest = min(dist.values()), max(dist.values())
    ratio = largest / max(1, smallest)
    a.evidence.update(
        {"smallest_class": smallest, "largest_class": largest, "imbalance_ratio": round(ratio, 1)}
    )
    if smallest < MIN_PER_CLASS_IMPROVE:
        a.worse(
            NOT_READY
            if len([v for v in dist.values() if v >= MIN_PER_CLASS_IMPROVE]) < 2
            else IMPROVE,
            f"The smallest class has {smallest} documents — too few for a train/validation/test split "
            f"({', '.join(f'{k}: {v}' for k, v in sorted(dist.items(), key=lambda kv: kv[1])[:3])}).",
        )
        a.next_steps.append(
            "Collect more examples of the small classes or merge them before training."
        )
    elif smallest < MIN_PER_CLASS_READY:
        a.worse(
            IMPROVE, f"The smallest class has {smallest} documents; results on it will be noisy."
        )
    if ratio > MAX_IMBALANCE_READY:
        a.worse(
            IMPROVE,
            f"Classes are imbalanced (largest/smallest = {ratio:.0f}×); use stratified splits and per-class metrics.",
        )
    if labels.get("weak"):
        a.worse(
            IMPROVE,
            f"Labels in {', '.join(labels['fields'])} were assigned by a rule, not by people: "
            f"{labels['weak']}. Errors in the rule become errors in the model.",
        )
        a.next_steps.append(
            "Hand-check a random sample (e.g. 200 documents) of the labels and measure the rule's precision before training."
        )
    near = _share(m, "near_duplicate_documents")
    if near > 0.01:
        a.worse(
            IMPROVE,
            f"{near:.1%} near-duplicates: split by cluster (or by date) so copies cannot land in both train and test.",
        )
    confound = _time_confound(labels.get("by_year") or {})
    if confound:
        a.worse(IMPROVE, confound)
        a.next_steps.append(
            "Evaluate only on the years in which every class appears, or collect the missing classes for the "
            "other years, so the model cannot separate classes by period alone."
        )
    a.next_steps.append(
        "Split by date (train on older, test on newer) to measure how the model handles new events."
    )
    source = (
        f"assigned by a rule ({labels['weak']})"
        if labels.get("weak")
        else "taken from the data as published"
    )
    a.reasons.insert(
        0,
        f"{len(dist)} classes in {', '.join(labels['fields'])} ({source}); {coverage:.0%} of documents labelled; "
        f"smallest class {smallest:,}, largest {largest:,} (ratio {ratio:.1f}).",
    )
    return a


#: Below this share of a class's dated documents falling in years every class shares,
#: the label is treated as confounded with time.
MIN_SHARED_PERIOD = 0.5


def _time_confound(by_year: dict[str, dict[str, int]]) -> str | None:
    """A class whose documents mostly come from years the other classes do not cover
    can be told apart by period (wording of the day, names in the news) rather than
    by topic. Returns the reason, or None."""
    dated = {
        k: {y: n for y, n in v.items() if y not in ("unknown", "undated")}
        for k, v in by_year.items()
    }
    dated = {k: v for k, v in dated.items() if sum(v.values())}
    if len(dated) < 2:
        return None
    common = set.intersection(*(set(v) for v in dated.values()))
    worst = None
    for label, years in dated.items():
        share = sum(n for y, n in years.items() if y in common) / sum(years.values())
        if share < MIN_SHARED_PERIOD and (worst is None or share < worst[1]):
            worst = (label, share, f"{min(years)}–{max(years)}")
    if worst is None:
        return None
    spans = ", ".join(f"'{k}' {min(v)}–{max(v)}" for k, v in dated.items())
    return (
        f"Labels are confounded with time: only {worst[1]:.0%} of dated '{worst[0]}' documents come from years in "
        f"which every class appears ({spans}). A model can learn the period instead of the topic."
    )


def _summarization(m: dict[str, Any]) -> Assessment:
    a = Assessment(
        "summarization",
        NOT_READY,
        evidence={"reference_summary_field": m["labels"].get("summary_field")},
    )
    if m["labels"].get("summary_field"):
        a.verdict = IMPROVE
        a.reasons.append(
            "A summary field is configured; check that it is a real summary, not a headline."
        )
    else:
        a.reasons.append(
            "There are no reference summaries, so summaries can be generated but not scored. Titles are "
            "headlines, not summaries, and are not used as references here."
        )
        a.next_steps.append(
            "Write reference summaries for a sample (e.g. 100 documents) to evaluate summarization; "
            "the corpus itself is usable as input text."
        )
    return a


def _fine_tuning(m: dict[str, Any]) -> Assessment:
    words = m["cleaned"]["words"]
    a = Assessment("llm_fine_tuning", NOT_READY, evidence={"cleaned_words": words})
    a.reasons.append(
        "The data is raw documents with no instruction/response pairs; fine-tuning needs examples of the "
        "behaviour to learn, and none are invented here."
    )
    if words < MIN_WORDS_FINE_TUNING:
        a.reasons.append(
            f"{words:,} words is also small for continued pre-training on domain text."
        )
    if _share(m, "boilerplate_documents") > 0.3:
        a.reasons.append(
            "Much of the text repeats agency boilerplate, which a model would learn to reproduce."
        )
    a.next_steps.append(
        "Build task examples from real use (questions asked in the app and verified answers), keep a "
        "held-out set, and only then consider fine-tuning."
    )
    return a


def to_dict(assessments: dict[str, Assessment]) -> dict[str, Any]:
    return {k: asdict(v) | {"label": TASKS[k]} for k, v in assessments.items()}
