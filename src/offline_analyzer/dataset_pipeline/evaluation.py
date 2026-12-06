"""Pre-training dataset evaluation: what the data is, how good it is, and what it is
(and is not) fit for -- before any model is trained.

It reuses the cleaning pipeline for the cleaned/ and rejected/ sets, then reads the
originals once more to measure composition and quality. Measured values and
estimates are kept apart: every heuristic count carries `"measured": false`.

Nothing here trains a model or writes to the original files.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501, RUF001

from __future__ import annotations

import json
import shutil
import time
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from offline_analyzer.processing.language import detect

from .cleaning import clean_text, count_words
from .config import PipelineConfig
from .discovery import read_records
from .inspection import is_missing
from .pipeline import RunResult, run
from .quality import (
    _SEPARATOR_LINE,
    BoilerplateCounter,
    find_near_duplicates,
    looks_incomplete,
    ocr_artifact_score,
)
from .statistics import Distribution, pct
from .suitability import IMPROVE, NOT_READY, READY, TASKS, assess, to_dict

LENGTH_BUCKETS = [
    ("<50 words", 0, 50),
    ("50–99", 50, 100),
    ("100–199", 100, 200),
    ("200–499", 200, 500),
    ("500–999", 500, 1000),
    ("1000+", 1000, 10**12),
]
OCR_ARTIFACT_THRESHOLD = 0.15
ARCHIVES = (".zip", ".gz", ".bz2", ".xz", ".7z", ".rar", ".tar")
IMAGE_OR_PDF = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")


@dataclass
class Evaluation:
    metrics: dict[str, Any]
    suitability: dict[str, Any]
    recommendation: dict[str, Any]
    run: RunResult
    output_dir: Path


def _q(count: int, total: int, measured: bool = True, note: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {
        "count": count,
        "share": round(count / total, 4) if total else 0.0,
        "percent": pct(count, total),
        "measured": measured,
    }
    if note:
        d["note"] = note
    return d


def _bucket(words: int) -> str:
    return next(name for name, lo, hi in LENGTH_BUCKETS if lo <= words < hi)


def _year(value: Any) -> str:
    s = str(value or "").strip()
    return s[:4] if len(s) >= 4 and s[:4].isdigit() else "unknown"


def _source(value: Any) -> str:
    s = str(value or "").strip()
    if not s:
        return "unknown"
    host = urlparse(s).netloc
    return host or s[:60]


def _compressed_size(paths: list[Path]) -> tuple[int, str]:
    archives = [p for p in paths if p.suffix.lower() in ARCHIVES]
    if archives:
        return sum(p.stat().st_size for p in archives), "size of the archive files as downloaded"
    comp = zlib.compressobj(6)
    total = 0
    for p in paths:
        with p.open("rb") as handle:
            while chunk := handle.read(1 << 20):
                total += len(comp.compress(chunk))
    total += len(comp.flush())
    return total, "measured: all files deflate-compressed (zip level 6) as one stream"


def evaluate(
    config: PipelineConfig, input_dir: Path, output_dir: Path, *, overwrite: bool = False
) -> Evaluation:
    ev = config.evaluation
    config.output.overwrite_output = overwrite or config.output.overwrite_output
    result = run(config, input_dir, output_dir)
    files = result.files
    supported = [f for f in files if f.format]
    readable = [f for f in supported if f.readable]

    if ev.copy_originals:
        for f in files:
            dest = output_dir / "original" / f.relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f.path, dest)  # a copy; the source is only read

    rejected: dict[str, str] = {}
    for rf in (output_dir / "rejected").rglob("*.rejected.jsonl"):
        with rf.open(encoding="utf-8") as handle:
            for line in handle:
                d = json.loads(line)
                rejected[f"{d['file']}#{d['index']}"] = d["reason"]

    # ---- one streaming pass over the originals ----
    docs = 0
    records = 0
    malformed = enc_problem_records = invalid = empty = 0
    words_o, chars_o, bytes_o = Distribution(), Distribution(), Distribution()
    words_c, chars_c, bytes_c = Distribution(), Distribution(), Distribution()
    comp: dict[str, Counter[str]] = {
        k: Counter() for k in ("document_type", "language", "source", "category", "year", "length")
    }
    comp_c: dict[str, Counter[str]] = {
        k: Counter() for k in ("category", "year", "language", "length")
    }
    meta_present: Counter[str] = Counter()
    structured = 0
    missing_meta_docs = 0
    mixed_script = 0
    incomplete = ocr_bad = 0
    irrelevant = 0
    boiler = BoilerplateCounter()
    texts_for_near: list[tuple[str, str]] = []
    labels: Counter[str] = Counter()
    label_years: dict[str, Counter[str]] = {}
    labelled = 0
    dates = 0
    seen_exact: set[int] = set()
    exact_dups = 0
    kw = [k.casefold() for k in ev.relevance_keywords]
    meta_fields = sorted(
        {
            *config.records.required_metadata,
            *[x for x in (ev.category_field, ev.date_field, ev.source_field) if x],
            *ev.label_fields,
        }
    )

    for item in readable:
        for rec in read_records(item, config):
            records += 1
            loc = f"{rec.file}#{rec.index}"
            if rec.malformed is not None or rec.text is None:
                malformed += 1
                continue
            if rec.encoding_errors:
                enc_problem_records += 1
            text = clean_text(rec.text, config.cleaning).text
            fields = rec.fields or {}
            if rejected.get(loc) == "invalid_encoding":
                invalid += 1
            if not text.strip():
                empty += 1
                continue
            docs += 1
            key = hash(" ".join(text.casefold().split()))
            if key in seen_exact:
                exact_dups += 1
            seen_exact.add(key)
            w = count_words(text)
            raw = rec.text
            words_o.add(count_words(raw))
            chars_o.add(len(raw))
            bytes_o.add(len(raw.encode("utf-8")))
            guess = detect(text)
            lang = guess.language or "undetermined"
            if guess.is_mixed:
                mixed_script += 1
            cat = str(fields.get(ev.category_field)) if ev.category_field else "—"
            if ev.category_field and is_missing(fields.get(ev.category_field)):
                cat = "(none)"
            year = _year(fields.get(ev.date_field)) if ev.date_field else "unknown"
            if year != "unknown":
                dates += 1
            comp["document_type"][
                f"{item.format}"
                + (f" · {rec.text_source}" if rec.text_source not in (None, "file") else "")
            ] += 1
            comp["language"][lang] += 1
            comp["source"][
                _source(fields.get(ev.source_field)) if ev.source_field else item.relative
            ] += 1
            comp["category"][cat] += 1
            comp["year"][year] += 1
            comp["length"][_bucket(w)] += 1
            if rec.fields is not None:
                structured += 1
                missing_here = False
                for name in meta_fields:
                    if not is_missing(fields.get(name)):
                        meta_present[name] += 1
                    elif (
                        name in config.records.required_metadata
                        or name in ev.label_fields
                        or name == ev.date_field
                    ):
                        missing_here = True
                missing_meta_docs += missing_here
            for lf in ev.label_fields:
                v = fields.get(lf)
                if not is_missing(v):
                    labels[str(v)] += 1
                    label_years.setdefault(str(v), Counter())[year] += 1
            if ev.label_fields and any(not is_missing(fields.get(lf)) for lf in ev.label_fields):
                labelled += 1
            if looks_incomplete(text):
                incomplete += 1
            if ocr_artifact_score(text) > OCR_ARTIFACT_THRESHOLD:
                ocr_bad += 1
            if kw and not any(k in text.casefold() for k in kw):
                irrelevant += 1
            texts_for_near.append((loc, text))
            if loc not in rejected:
                words_c.add(w)
                chars_c.add(len(text))
                bytes_c.add(len(text.encode("utf-8")))
                comp_c["category"][cat] += 1
                comp_c["year"][year] += 1
                comp_c["language"][lang] += 1
                comp_c["length"][_bucket(w)] += 1
                boiler.add(text)

    near = find_near_duplicates(texts_for_near, ev.near_duplicate_threshold)
    exact_texts: dict[int, str] = {}
    near_only = 0
    for loc, text in texts_for_near:
        k = hash(" ".join(text.casefold().split()))
        if loc in near.duplicate_of and k not in exact_texts:
            near_only += 1
        exact_texts.setdefault(k, loc)
    texts_for_near.clear()

    bp = boiler.report(ev.boilerplate_min_share)
    bp_lines = {t["line"] for t in bp["top"]}
    bp_docs = 0
    if bp_lines:
        for item in readable:
            for rec in read_records(item, config):
                loc = f"{rec.file}#{rec.index}"
                if rec.malformed is None and rec.text and loc not in rejected:
                    lines = {
                        (
                            "=== (separator line)"
                            if _SEPARATOR_LINE.match(ln.strip())
                            else ln.strip()
                        )[:160]
                        for ln in clean_text(rec.text, config.cleaning).text.split("\n")
                    }
                    bp_docs += bool(lines & bp_lines)
    bp["documents_with_boilerplate_estimate"] = bp_docs

    corrupted = [f for f in supported if not f.readable]
    enc_files = [
        f for f in readable if f.error and ("not UTF-8" in f.error or "invalid UTF-8" in f.error)
    ]
    all_paths = [f.path for f in files]
    compressed, compressed_how = _compressed_size(all_paths)
    uncompressed = sum(f.size_bytes for f in files)
    totals = result.totals()
    kept = totals.get("kept", 0)
    mtimes = [f.path.stat().st_mtime for f in files] or [time.time()]
    o_w, o_c, o_b = words_o.summary(), chars_o.summary(), bytes_o.summary()
    c_w, c_c, c_b = words_c.summary(), chars_c.summary(), bytes_c.summary()
    clean_files = [p for p in (output_dir / "cleaned").rglob("*") if p.is_file()]

    m: dict[str, Any] = {
        "overview": {
            "dataset_name": ev.dataset_name or input_dir.name,
            "dataset_source": ev.dataset_source or "not stated (set evaluation.dataset_source)",
            "download_date": ev.download_date
            or f"{time.strftime('%Y-%m-%d', time.localtime(min(mtimes)))} to {time.strftime('%Y-%m-%d', time.localtime(max(mtimes)))} (file modification times)",
            "files": {
                "total": len(files),
                "supported": len(supported),
                "unsupported": len(files) - len(supported),
                "readable": len(readable),
                "image_or_pdf": sum(f.path.suffix.lower() in IMAGE_OR_PDF for f in files),
                "formats": dict(
                    Counter((f.format or f.path.suffix.lower() or "none") for f in files)
                ),
            },
            "compressed_bytes": compressed,
            "compressed_how": compressed_how,
            "uncompressed_bytes": uncompressed,
            "documents": docs,
            "records": records,
            "words": o_w["total"],
            "characters": o_c["total"],
            "document_size_bytes": o_b,
            "document_words": o_w,
            "intended_task": ev.intended_task or "not stated",
        },
        "composition": {k: dict(v.most_common()) for k, v in comp.items()},
        "composition_cleaned": {k: dict(v.most_common()) for k, v in comp_c.items()},
        "quality": {
            "empty_documents": _q(empty, records),
            "duplicate_documents": _q(
                exact_dups, docs, note="exact, after whitespace/case normalisation"
            ),
            "near_duplicate_documents": _q(
                near_only,
                docs,
                note=f"MinHash word 5-grams, similarity ≥ {ev.near_duplicate_threshold}; "
                f"{near.clusters} clusters; exact copies not counted again",
            ),
            "missing_metadata": _q(
                missing_meta_docs,
                structured,
                note=f"fields checked: {', '.join(meta_fields) or 'none'}",
            ),
            "invalid_records": _q(
                invalid,
                records,
                note="replacement characters, control characters or mojibake above filtering.max_invalid_char_ratio",
            ),
            "corrupted_files": _q(len(corrupted), len(supported)),
            "encoding_problems": _q(
                enc_problem_records + sum(1 for _ in enc_files),
                records,
                note=f"{len(enc_files)} non-UTF-8 file(s); records containing undecodable bytes",
            ),
            "malformed_records": _q(
                malformed, records, note="JSON/CSV that could not be parsed, or no text field"
            ),
            "incomplete_documents": _q(
                incomplete,
                docs,
                measured=False,
                note="estimate: ends without closing punctuation or with a truncation mark",
            ),
            "irrelevant_content": (
                _q(
                    irrelevant,
                    docs,
                    measured=False,
                    note=f"no relevance keyword found: {', '.join(ev.relevance_keywords)}",
                )
                if kw
                else {
                    "count": None,
                    "share": 0.0,
                    "percent": None,
                    "measured": False,
                    "note": "not assessed: no evaluation.relevance_keywords configured",
                }
            ),
            "boilerplate_documents": _q(
                bp_docs,
                max(1, kept),
                measured=False,
                note=f"documents containing a line repeated in ≥{bp['min_documents_for_boilerplate']} documents",
            ),
            "ocr_artifacts": _q(
                ocr_bad,
                docs,
                measured=False,
                note=f"estimate: token debris score > {OCR_ARTIFACT_THRESHOLD}"
                + (
                    "; dataset is born-digital, so this mostly reflects formatting, not OCR"
                    if not any(f.path.suffix.lower() in IMAGE_OR_PDF for f in files)
                    else ""
                ),
            ),
            "language_inconsistencies": _q(
                mixed_script
                + sum(
                    v
                    for k, v in comp["language"].items()
                    if k
                    != (
                        max(comp["language"], key=comp["language"].get)
                        if comp["language"]
                        else None
                    )
                ),
                docs,
                note="documents not in the main language, plus mixed-script documents",
            ),
        },
        "boilerplate": bp,
        "near_duplicate_examples": list(near.duplicate_of.items())[:20],
        "cleaned": {
            "files": len(clean_files),
            "documents": kept,
            "records": kept,
            "words": c_w["total"],
            "characters": c_c["total"],
            "bytes": sum(p.stat().st_size for p in clean_files),
            "document_words": c_w,
            "document_chars": c_c,
            "document_bytes": c_b,
        },
        "labels": {
            "fields": ev.label_fields,
            "distribution": dict(labels.most_common()),
            "by_year": {k: dict(sorted(v.items())) for k, v in label_years.items()},
            "coverage": round(labelled / docs, 4) if docs else 0.0,
            "weak": ev.label_note or None,
            "summary_field": ev.summary_field or None,
        },
    }
    m["composition"]["metadata_availability"] = {
        k: round(meta_present[k] / structured, 4) if structured else 0.0 for k in meta_fields
    }
    m["composition"]["date_coverage"] = round(dates / docs, 4) if docs else 0.0
    rr = result.totals()
    m["before_after"] = [
        ["Files", len(readable), len(clean_files)],
        ["Documents", docs, kept],
        ["Records", records, kept],
        ["Words", o_w["total"], c_w["total"]],
        ["Characters", o_c["total"], c_c["total"]],
        ["Storage size (bytes)", sum(f.size_bytes for f in readable), m["cleaned"]["bytes"]],
        ["Average document length (words)", o_w["mean"], c_w["mean"]],
        ["Duplicate count", exact_dups, 0 if config.filtering.drop_duplicates else exact_dups],
        ["Empty records", empty, 0 if config.filtering.drop_empty else empty],
        ["Invalid records", malformed + invalid, 0],
    ]
    m["rates"] = {
        "retention_pct": pct(kept, records),
        "rejection_pct": pct(rr.get("rejected", 0), records),
        "storage_reduction_pct": pct(
            sum(f.size_bytes for f in readable) - m["cleaned"]["bytes"],
            sum(f.size_bytes for f in readable),
        ),
        "removed_by_reason": {k: v for r in result.processed for k, v in r.reasons.items()},
        "quality_indicators": _quality_indicators(m),
    }
    assessments = assess(m)
    suit = to_dict(assessments)
    primary = ev.primary_task if ev.primary_task in assessments else "document_ingestion"
    rec = {
        "primary_task": primary,
        "primary_task_label": TASKS[primary],
        "verdict": assessments[primary].verdict,
        "explanation": assessments[primary].reasons,
        "next_steps": assessments[primary].next_steps,
        "by_task": {k: v.verdict for k, v in assessments.items()},
    }
    m["limitations"] = limitations(m, assessments)
    return Evaluation(m, suit, rec, result, output_dir)


def _quality_indicators(m: dict[str, Any]) -> dict[str, Any]:
    q = m["quality"]
    clean_share = 1 - min(
        1.0,
        q["empty_documents"]["share"]
        + q["duplicate_documents"]["share"]
        + q["malformed_records"]["share"]
        + q["invalid_records"]["share"]
        + q["encoding_problems"]["share"],
    )
    return {
        "structural_validity_pct": round(
            100 * (1 - q["malformed_records"]["share"] - q["corrupted_files"]["share"]), 2
        ),
        "uniqueness_pct": round(
            100 * (1 - q["duplicate_documents"]["share"] - q["near_duplicate_documents"]["share"]),
            2,
        ),
        "metadata_completeness_pct": round(100 * (1 - q["missing_metadata"]["share"]), 2),
        "clean_document_share_pct": round(100 * clean_share, 2),
        "note": "averages of measured shares only; estimates (boilerplate, OCR, incompleteness) are not included",
    }


def limitations(m: dict[str, Any], a: dict[str, Any]) -> dict[str, list[str]]:
    comp, q, lab = m["composition"], m["quality"], m["labels"]
    out: dict[str, list[str]] = {
        "missing": [],
        "imbalanced": [],
        "performance_risks": [],
        "additional_data": [],
        "risks": [],
        "cannot_conclude": [],
    }
    if not lab["fields"]:
        out["missing"].append("No labels: nothing to train or score a classifier against.")
    if not lab["summary_field"]:
        out["missing"].append("No reference summaries.")
    out["missing"].append(
        "No queries with relevance judgments for retrieval or semantic-search evaluation."
    )
    if m["overview"]["files"]["image_or_pdf"] == 0:
        out["missing"].append("No scanned pages or images: OCR cannot be evaluated with this data.")
    langs = comp["language"]
    if langs:
        main, n = max(langs.items(), key=lambda kv: kv[1])
        if n / max(1, sum(langs.values())) > 0.95:
            out["imbalanced"].append(
                f"Language: {n / sum(langs.values()):.0%} of documents are '{main}'. A model evaluated here says little about other languages."
            )
    if lab["distribution"]:
        d = lab["distribution"]
        big, small = max(d.items(), key=lambda kv: kv[1]), min(d.items(), key=lambda kv: kv[1])
        out["imbalanced"].append(
            f"Labels: '{big[0]}' has {big[1]:,} documents, '{small[0]}' only {small[1]:,}."
        )
    years = {k: v for k, v in comp["year"].items() if k != "unknown"}
    if years:
        big = max(years.items(), key=lambda kv: kv[1])
        small = min(years.items(), key=lambda kv: kv[1])
        out["imbalanced"].append(
            f"Time: {big[0]} has {big[1]:,} documents, {small[0]} has {small[1]:,}; events of busy years dominate."
        )
    if len(comp["source"]) <= 1:
        out["imbalanced"].append(
            f"Source: every document comes from {next(iter(comp['source']), 'one source')}; its editorial style and selection are baked in."
        )
    if q["boilerplate_documents"]["share"] > 0.2:
        out["performance_risks"].append(
            f"Boilerplate: about {q['boilerplate_documents']['percent']}% of documents share repeated lines "
            "(letterheads, bylines); models can latch onto these instead of content."
        )
    if q["near_duplicate_documents"]["share"] > 0.01:
        out["performance_risks"].append(
            f"{q['near_duplicate_documents']['percent']}% near-duplicates can leak between train and test splits."
        )
    if lab["weak"]:
        out["performance_risks"].append(
            f"Labels are rule-based ({lab['weak']}); rule errors become training errors."
        )
    w = m["cleaned"]["document_words"]
    if w["median"] is not None and w["median"] < 100:
        out["performance_risks"].append(
            f"Documents are short (median {w['median']} words): little context per document for summarization or long-document tasks."
        )
    out["additional_data"] += [
        "Documents from other sources (other agencies' own sites, other news outlets) for source diversity.",
        "Human-verified labels and reference summaries for a sample.",
        "Real user questions with the documents that answer them.",
    ]
    out["risks"] += [
        "Documents name private individuals (suspects, victims) by name or initials: handle as personal data and do not publish derived datasets.",
        "Statements reflect each agency's own account of events; a model trained on them inherits that framing.",
        "Wartime periods change topic mix sharply; time-based evaluation is needed to see the effect.",
    ]
    out["cannot_conclude"] += [
        "How well any model will perform: no model was trained or run in this evaluation.",
        "Whether labels are correct: their precision has not been measured against human judgment.",
        "Whether the collection is complete: only what the source published and the crawler reached is here.",
    ]
    return out


# ---------------- outputs ----------------


def write_outputs(e: Evaluation) -> list[Path]:
    from .evaluation_report import (
        html_report,
    )  # local import keeps evaluation importable without the HTML module

    reports = e.output_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    m = e.metrics
    written = []

    def dump(name: str, obj: Any) -> None:
        p = reports / name
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        written.append(p)

    dump(
        "dataset_overview.json",
        {
            "overview": m["overview"],
            "composition": m["composition"],
            "composition_cleaned": m["composition_cleaned"],
            "config_digest": e.run.config.digest(),
            "config": e.run.config.to_dict(),
        },
    )
    dump(
        "quality_analysis.json",
        {
            "quality": m["quality"],
            "boilerplate": m["boilerplate"],
            "near_duplicate_examples": m["near_duplicate_examples"],
            "rates": m["rates"],
        },
    )
    dump(
        "training_suitability.json",
        {
            "tasks": e.suitability,
            "recommendation": e.recommendation,
            "limitations": m["limitations"],
        },
    )
    p = reports / "dataset_statistics.csv"
    import csv

    with p.open("w", encoding="utf-8-sig", newline="") as handle:
        w = csv.writer(handle)
        w.writerow(["metric", "original", "cleaned"])
        w.writerows(m["before_after"])
        w.writerow(["Retention %", "", m["rates"]["retention_pct"]])
        w.writerow(["Rejection %", "", m["rates"]["rejection_pct"]])
        w.writerow(["Storage reduction %", "", m["rates"]["storage_reduction_pct"]])
    written.append(p)
    p = reports / "dataset_evaluation.html"
    p.write_text(html_report(e), encoding="utf-8")
    written.append(p)
    written.append(reports / "cleaning_log.txt")
    return written


def terminal_summary(e: Evaluation) -> str:
    m, rec = e.metrics, e.recommendation
    q = m["quality"]
    from .statistics import human_size

    def line(label: str, value: Any) -> str:
        return f"{label + ':':<29}{value}"

    langs = m["composition"]["language"]
    out = [
        "",
        "PRE-TRAINING DATASET EVALUATION",
        "=" * 32,
        "",
        f"Dataset: {m['overview']['dataset_name']}",
        "",
        line("Original size", human_size(m["overview"]["uncompressed_bytes"])),
        line("Cleaned size", human_size(m["cleaned"]["bytes"])),
        "",
        line("Total documents", f"{m['overview']['documents']:,}"),
        line("Valid documents", f"{m['cleaned']['documents']:,}"),
        line("Rejected documents", f"{m['overview']['records'] - m['cleaned']['documents']:,}"),
        line("Duplicate documents", f"{q['duplicate_documents']['count']:,}"),
        line("Near-duplicates", f"{q['near_duplicate_documents']['count']:,}"),
        line("Empty documents", f"{q['empty_documents']['count']:,}"),
        "",
        line(
            "Languages detected",
            f"{len(langs)} ({', '.join(f'{k} {v:,}' for k, v in langs.items())})",
        ),
        line("Average document length", f"{m['cleaned']['document_words']['mean']} words"),
        "",
        line("Data retention", f"{m['rates']['retention_pct']}%"),
        line(
            "Data quality metrics",
            ", ".join(
                f"{k.replace('_pct', '')} {v}%"
                for k, v in m["rates"]["quality_indicators"].items()
                if k != "note"
            ),
        ),
        "",
        "TRAINING SUITABILITY",
        "=" * 32,
        "",
    ]
    for v in e.suitability.values():
        out.append(line(v["label"], v["verdict"]))
    out += [
        "",
        "FINAL RECOMMENDATION",
        "=" * 32,
        "",
        f"{rec['verdict']}  (for {rec['primary_task_label']})",
        "",
        "Explanation:",
    ]
    out += [f"  - {r}" for r in rec["explanation"]]
    out += ["", "Next steps:"] + [f"  - {s}" for s in rec["next_steps"]]
    out += [
        "",
        "Report location:",
        f"  {(e.output_dir / 'reports' / 'dataset_evaluation.html').resolve()}",
    ]
    return "\n".join(out)


__all__ = [
    "IMPROVE",
    "NOT_READY",
    "READY",
    "Evaluation",
    "evaluate",
    "terminal_summary",
    "write_outputs",
]
