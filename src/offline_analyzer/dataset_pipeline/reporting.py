"""Reports for a cleaning run: dataset_summary.json / .csv, dataset_report.html and
the terminal summary. Every number is read from the RunResult; nothing is estimated.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any

from . import htmlkit as hk
from .filtering import REASON_GROUP, REASON_ORDER
from .pipeline import RunResult
from .statistics import human_size, pct, sizes


def summary(run: RunResult) -> dict[str, Any]:
    t = run.totals()
    original_records = run.original.records
    kept = t.get("kept", 0)
    removed = t.get("rejected", 0)
    orig_bytes, clean_bytes = t.get("original_bytes", 0), t.get("cleaned_bytes", 0)
    reasons: dict[str, int] = {}
    every: dict[str, int] = {}
    ops: dict[str, int] = {}
    for r in run.processed:
        for k, v in r.reasons.items():
            reasons[k] = reasons.get(k, 0) + v
        for k, v in r.all_reasons.items():
            every[k] = every.get(k, 0) + v
        for k, v in r.operations.items():
            ops[k] = ops.get(k, 0) + v
    o, c = run.original.text.summary(), run.cleaned.text.summary()
    return {
        "run": {
            "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(run.started)),
            "seconds": round(run.finished - run.started, 1),
            "input_dir": str(run.input_dir.resolve()),
            "output_dir": str(run.output_dir.resolve()),
            "dry_run": run.dry_run,
            "config_digest": run.config.digest(),
            "config": run.config.to_dict(),
        },
        "files": {
            "discovered": len(run.files),
            "processed": len(run.processed),
            "failed": len(run.failed),
            "unsupported": len(run.unsupported),
            "by_format": _count(f.format or "unsupported" for f in run.files),
            "failed_files": [
                {"file": getattr(f, "relative", None) or f.file.relative, "error": f.error}
                for f in run.failed
            ],
            "unsupported_files": [f.relative for f in run.unsupported],
        },
        "size": {
            "original": sizes(orig_bytes),
            "cleaned": sizes(clean_bytes),
            "storage_reduction_pct": pct(orig_bytes - clean_bytes, orig_bytes),
        },
        "records": {
            "original": original_records,
            "final": kept,
            "removed": removed,
            "flagged_but_kept": t.get("flagged", 0),
            "modified_by_cleaning": t.get("records_modified", 0),
            "empty": t.get("group_empty", 0),
            "duplicate": t.get("group_duplicate", 0),
            "invalid": t.get("group_invalid", 0),
            "filtered": t.get("group_filtered", 0),
            "retention_pct": pct(kept, original_records),
            "removal_pct": pct(removed, original_records),
            "removed_by_reason": {k: reasons[k] for k in REASON_ORDER if k in reasons},
            "records_with_reason": {k: every[k] for k in REASON_ORDER if k in every},
        },
        "documents": {
            "before": o,
            "after": c,
            "avg_document_bytes_before": o["utf8_bytes"]["mean"],
            "avg_document_bytes_after": c["utf8_bytes"]["mean"],
        },
        "cleaning_operations": dict(sorted(ops.items(), key=lambda kv: -kv[1])),
        "inspection_original": run.original.summary(),
        "inspection_cleaned": run.cleaned.summary(),
        "datasets": [_per_file(r) for r in run.results],
    }


def _count(values) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def _per_file(r) -> dict[str, Any]:
    o, c = r.original.summary(), r.cleaned.summary()
    return {
        "file": r.file.relative,
        "format": r.file.format,
        "encoding": r.file.encoding,
        "error": r.error,
        "original_bytes": r.file.size_bytes,
        "cleaned_bytes": r.cleaned_bytes,
        "storage_reduction_pct": pct(r.file.size_bytes - r.cleaned_bytes, r.file.size_bytes),
        "records_original": r.original.records,
        "records_final": r.kept,
        "records_removed": r.rejected,
        "retention_pct": pct(r.kept, r.original.records),
        "removed_by_reason": dict(r.reasons),
        "empty": o["empty_records"],
        "duplicates": o["duplicate_records"],
        "malformed": o["malformed_records"],
        "invalid_text": o["records_with_invalid_text"],
        "chars_before": o["length"]["characters"],
        "chars_after": c["length"]["characters"],
        "words_before": o["length"]["words"],
        "words_after": c["length"]["words"],
        "columns": o["columns"],
        "seconds": round(r.seconds, 2),
    }


def write_reports(run: RunResult, data: dict[str, Any]) -> list[Path]:
    reports = run.output_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    out = []
    p = reports / "dataset_summary.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    out.append(p)
    p = reports / "dataset_summary.csv"
    with p.open("w", encoding="utf-8-sig", newline="") as handle:
        w = csv.writer(handle)
        w.writerow(
            [
                "file",
                "format",
                "encoding",
                "original_bytes",
                "cleaned_bytes",
                "storage_reduction_pct",
                "records_original",
                "records_final",
                "records_removed",
                "retention_pct",
                "empty",
                "duplicates",
                "malformed",
                "invalid_text",
                "avg_chars_before",
                "avg_chars_after",
                "avg_words_before",
                "avg_words_after",
                "min_chars_after",
                "max_chars_after",
                "error",
            ]
        )
        for d in data["datasets"]:
            w.writerow(
                [
                    d["file"],
                    d["format"],
                    d["encoding"],
                    d["original_bytes"],
                    d["cleaned_bytes"],
                    d["storage_reduction_pct"],
                    d["records_original"],
                    d["records_final"],
                    d["records_removed"],
                    d["retention_pct"],
                    d["empty"],
                    d["duplicates"],
                    d["malformed"],
                    d["invalid_text"],
                    d["chars_before"]["mean"],
                    d["chars_after"]["mean"],
                    d["words_before"]["mean"],
                    d["words_after"]["mean"],
                    d["chars_after"]["min"],
                    d["chars_after"]["max"],
                    d["error"] or "",
                ]
            )
        r = data["records"]
        w.writerow(
            [
                "TOTAL",
                "",
                "",
                data["size"]["original"]["bytes"],
                data["size"]["cleaned"]["bytes"],
                data["size"]["storage_reduction_pct"],
                r["original"],
                r["final"],
                r["removed"],
                r["retention_pct"],
                r["empty"],
                r["duplicate"],
                data["inspection_original"]["malformed_records"],
                data["inspection_original"]["records_with_invalid_text"],
                data["documents"]["before"]["characters"]["mean"],
                data["documents"]["after"]["characters"]["mean"],
                data["documents"]["before"]["words"]["mean"],
                data["documents"]["after"]["words"]["mean"],
                data["documents"]["after"]["characters"]["min"],
                data["documents"]["after"]["characters"]["max"],
                "",
            ]
        )
    out.append(p)
    p = reports / "dataset_report.html"
    p.write_text(html_report(data), encoding="utf-8")
    out.append(p)
    return out


def _stat_rows(before: dict[str, Any], after: dict[str, Any]) -> list[list[Any]]:
    rows = []
    for name in ("characters", "words", "utf8_bytes"):
        b, a = before[name], after[name]
        for k in ("total", "mean", "median", "min", "max", "p10", "p90"):
            rows.append([f"{name} — {k}", b[k], a[k]])
    return rows


def html_report(d: dict[str, Any]) -> str:
    r, s, f = d["records"], d["size"], d["files"]
    body = [
        f"<h1>Dataset cleaning report</h1><p class='muted'>Run {hk.escape(d['run']['started'])} · "
        f"{d['run']['seconds']} s · config digest <code>{d['run']['config_digest']}</code>"
        f"{' · DRY RUN (nothing written)' if d['run']['dry_run'] else ''}<br>Input: {hk.escape(d['run']['input_dir'])}</p>"
    ]
    body.append(
        "<h2>Overview</h2>"
        + hk.cards(
            [
                ("Files discovered", f["discovered"]),
                ("Files processed", f["processed"]),
                ("Files failed", f["failed"]),
                ("Original size", human_size(s["original"]["bytes"])),
                ("Cleaned size", human_size(s["cleaned"]["bytes"])),
                ("Storage reduction", f"{s['storage_reduction_pct']}%"),
                ("Original records", r["original"]),
                ("Final records", r["final"]),
                ("Removed records", r["removed"]),
                ("Data retention", f"{r['retention_pct']}%"),
                ("Records modified by cleaning", r["modified_by_cleaning"]),
                ("Flagged but kept", r["flagged_but_kept"]),
            ]
        )
    )
    body.append(
        "<h2>Cleaning results</h2><div class='grid'><div class='panel'>"
        + hk.stacked_bar(
            [
                ("kept", r["final"]),
                ("empty", r["empty"]),
                ("duplicate", r["duplicate"]),
                ("invalid", r["invalid"]),
                ("filtered", r["filtered"]),
            ],
            title="Where the original records went",
        )
        + "</div><div class='panel'>"
        + hk.bar_chart(
            list(r["removed_by_reason"].items()),
            title="Removed records by reason",
            color=hk.PALETTE[4],
        )
        + "</div></div>"
    )
    body.append(
        "<div class='grid'><div class='panel'>"
        + hk.grouped_bars(
            ["records", "size (KB)"],
            [
                ("original", [r["original"], s["original"]["kb"]]),
                ("cleaned", [r["final"], s["cleaned"]["kb"]]),
            ],
            title="Before vs after",
        )
        + "</div><div class='panel'>"
        + hk.bar_chart(
            list(d["cleaning_operations"].items())[:20],
            title="Cleaning operations (records changed)",
            color=hk.PALETTE[2],
        )
        + "</div></div>"
    )
    body.append(
        "<h2>Filtering breakdown</h2><div class='panel'>"
        + hk.table(
            ["reason", "group", "records removed (primary reason)", "records carrying the reason"],
            [
                [k, REASON_GROUP[k], r["removed_by_reason"].get(k, 0), v]
                for k, v in r["records_with_reason"].items()
            ],
        )
        + "<p class='muted'>A record can carry several reasons; it is counted as removed under the first one in pipeline order. "
        "Every removed record is in <code>rejected/</code> with all its reasons and its original text.</p></div>"
    )
    body.append(
        "<h2>Document statistics before vs after</h2><div class='panel'>"
        + hk.table(
            ["measure", "before cleaning", "after cleaning"],
            _stat_rows(d["documents"]["before"], d["documents"]["after"]),
        )
        + "</div>"
    )
    composition = d["inspection_original"]["character_distribution"]
    fmts = f["by_format"]
    body.append(
        "<h2>Dataset composition</h2><div class='grid'><div class='panel'>"
        + hk.bar_chart(
            [(k, v["count"]) for k, v in composition.items()],
            title="Characters by kind (original)",
            color=hk.PALETTE[1],
        )
        + "</div><div class='panel'>"
        + hk.bar_chart(list(fmts.items()), title="Files by format")
        + "</div></div>"
    )
    cols = d["inspection_original"]["columns"]
    if cols:
        body.append(
            "<h2>Columns (structured datasets)</h2><div class='panel'>"
            + hk.table(
                ["column", "type", "missing", "missing %"],
                [
                    [k, v["type"], v["missing"], round(100 * v["missing_share"], 2)]
                    for k, v in cols.items()
                ],
            )
            + "</div>"
        )
    body.append(
        "<h2>Per dataset</h2><div class='panel'>"
        + hk.table(
            [
                "file",
                "format",
                "encoding",
                "records",
                "kept",
                "removed",
                "retention %",
                "original size",
                "cleaned size",
                "avg words before",
                "avg words after",
                "error",
            ],
            [
                [
                    x["file"],
                    x["format"],
                    x["encoding"],
                    x["records_original"],
                    x["records_final"],
                    x["records_removed"],
                    x["retention_pct"],
                    human_size(x["original_bytes"]),
                    human_size(x["cleaned_bytes"]),
                    x["words_before"]["mean"],
                    x["words_after"]["mean"],
                    x["error"] or "",
                ]
                for x in d["datasets"]
            ],
        )
        + "</div>"
    )
    if f["failed_files"] or f["unsupported_files"]:
        body.append(
            "<h2>Files not processed</h2><div class='panel'>"
            + hk.table(
                ["file", "reason"],
                [[x["file"], x["error"]] for x in f["failed_files"]]
                + [[u, "unsupported format"] for u in f["unsupported_files"]],
            )
            + "</div>"
        )
    body.append(
        "<h2>Settings used</h2><div class='panel'><pre style='white-space:pre-wrap'>"
        + hk.escape(json.dumps(d["run"]["config"], ensure_ascii=False, indent=2))
        + "</pre></div>"
    )
    return hk.page("Dataset cleaning report", "".join(body))


def terminal_summary(d: dict[str, Any], written: list[Path] | None) -> str:
    r, s, f = d["records"], d["size"], d["files"]
    w = 28

    def line(label: str, value: str) -> str:
        return f"{label + ':':<{w}}{value:>14}"

    out = [
        "",
        "DATASET CLEANING REPORT"
        + ("  (DRY RUN — nothing written)" if d["run"]["dry_run"] else ""),
        "=" * 42,
        "",
        line("Files discovered", f"{f['discovered']:,}"),
        line("Files processed", f"{f['processed']:,}"),
        line("Files failed", f"{f['failed']:,}"),
        line("Files unsupported", f"{f['unsupported']:,}"),
        "",
        line("Original dataset size", human_size(s["original"]["bytes"])),
        line("Cleaned dataset size", human_size(s["cleaned"]["bytes"])),
        line("Storage reduction", f"{s['storage_reduction_pct']:.2f}%"),
        "",
        line("Original records", f"{r['original']:,}"),
        line("Final records", f"{r['final']:,}"),
        line("Removed records", f"{r['removed']:,}"),
        "",
        line("Empty records", f"{r['empty']:,}"),
        line("Duplicate records", f"{r['duplicate']:,}"),
        line("Invalid records", f"{r['invalid']:,}"),
        line("Filtered records", f"{r['filtered']:,}"),
        line("Modified by cleaning", f"{r['modified_by_cleaning']:,}"),
        "",
        line("Data retention", f"{r['retention_pct']:.2f}%"),
        "",
    ]
    out.append("Reports generated successfully:" if written else "No files written (dry run).")
    for p in written or []:
        out.append(f"  {p}")
    return "\n".join(out)
