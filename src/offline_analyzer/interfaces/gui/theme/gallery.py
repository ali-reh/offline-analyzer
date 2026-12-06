"""Token gallery: every token drawn at its real size, for `offline-analyzer gui --demo tokens`.

Open it at 100%, 125% and 150% Windows scaling and check that nothing clips, blurs
or changes proportion. The header states the scale Qt is actually rendering at.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFontInfo, QPainter, QPaintEvent, QPen, QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.theme.fonts import (
    column_width,
    font,
    reading_column_width,
    set_line_height,
    set_text_style,
)
from offline_analyzer.interfaces.gui.theme.tokens import (
    COLOR,
    FOCUS,
    ICON,
    METRIC,
    MOTION,
    RADIUS,
    RAMP,
    SPACE,
    TYPE,
    TextStyle,
    Tone,
    contrast_ratio,
    token_items,
)

_SWATCH = SPACE.xxl
_SAMPLE = "Lease renewal, Harbor Street — عقد إيجار المستودع"
_READING = (
    "The tenant renews the lease on the Harbor Street warehouse for three years from "
    "1 March 2025. Rent rises to 4,850 a month, reviewed each March against the "
    "published index, and the deposit held since 2019 carries over. Either party may "
    "end the lease with six months' written notice after the first eighteen months.\n\n"
    "يجدد المستأجر عقد إيجار المستودع في شارع هاربور لمدة ثلاث سنوات اعتبارًا من "
    "١ مارس ٢٠٢٥، ويرتفع الإيجار إلى ٤٨٥٠ شهريًا."  # noqa: RUF001 (Arabic-Indic digits, on purpose)
)
# Metrics drawn as bars. The window sizes are listed but not drawn: they are wider
# than the gallery.
_UNDRAWN = {"window_min_width", "window_min_height", "window_width", "window_height"}


class _Box(QWidget):
    """A rounded rectangle at an exact size, for swatches, bars and radius samples."""

    def __init__(
        self,
        width: int,
        height: int,
        fill: str,
        border: str | None = None,
        radius: int = 0,
    ) -> None:
        super().__init__()
        self.setFixedSize(width, height)
        self._fill, self._border, self._radius = fill, border, radius

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect())
        if self._border:
            half = METRIC.border / 2
            box = box.adjusted(half, half, -half, -half)
            painter.setPen(QPen(QColor(self._border), METRIC.border))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._fill))
        painter.drawRoundedRect(box, self._radius, self._radius)


def _label(
    text: str, style: TextStyle = TYPE.body, tone: str = "", tabular: bool = False
) -> QLabel:
    label = QLabel(text)
    set_text_style(label, style, tabular=tabular)
    if tone:
        label.setProperty("tone", tone)
    return label


def _card(title: str, note: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    pad = METRIC.card_padding
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(SPACE.sm)
    layout.addWidget(_label(title, TYPE.subtitle))
    if note:
        note_label = _label(note, TYPE.small, "muted")
        note_label.setWordWrap(True)
        layout.addWidget(note_label)
    return frame, layout


def _row(*widgets: QWidget, spacing: int = SPACE.sm) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(spacing)
    for widget in widgets:
        row.addWidget(widget)
    row.addStretch(1)
    return row


class TokenGallery(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Offline Analyzer — Design tokens")
        self.setMinimumSize(METRIC.window_min_width, METRIC.window_min_height)
        self.resize(METRIC.window_width, METRIC.window_height)

        content = QWidget()
        page = QVBoxLayout(content)
        pad = METRIC.screen_padding
        page.setContentsMargins(pad, pad, pad, pad)
        page.setSpacing(METRIC.section_gap)

        header = QVBoxLayout()
        header.setSpacing(SPACE.xxs)
        header.addWidget(_label("Design tokens", TYPE.display))
        self._scale = _label("", TYPE.small, "muted", tabular=True)
        header.addWidget(self._scale)
        page.addLayout(header)

        for section in (
            self._colors(),
            self._ramp(),
            self._type(),
            self._numerals(),
            self._spacing(),
            self._metrics(),
            self._radii(),
            self._tones(),
            self._icons_and_motion(),
            self._controls(),
            self._reading(),
        ):
            page.addWidget(section)
        page.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._update_scale()
        handle = self.windowHandle()
        if handle is not None:
            handle.screenChanged.connect(self._update_scale)

    def _update_scale(self) -> None:
        ratio = self.devicePixelRatioF()
        self._scale.setText(
            f"Rendering at {ratio * 100:.0f}% (device pixel ratio {ratio:g}). "
            "Check this window at 100%, 125% and 150% Windows scaling."
        )

    # Sections

    def _colors(self) -> QFrame:
        frame, layout = _card(
            "Colors",
            "Contrast is against surface. Text needs 4.5:1; subtle and danger fall short "
            "on purpose and are for hints and indicators only.",
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(METRIC.section_gap)
        grid.setVerticalSpacing(SPACE.sm)
        columns = 4
        for index, (name, value) in enumerate(token_items(COLOR)):
            grid.addLayout(self._swatch(name, str(value)), index // columns, index % columns)
        layout.addLayout(grid)
        return frame

    def _swatch(self, name: str, value: str) -> QHBoxLayout:
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(_label(name, TYPE.strong))
        # Contrast means nothing for a translucent color (#AARRGGBB).
        note = value
        if len(value) == len("#RRGGBB"):
            note += f"  ·  {contrast_ratio(value, COLOR.surface):.2f}:1"
        text.addWidget(_label(note, TYPE.small, "muted", tabular=True))
        row = QHBoxLayout()
        row.setSpacing(SPACE.sm)
        row.addWidget(_Box(_SWATCH, _SWATCH, value, COLOR.border, RADIUS.control))
        row.addLayout(text)
        row.addStretch(1)
        return row

    def _ramp(self) -> QFrame:
        frame, layout = _card("Neutral and accent ramps", "100 to 900, for pills and tints.")
        for prefix in ("neutral", "accent"):
            steps = [(n, str(v)) for n, v in token_items(RAMP) if n.startswith(prefix)]
            row = QHBoxLayout()
            row.setSpacing(SPACE.xs)
            for name, value in steps:
                cell = QVBoxLayout()
                cell.setSpacing(SPACE.xxs)
                cell.addWidget(_Box(_SWATCH + SPACE.lg, SPACE.xl, value, COLOR.border, RADIUS.tag))
                cell.addWidget(_label(name.split("_")[1], TYPE.small, "muted", tabular=True))
                cell.addWidget(_label(value, TYPE.small, "muted", tabular=True))
                row.addLayout(cell)
            row.addStretch(1)
            layout.addLayout(row)
        return frame

    def _type(self) -> QFrame:
        frame, layout = _card(
            "Type", "Size / weight, and the family Qt actually resolved on this machine."
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(METRIC.section_gap)
        grid.setVerticalSpacing(SPACE.md)
        for index, (name, style) in enumerate(token_items(TYPE)):
            assert isinstance(style, TextStyle)
            spec = f"{name}  ·  {style.size:g} / {style.weight}"
            if style.line_height != 1.0:
                spec += f"  ·  line {style.line_height:g}"
            spec += f"  ·  {QFontInfo(font(style)).family()}"
            grid.addWidget(_label(spec, TYPE.small, "muted", tabular=True), index, 0)
            grid.addWidget(_label(_SAMPLE, style), index, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        return frame

    def _numerals(self) -> QFrame:
        frame, layout = _card(
            "Tabular numerals",
            "Scores and counts use tabular=True so digits share one width and columns align.",
        )
        values = ["0.94", "11.18", "1,111", "708", "٤٨٥٠"]
        row = QHBoxLayout()
        row.setSpacing(SPACE.xxl)
        for heading, tabular in (("Proportional", False), ("Tabular", True)):
            column = QVBoxLayout()
            column.setSpacing(SPACE.xxs)
            column.addWidget(_label(heading, TYPE.small, "muted"))
            for value in values:
                number = _label(value, TYPE.body, tabular=tabular)
                number.setAlignment(Qt.AlignmentFlag.AlignRight)
                column.addWidget(number)
            row.addLayout(column)
        row.addStretch(1)
        layout.addLayout(row)
        return frame

    def _spacing(self) -> QFrame:
        frame, layout = _card("Spacing", "The 4px scale for gaps and margins.")
        for name, size in token_items(SPACE):
            layout.addLayout(
                _row(
                    self._name_cell(name, size),
                    _Box(size, SPACE.md, RAMP.accent_300, radius=RADIUS.tag),
                )
            )
        return frame

    def _metrics(self) -> QFrame:
        frame, layout = _card(
            "Metrics",
            "Heights and widths of the app's fixed parts, drawn to length. Window sizes "
            "are listed only.",
        )
        for name, size in token_items(METRIC):
            if name in _UNDRAWN:
                layout.addLayout(_row(self._name_cell(name, size)))
                continue
            if name.endswith("_ch"):
                bar = _Box(column_width(size), SPACE.xs, RAMP.accent_300, radius=RADIUS.tag)
                cell = self._name_cell(name, size, suffix="ch")
            else:
                bar = _Box(size, SPACE.xs, RAMP.accent_300, radius=RADIUS.tag)
                cell = self._name_cell(name, size)
            layout.addLayout(_row(cell, bar))
        return frame

    def _radii(self) -> QFrame:
        frame, layout = _card("Radius")
        row = QHBoxLayout()
        row.setSpacing(METRIC.section_gap)
        for name, radius in token_items(RADIUS):
            cell = QVBoxLayout()
            cell.setSpacing(SPACE.xs)
            sample = SPACE.xxxl + SPACE.xxl
            cell.addWidget(
                _Box(sample, METRIC.button_primary, COLOR.selection, COLOR.accent, radius)
            )
            cell.addWidget(_label(f"{name}  ·  {radius}", TYPE.small, "muted", tabular=True))
            row.addLayout(cell)
        row.addStretch(1)
        layout.addLayout(row)
        return frame

    def _tones(self) -> QFrame:
        frame, layout = _card(
            "Tones", "Background, text and border triples for pills, tags and banners."
        )
        row = QHBoxLayout()
        row.setSpacing(METRIC.section_gap)
        for tone in Tone:
            sample = _label(tone.name.lower(), TYPE.small_strong, "muted")
            cell = QVBoxLayout()
            cell.setSpacing(SPACE.xxs)
            cell.addWidget(_Box(_SWATCH * 2, SPACE.lg, tone.background, tone.border, RADIUS.tag))
            ratio = contrast_ratio(tone.foreground, tone.background)
            cell.addWidget(sample)
            cell.addWidget(
                _label(
                    f"{tone.background} / {tone.foreground}  ·  {ratio:.2f}:1",
                    TYPE.small,
                    "muted",
                    tabular=True,
                )
            )
            row.addLayout(cell)
        row.addStretch(1)
        layout.addLayout(row)
        return frame

    def _icons_and_motion(self) -> QFrame:
        frame, layout = _card("Icons and motion", "Icon sizes are drawn to size.")
        for name, value in token_items(ICON):
            if name.startswith("stroke"):
                layout.addLayout(_row(self._name_cell(name, value)))
            else:
                box = _Box(value, value, RAMP.accent_300, radius=RADIUS.tag)
                layout.addLayout(_row(self._name_cell(name, value), box))
        for name, value in token_items(MOTION):
            layout.addLayout(_row(self._name_cell(name, value, suffix=" ms")))
        return frame

    def _controls(self) -> QFrame:
        frame, layout = _card(
            "Controls and focus",
            f"Press Tab to move through these: the focus ring is {FOCUS.width}px of accent, "
            f"{FOCUS.offset}px outside the control, and appears for keyboard focus only.",
        )
        primary = QPushButton("Import documents")
        primary.setProperty("variant", "primary")
        secondary = QPushButton("Check again")
        ghost = QPushButton("Clear filters")
        ghost.setProperty("variant", "ghost")
        disabled = QPushButton("Apply")
        disabled.setProperty("variant", "primary")
        disabled.setEnabled(False)
        layout.addLayout(_row(primary, secondary, ghost, disabled))

        search = QLineEdit()
        search.setPlaceholderText("Search documents")
        search.setFixedWidth(METRIC.rail + METRIC.rail)
        invalid = QLineEdit("C:\\missing\\folder")
        invalid.setProperty("invalid", True)
        invalid.setFixedWidth(METRIC.rail)
        kind = QComboBox()
        kind.addItems(["All types", "PDF", "Word", "PowerPoint", "Images"])
        kind.setFixedWidth(METRIC.rail)
        layout.addLayout(_row(search, invalid, kind))

        tones = [
            _label("Default text", TYPE.body),
            _label("Muted metadata", TYPE.body, "muted"),
            _label("Subtle hint", TYPE.body, "subtle"),
            _label("Accent link text", TYPE.body, "accent"),
            _label("Warning text", TYPE.body, "warning"),
            _label("Danger text", TYPE.body, "danger"),
        ]
        layout.addLayout(_row(*tones, spacing=METRIC.section_gap))
        return frame

    def _reading(self) -> QFrame:
        frame, layout = _card(
            "Reading column",
            f"Body type at line height {TYPE.body.line_height:g}, "
            f"{METRIC.reading_column_ch} characters wide. Arabic runs right to left.",
        )
        reader = QTextBrowser()
        reader.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        reader.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        reader.setPlainText(_READING)
        document = reader.document()
        set_line_height(document, TYPE.body)
        # The document's own margin sits inside its text width, the frame outside it.
        document.setTextWidth(reading_column_width() + 2 * document.documentMargin())
        frame_width = 2 * reader.frameWidth()
        reader.setFixedSize(
            int(document.size().width()) + frame_width,
            int(document.size().height()) + frame_width,
        )
        layout.addWidget(reader)
        return frame

    @staticmethod
    def _name_cell(name: str, value: float, suffix: str = "") -> QLabel:
        cell = _label(f"{name}  ·  {value:g}{suffix}", TYPE.small, "muted", tabular=True)
        cell.setFixedWidth(METRIC.rail)
        return cell
