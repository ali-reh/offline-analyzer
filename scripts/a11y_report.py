"""The contrast report for every text and background pair the app draws (OA-43).

    python scripts/a11y_report.py [docs/ui/a11y/contrast-report.md]

Drives the demo through its states (interfaces/gui/a11y.py, `demo_states`), measures
every visible text from the rendered pixels, and writes one row per distinct pair:
text colour, background, ratio, the WCAG AA bar it has to clear, and where it was seen.
Exits non-zero when any pair falls short, so it can gate a build.
"""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from pathlib import Path

_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
if _FONTS.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_FONTS))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from offline_analyzer.interfaces.gui.a11y import (  # noqa: E402
    ContrastPair,
    contrast_pairs,
    demo_states,
    token_name,
)
from offline_analyzer.interfaces.gui.demo_data import demo_services  # noqa: E402
from offline_analyzer.interfaces.gui.shell.window import MainWindow  # noqa: E402
from offline_analyzer.interfaces.gui.theme.apply import apply_theme  # noqa: E402


def measure_all() -> list[ContrastPair]:
    app = QApplication.instance() or QApplication([])
    apply_theme(app)  # type: ignore[arg-type]
    window = MainWindow(demo_services(seconds_per_stage=0.01))
    window.resize(1440, 900)
    window.show()
    pairs: list[ContrastPair] = []
    for state, target in demo_states(window):
        pairs.extend(contrast_pairs(target, state))
    window.close()
    return pairs


def report(pairs: list[ContrastPair]) -> str:
    grouped: dict[tuple[str, str, float], list[ContrastPair]] = defaultdict(list)
    for pair in pairs:
        grouped[(pair.foreground, pair.background, pair.needed)].append(pair)
    rows = sorted(grouped.items(), key=lambda item: min(p.ratio for p in item[1]))
    failing = sum(1 for _, seen in rows if not seen[0].passes)
    lines = [
        "# Contrast report",
        "",
        "Every text and background pair the app draws, measured from the rendered",
        "pixels of the demo (`python scripts/a11y_report.py`). WCAG 2 AA: 4.5:1 for",
        "text, 3:1 for large text. Disabled controls are exempt and not listed.",
        "",
        f"{len(pairs)} texts measured in {len({p.where for p in pairs})} states; "
        f"{len(rows)} distinct pairs; {failing} below the bar.",
        "",
        "| Text | Background | Ratio | Needs | Seen | Example |",
        "|---|---|---|---|---|---|",
    ]
    for (fg, bg, needed), seen in rows:
        ratio = min(p.ratio for p in seen)
        mark = "" if ratio >= needed else " ✗"
        where = ", ".join(sorted({p.where for p in seen}))
        example = seen[0].text.replace("|", "/").replace("\n", " ")
        lines.append(
            f"| {token_name(fg)} | {token_name(bg)} | {ratio:.2f}{mark} | {needed:g} "
            f"| {len(seen)} times: {where} | {example} |"
        )
    return "\n".join(lines) + "\n"


def main(out: Path) -> int:
    pairs = measure_all()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report(pairs), encoding="utf-8")
    failing = [p for p in pairs if not p.passes]
    for pair in failing:
        print(f"FAIL {pair.where}: {pair.text!r} {pair.tokens} {pair.ratio:.2f} < {pair.needed}")
    print(f"{len(pairs)} texts measured; {len(failing)} below the bar; report: {out}")
    return 1 if failing else 0


if __name__ == "__main__":
    default = Path("docs/ui/a11y/contrast-report.md")
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else default))
