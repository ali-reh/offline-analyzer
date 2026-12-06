"""dataset_evaluation.html: a static dashboard of the evaluation (no scripts, prints well)."""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501, RUF001

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import htmlkit as hk
from .statistics import human_size

if TYPE_CHECKING:
    from .evaluation import Evaluation

_LABEL = {
    "empty_documents": "Empty documents",
    "duplicate_documents": "Duplicate documents",
    "near_duplicate_documents": "Near-duplicate documents",
    "missing_metadata": "Missing metadata",
    "invalid_records": "Invalid records",
    "corrupted_files": "Corrupted files",
    "encoding_problems": "Encoding problems",
    "malformed_records": "Malformed JSON/CSV records",
    "incomplete_documents": "Incomplete documents",
    "irrelevant_content": "Irrelevant content",
    "boilerplate_documents": "Excessive boilerplate",
    "ocr_artifacts": "OCR artifacts",
    "language_inconsistencies": "Language inconsistencies",
}


def _tag(verdict: str) -> str:
    return f"<span class='tag {verdict.replace(' ', '_')}'>{hk.escape(verdict)}</span>"


def _dist(title: str, d: dict[str, Any], color: str, top: int = 25, sort_keys: bool = False) -> str:
    items = sorted(d.items()) if sort_keys else list(d.items())
    return (
        "<div class='panel'>"
        + hk.bar_chart([(str(k), v) for k, v in items][:top], title=title, color=color)
        + "</div>"
    )


def html_report(e: Evaluation) -> str:
    m, s, rec = e.metrics, e.suitability, e.recommendation
    o, q, c = m["overview"], m["quality"], m["cleaned"]
    b = [
        f"<h1>Pre-training dataset evaluation</h1><p class='muted'>{hk.escape(o['dataset_name'])} · "
        f"{hk.escape(o['dataset_source'])} · downloaded {hk.escape(o['download_date'])} · config digest "
        f"<code>{e.run.config.digest()}</code><br>Intended task: {hk.escape(o['intended_task'])}. "
        "No model was trained. Values marked <span class='est'>estimate</span> come from heuristics; everything else is counted.</p>"
    ]

    b.append(
        f"<div class='panel'><h3 style='margin-top:0'>Final recommendation for {hk.escape(rec['primary_task_label'])}: "
        f"{_tag(rec['verdict'])}</h3><ul>"
        + "".join(f"<li>{hk.escape(x)}</li>" for x in rec["explanation"])
        + "</ul><b>Next steps</b><ul>"
        + "".join(f"<li>{hk.escape(x)}</li>" for x in rec["next_steps"])
        + "</ul></div>"
    )

    b.append(
        "<h2>1. Overview</h2>"
        + hk.cards(
            [
                ("Files", o["files"]["total"]),
                (
                    "Supported / unsupported",
                    f"{o['files']['supported']} / {o['files']['unsupported']}",
                ),
                ("Uncompressed size", human_size(o["uncompressed_bytes"])),
                ("Compressed size", human_size(o["compressed_bytes"])),
                ("Documents", o["documents"]),
                ("Records", o["records"]),
                ("Words", o["words"]),
                ("Characters", o["characters"]),
                ("Avg document size", human_size(int(o["document_size_bytes"]["mean"] or 0))),
                (
                    "Min / max document",
                    f"{human_size(o['document_size_bytes']['min'] or 0)} / {human_size(o['document_size_bytes']['max'] or 0)}",
                ),
                ("Avg words / document", o["document_words"]["mean"]),
                ("Median words", o["document_words"]["median"]),
            ]
        )
        + f"<p class='muted'>Compressed size: {hk.escape(o['compressed_how'])}. Formats: "
        + hk.escape(", ".join(f"{k} {v}" for k, v in o["files"]["formats"].items()))
        + "</p>"
    )

    comp = m["composition"]
    b.append(
        "<h2>2. Composition</h2><div class='grid'>"
        + _dist("By category", comp["category"], hk.PALETTE[0])
        + _dist("By year", comp["year"], hk.PALETTE[1], sort_keys=True)
        + _dist(
            "By length",
            {
                k: comp["length"].get(k, 0)
                for k in ("<50 words", "50–99", "100–199", "200–499", "500–999", "1000+")
            },
            hk.PALETTE[2],
        )
        + _dist("By language (script-based)", comp["language"], hk.PALETTE[3])
        + _dist("By source", comp["source"], hk.PALETTE[5])
        + _dist("By document type", comp["document_type"], hk.PALETTE[6])
        + "<div class='panel'>"
        + hk.bar_chart(
            [(k, round(100 * v, 1)) for k, v in comp["metadata_availability"].items()],
            title="Metadata availability",
            unit="%",
            color=hk.PALETTE[7],
        )
        + "</div></div>"
    )

    rows = []
    for key, label in _LABEL.items():
        v = q[key]
        rows.append(
            [
                label + ("" if v.get("measured", True) else " (estimate)"),
                v["count"] if v["count"] is not None else "not assessed",
                f"{v['percent']}%" if v.get("percent") is not None else "—",
                v.get("note", ""),
            ]
        )
    b.append(
        "<h2>3. Data quality</h2><div class='grid'><div class='panel'>"
        + hk.table(["check", "count", "share", "how measured"], rows)
        + "</div><div class='panel'>"
        + hk.bar_chart(
            [(_LABEL[k], v["percent"] or 0) for k, v in q.items() if v.get("percent")],
            title="Share of documents affected",
            unit="%",
            color=hk.PALETTE[4],
        )
        + "</div></div>"
    )
    bp = m["boilerplate"]
    if bp["top"]:
        b.append(
            "<div class='panel'><h3 style='margin-top:0'>Most repeated lines (boilerplate)</h3>"
            + hk.table(
                ["line", "documents", "share"],
                [[t["line"], t["documents"], f"{100 * t['share']:.1f}%"] for t in bp["top"][:12]],
                rtl_cols=(0,),
            )
            + "</div>"
        )
    b.append(
        "<p class='muted'>Short documents are not counted as invalid; length only matters where a filter is configured.</p>"
    )

    r = m["rates"]
    b.append(
        "<h2>4–5. Cleaning and before/after statistics</h2><div class='grid'><div class='panel'>"
        + hk.table(["metric", "original", "cleaned"], m["before_after"])
        + "</div><div class='panel'>"
        + hk.cards(
            [
                ("Retention", f"{r['retention_pct']}%"),
                ("Rejection", f"{r['rejection_pct']}%"),
                ("Storage reduction", f"{r['storage_reduction_pct']}%"),
            ]
        )
        + hk.bar_chart(
            list(r["removed_by_reason"].items()), title="Rejected by reason", color=hk.PALETTE[4]
        )
        + hk.table(
            ["quality indicator", "value"], [[k, v] for k, v in r["quality_indicators"].items()]
        )
        + "</div></div>"
        + "<div class='panel'>"
        + hk.grouped_bars(
            ["documents", "words (thousands)", "size (KB)"],
            [
                (
                    "original",
                    [
                        o["documents"],
                        round(o["words"] / 1000, 1),
                        round(o["uncompressed_bytes"] / 1024, 1),
                    ],
                ),
                (
                    "cleaned",
                    [c["documents"], round(c["words"] / 1000, 1), round(c["bytes"] / 1024, 1)],
                ),
            ],
            title="Before vs after",
        )
        + "</div>"
        "<p class='muted'>Every rejected record is in <code>rejected/</code> with its reason; every change is in <code>reports/cleaning_log.txt</code>.</p>"
    )

    lab = m["labels"]
    rows = []
    for v in s.values():
        rows.append(
            f"<tr><td>{hk.escape(v['label'])}</td><td>{_tag(v['verdict'])}</td><td><ul>"
            + "".join(f"<li>{hk.escape(x)}</li>" for x in v["reasons"])
            + "</ul></td><td><ul>"
            + "".join(f"<li>{hk.escape(x)}</li>" for x in v["next_steps"])
            + "</ul></td></tr>"
        )
    b.append(
        "<h2>6. Training suitability</h2><div class='panel'><table><thead><tr><th>task</th><th>verdict</th><th>why</th>"
        "<th>what is needed</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
    )
    if lab["distribution"]:
        b.append(
            "<div class='grid'>"
            + _dist(
                f"Label distribution ({', '.join(lab['fields'])})",
                lab["distribution"],
                hk.PALETTE[0],
            )
            + "<div class='panel'>"
            + hk.table(
                ["label fact", "value"],
                [
                    ["coverage", f"{100 * lab['coverage']:.1f}%"],
                    ["how labels were made", lab["weak"] or "not stated"],
                ],
            )
            + "</div></div>"
        )

    lim = m["limitations"]
    titles = {
        "missing": "What is missing",
        "imbalanced": "What is imbalanced",
        "performance_risks": "What could hurt model performance",
        "additional_data": "Additional data that would help",
        "risks": "Risks of using this dataset",
        "cannot_conclude": "What cannot be concluded from this data",
    }
    b.append(
        "<h2>7. Limitations</h2><div class='grid'>"
        + "".join(
            f"<div class='panel'><h3 style='margin-top:0'>{t}</h3><ul>"
            + "".join(f"<li>{hk.escape(x)}</li>" for x in lim[k])
            + "</ul></div>"
            for k, t in titles.items()
            if lim[k]
        )
        + "</div>"
    )

    b.append(
        "<h2>8. Recommendation by task</h2><div class='panel'>"
        + hk.table(["task", "verdict"], [[s[k]["label"], v] for k, v in rec["by_task"].items()])
        + "</div>"
    )
    return hk.page("Dataset evaluation — " + o["dataset_name"], "".join(b))
