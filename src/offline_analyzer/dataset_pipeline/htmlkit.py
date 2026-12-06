"""Self-contained HTML pieces for the reports: inline SVG bar charts, tables, cards.

No JavaScript and no external files, so a report opens offline and prints cleanly.
Every value is escaped; dataset text can contain anything.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from typing import Any

PALETTE = ["#2b5cab", "#d9822b", "#3a8a4a", "#9b4dca", "#c23b3b", "#2a9d8f", "#8a8a8a", "#b8860b"]

CSS = """
body{font:14px/1.5 "Segoe UI",Tahoma,system-ui,sans-serif;color:#1f1f1f;background:#f6f6f4;margin:0}
main{max-width:1180px;margin:0 auto;padding:24px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 10px;border-bottom:1px solid #ddd;padding-bottom:4px}
h3{font-size:15px;margin:14px 0 6px}.muted{color:#666;font-size:12.5px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:12px 0}
.card{background:#fff;border:1px solid #e2e2de;border-radius:10px;padding:12px}
.card b{display:block;font-size:22px;font-weight:500;font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:14px}
.panel{background:#fff;border:1px solid #e2e2de;border-radius:10px;padding:14px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:13px}
th,td{padding:5px 8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
th{background:#fafaf8}td.num,th.num{text-align:right;white-space:nowrap}
svg{max-width:720px;display:block}
.rtl{direction:rtl;text-align:right;font-family:Tahoma,"Segoe UI",sans-serif}
.tag{display:inline-block;padding:2px 9px;border-radius:12px;font-size:12px;font-weight:600;color:#fff}
.READY{background:#3a8a4a}.READY_WITH_IMPROVEMENTS{background:#d9822b}.NOT_READY{background:#c23b3b}
.est{font-size:11px;color:#9b4dca;border:1px solid #d6c2ea;border-radius:8px;padding:0 5px;margin-left:4px}
ul{margin:6px 0 6px 20px;padding:0}
@media print{body{background:#fff}.panel,.card{break-inside:avoid}}
"""


def page(title: str, body: str) -> str:
    return (
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>"
    )


def fmt(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


def cards(items: Sequence[tuple[str, Any]]) -> str:
    return (
        "<div class='cards'>"
        + "".join(
            f"<div class='card'><span class='muted'>{escape(k)}</span><b>{escape(fmt(v))}</b></div>"
            for k, v in items
        )
        + "</div>"
    )


def table(
    headers: Sequence[str], rows: Sequence[Sequence[Any]], rtl_cols: Sequence[int] = ()
) -> str:
    """Numbers align right, text left; columns in `rtl_cols` read right to left."""
    rows = [list(r) for r in rows]
    numeric = [
        all(isinstance(r[i], (int, float)) or r[i] is None for r in rows) and bool(rows)
        for i in range(len(headers))
    ]
    head = "".join(
        f"<th{' class=num' if numeric[i] else ''}>{escape(h)}</th>" for i, h in enumerate(headers)
    )

    def cell(i: int, c: Any) -> str:
        cls = (
            "num"
            if isinstance(c, (int, float)) and not isinstance(c, bool)
            else ("rtl" if i in rtl_cols else "")
        )
        return f"<td{f' class={cls}' if cls else ''}>{escape(fmt(c))}</td>"

    body = "".join("<tr>" + "".join(cell(i, c) for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def bar_chart(
    items: Sequence[tuple[str, float]],
    *,
    title: str = "",
    unit: str = "",
    color: str = PALETTE[0],
    max_items: int = 30,
) -> str:
    """Horizontal bars, one per item, with the value printed at the end."""
    items = list(items)[:max_items]
    if not items:
        return "<p class='muted'>No data.</p>"
    label_w, bar_w, row_h = 160, 220, 22
    peak = max(v for _, v in items) or 1
    h = row_h * len(items) + 10
    parts = [
        f"<svg role='img' aria-label='{escape(title)}' viewBox='0 0 {label_w + bar_w + 80} {h}' width='100%'>"
    ]
    for i, (label, value) in enumerate(items):
        y = i * row_h + 4
        w = max(1.0, bar_w * value / peak)
        text = label if len(label) <= 22 else label[:21] + "…"
        parts.append(
            f"<text x='{label_w - 6}' y='{y + 14}' text-anchor='end' font-size='12' fill='#333'>{escape(text)}<title>{escape(label)}</title></text>"
        )
        parts.append(
            f"<rect x='{label_w}' y='{y}' width='{w:.1f}' height='{row_h - 6}' rx='3' fill='{color}'><title>{escape(label)}: {escape(fmt(value))}{escape(unit)}</title></rect>"
        )
        parts.append(
            f"<text x='{label_w + w + 6:.1f}' y='{y + 14}' font-size='12' fill='#555'>{escape(fmt(value))}{escape(unit)}</text>"
        )
    parts.append("</svg>")
    return (f"<h3>{escape(title)}</h3>" if title else "") + "".join(parts)


def grouped_bars(
    categories: Sequence[str], series: Sequence[tuple[str, Sequence[float]]], *, title: str = ""
) -> str:
    """Side-by-side bars per category (e.g. original vs cleaned), with a legend."""
    if not categories:
        return "<p class='muted'>No data.</p>"
    label_w, bar_w, bar_h = 170, 360, 14
    group_h = bar_h * len(series) + 10
    peak = max((v for _, vals in series for v in vals), default=1) or 1
    h = group_h * len(categories) + 26
    parts = [
        f"<svg role='img' aria-label='{escape(title)}' viewBox='0 0 {label_w + bar_w + 120} {h}' width='100%'>"
    ]
    for s, (name, _) in enumerate(series):
        parts.append(
            f"<rect x='{label_w + s * 120}' y='2' width='12' height='12' fill='{PALETTE[s % len(PALETTE)]}'/>"
            f"<text x='{label_w + s * 120 + 16}' y='12' font-size='12'>{escape(name)}</text>"
        )
    for c, cat in enumerate(categories):
        y0 = 24 + c * group_h
        parts.append(
            f"<text x='{label_w - 6}' y='{y0 + group_h / 2}' text-anchor='end' font-size='12'>{escape(cat)}</text>"
        )
        for s, (name, vals) in enumerate(series):
            v = vals[c]
            w = max(1.0, bar_w * v / peak)
            y = y0 + s * bar_h
            parts.append(
                f"<rect x='{label_w}' y='{y}' width='{w:.1f}' height='{bar_h - 2}' fill='{PALETTE[s % len(PALETTE)]}'><title>{escape(cat)} — {escape(name)}: {escape(fmt(v))}</title></rect>"
                f"<text x='{label_w + w + 5:.1f}' y='{y + 11}' font-size='11' fill='#555'>{escape(fmt(v))}</text>"
            )
    parts.append("</svg>")
    return (f"<h3>{escape(title)}</h3>" if title else "") + "".join(parts)


def stacked_bar(parts: Sequence[tuple[str, float]], *, title: str = "") -> str:
    """One 100% bar split into parts (e.g. kept / duplicate / empty / filtered)."""
    total = sum(v for _, v in parts) or 1
    x = 0.0
    svg = [f"<svg role='img' aria-label='{escape(title)}' viewBox='0 0 600 64' width='100%'>"]
    legend = []
    for i, (name, v) in enumerate(parts):
        w = 600 * v / total
        color = PALETTE[i % len(PALETTE)]
        if w > 0:
            svg.append(
                f"<rect x='{x:.1f}' y='0' width='{w:.1f}' height='28' fill='{color}'><title>{escape(name)}: {escape(fmt(v))}</title></rect>"
            )
        x += w
        legend.append(
            f"<span style='margin-right:14px'><span style='display:inline-block;width:10px;height:10px;background:{color}'></span> "
            f"{escape(name)} {escape(fmt(v))} ({100 * v / total:.1f}%)</span>"
        )
    svg.append("</svg>")
    return (
        (f"<h3>{escape(title)}</h3>" if title else "")
        + "".join(svg)
        + "<div class='muted'>"
        + "".join(legend)
        + "</div>"
    )
