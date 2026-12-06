"""Settings' "Your house style" card (Ali, 2026-11-03): the look every document gets
before the person receives it (1A), and any Word file restyled to it (1C).

Set by describing it in a sentence -- the template model reads it -- or with the
controls; the sample below shows it as it will look. Nothing changes until Save, and
the style stays off (documents keep their template's look) until it is saved.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QSpinBox,
    QTextBrowser,
    QWidget,
)

from offline_analyzer.core.models import HouseStyle
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Button,
    Card,
    Label,
    MessageBox,
    Toast,
    Variant,
    dialogs,
)
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, Skeleton
from offline_analyzer.interfaces.gui.workers import WorkContext, Worker
from offline_analyzer.services.template_generation import FONTS

SAME_FONT = "Same as the text"
MARGINS = {"normal": "Normal", "narrow": "Narrow", "wide": "Wide"}
_COLORS = (
    ("heading_color", "Headings"),
    ("text_color", "Text"),
    ("table_header_color", "Table headings"),
)


class HouseStyleCard(Card):
    """The house style, edited and saved; and Word files restyled to it."""

    #: A Worker started: listed under Tasks running.
    work_started = Signal(object)

    def __init__(self, services: AppServices) -> None:
        super().__init__("Your house style")
        self._services = services
        self._colors: dict[str, str] = {}
        self._logo: Path | None = None
        self._loading = False
        self.body.addWidget(
            Label(
                "The look every document gets before you receive it -- its Word file and "
                "its PDF: what you fill, templates you extract, documents made from a "
                "list. Off until you save it here; each document can opt out under its "
                "More options.",
                TYPE.small,
                tone="secondary",
                wrap=True,
            )
        )
        self.enabled = QCheckBox("Style every document I make")
        set_text_style(self.enabled, TYPE.body)
        self.enabled.toggled.connect(self._show)
        self.body.addWidget(self.enabled)

        # Described in a sentence: the model reads it.
        describe = QHBoxLayout()
        describe.setSpacing(SPACE.xs)
        self.description = MessageBox()
        set_text_style(self.description, TYPE.body)
        self.description.setAccessibleName("Describe your style")
        self.description.setPlaceholderText(
            'Describe it: "navy headings, Arial 11, narrow margins, logo on the right"'
        )
        self.description.returnPressed.connect(self.describe)
        describe.addWidget(self.description, 1)
        self.describe_button = Button("Use these words", compact=True)
        self.describe_button.setToolTip(
            "The assistant reads what you wrote and sets the controls below. Nothing is "
            "saved until you press Save."
        )
        self.describe_button.clicked.connect(self.describe)
        describe.addWidget(self.describe_button)
        self.body.addLayout(describe)
        #: While the model reads the words into the controls.
        self.describe_skeleton = Skeleton(Shape.LINES, 2)
        self.describe_skeleton.hide()
        self.body.addWidget(self.describe_skeleton)

        # Or set with the controls.
        form = QFormLayout()
        form.setHorizontalSpacing(SPACE.md)
        form.setVerticalSpacing(SPACE.xs)
        self.font_box = QComboBox()
        self.font_box.addItems(list(FONTS))
        self.size_box = QSpinBox()
        self.size_box.setRange(8, 16)
        self.size_box.setSuffix(" pt")
        self.heading_font = QComboBox()
        # Words through addItem (in the interface language); the fonts' names as they are.
        self.heading_font.addItem(SAME_FONT)
        self.heading_font.addItems(list(FONTS))
        self.color_buttons: dict[str, Button] = {}
        for key, name in _COLORS:
            button = Button("", compact=True)
            button.setAccessibleName(f"{name} colour")
            button.clicked.connect(lambda _=False, k=key: self.pick_color(k))
            self.color_buttons[key] = button
        self.page = QComboBox()
        self.page.addItems(["A4", "Letter"])
        self.margins = QComboBox()
        for key, name in MARGINS.items():
            self.margins.addItem(name, key)
        # A header of two lines is a name over an address: Enter starts the next one.
        self.header_text = MessageBox(sends=False, max_lines=3)
        self.header_text.setAccessibleName("Text at the top of every page")
        self.header_text.setPlaceholderText("At the top of every page (optional)")
        self.footer_text = MessageBox(sends=False, max_lines=3)
        self.footer_text.setAccessibleName("Text at the bottom of every page")
        self.footer_text.setPlaceholderText("At the bottom of every page (optional)")
        self.page_numbers = QCheckBox("Number the pages")
        logo = QHBoxLayout()
        logo.setSpacing(SPACE.xs)
        self.logo_name = Label("No logo", TYPE.small, tone="secondary")
        logo.addWidget(self.logo_name, 1)
        self.logo_button = Button("Choose…", compact=True)
        self.logo_button.clicked.connect(self.choose_logo)
        logo.addWidget(self.logo_button)
        self.logo_remove = Button("Remove", Variant.GHOST, compact=True)
        self.logo_remove.clicked.connect(lambda: self._set_logo(None))
        logo.addWidget(self.logo_remove)
        self.logo_side = QComboBox()
        for side in ("On the right", "On the left"):
            self.logo_side.addItem(side)
        logo.addWidget(self.logo_side)
        for widget in (
            self.font_box,
            self.heading_font,
            self.page,
            self.margins,
            self.logo_side,
            self.size_box,
            self.header_text,
            self.footer_text,
            self.page_numbers,
        ):
            set_text_style(widget, TYPE.body)
            for signal in ("currentIndexChanged", "valueChanged", "textChanged", "toggled"):
                if hasattr(widget, signal):
                    getattr(widget, signal).connect(self._show)
        form.addRow("Font", self.font_box)
        form.addRow("Text size", self.size_box)
        form.addRow("Headings font", self.heading_font)
        for key, name in _COLORS:
            form.addRow(f"{name} colour", self.color_buttons[key])
        form.addRow("Page", self.page)
        form.addRow("Margins", self.margins)
        form.addRow("Header", self.header_text)
        form.addRow("Footer", self.footer_text)
        form.addRow("", self.page_numbers)
        form.addRow("Logo", logo)
        self.controls = QWidget()
        self.controls.setLayout(form)
        self.body.addWidget(self.controls)

        # How it will look.
        self.sample = QTextBrowser()
        self.sample.setAccessibleName("How your documents will look")
        self.sample.setMinimumHeight(METRIC.rail)
        self.body.addWidget(self.sample)

        actions = QHBoxLayout()
        actions.setSpacing(SPACE.xs)
        self.restyle_button = Button("Restyle a Word file…", compact=True)
        self.restyle_button.setToolTip(
            "Pick Word files: each is copied as “name (styled)” beside it, with "
            "your style -- and as a PDF too when this computer can make one. The file "
            "you pick is not changed."
        )
        self.restyle_button.clicked.connect(self.restyle)
        actions.addWidget(self.restyle_button)
        actions.addStretch(1)
        self.save_button = Button("Save", Variant.PRIMARY, compact=True)
        self.save_button.clicked.connect(self.save)
        actions.addWidget(self.save_button)
        self.body.addLayout(actions)
        self.load()

    # --- reading and showing ------------------------------------------------------

    def load(self) -> None:
        house = self._services.house_style
        if house is not None:
            self.put(house.get())

    def put(self, style: HouseStyle) -> None:
        """Show `style` in the controls (saved, or read from a sentence)."""
        self._loading = True
        self.enabled.setChecked(style.enabled)
        self.font_box.setCurrentText(style.font)
        self.size_box.setValue(style.font_size)
        if style.heading_font:
            self.heading_font.setCurrentText(style.heading_font)
        else:
            self.heading_font.setCurrentIndex(0)  # SAME_FONT
        self._colors = {key: getattr(style, key) for key, _ in _COLORS}
        self.page.setCurrentText(style.page_size)
        self.margins.setCurrentIndex(max(self.margins.findData(style.margins), 0))
        self.header_text.setText(style.header_text)
        self.footer_text.setText(style.footer_text)
        self.page_numbers.setChecked(style.page_numbers)
        self.logo_side.setCurrentIndex(0 if style.logo_position == "right" else 1)
        self._set_logo(style.logo)
        self._loading = False
        self._show()

    def chosen(self) -> HouseStyle:
        """What the controls say now."""
        margins = str(self.margins.currentData())
        heading = self.heading_font.currentText() if self.heading_font.currentIndex() else ""
        return HouseStyle(
            enabled=self.enabled.isChecked(),
            font=self.font_box.currentText(),
            font_size=self.size_box.value(),
            heading_font=heading,
            page_size="Letter" if self.page.currentText() == "Letter" else "A4",
            margins=margins,  # type: ignore[arg-type]
            header_text=self.header_text.text().strip(),
            footer_text=self.footer_text.text().strip(),
            page_numbers=self.page_numbers.isChecked(),
            logo=self._logo,
            logo_position="right" if self.logo_side.currentIndex() == 0 else "left",
            **self._colors,
        )

    def _show(self) -> None:
        if self._loading:
            return
        style = self.chosen()
        self.controls.setEnabled(style.enabled)
        self.sample.setEnabled(style.enabled)
        for key, button in self.color_buttons.items():
            # A swatch of the colour itself, and its code.
            swatch = QPixmap(ICON.control, ICON.control)
            swatch.fill(QColor(self._colors[key]))
            button.setIcon(QIcon(swatch))
            button.setText(self._colors[key])
        self.sample.setHtml(sample_html(style))

    # --- changing it -------------------------------------------------------------------

    def pick_color(self, key: str) -> None:
        chosen = QColorDialog.getColor(QColor(self._colors[key]), self, "Choose a colour")
        if chosen.isValid():
            self._colors[key] = chosen.name().upper()
            self._show()

    def choose_logo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose your logo", "", "Images (*.png *.jpg *.jpeg)"
        )
        if path:
            self._set_logo(Path(path))

    def _set_logo(self, logo: Path | None) -> None:
        self._logo = logo
        self.logo_name.setText(logo.name if logo is not None else "No logo")
        self.logo_remove.setEnabled(logo is not None)
        self._show()

    def describe(self) -> None:
        """The style in the person's words, read by the model into the controls."""
        house, words = self._services.house_style, self.description.text().strip()
        if house is None or not words:
            return
        self.describe_button.setEnabled(False)
        self.describe_skeleton.show()
        worker = Worker(lambda _c: house.describe(words), title="Reading your style", parent=self)

        def done(style: HouseStyle) -> None:
            self.put(style.model_copy(update={"enabled": True, "logo": self._logo}))
            Toast.show_in(
                self.window(), "Set from your words. Look at the sample, then press Save."
            )

        worker.result.connect(done)
        worker.error.connect(lambda e: Toast.show_in(self.window(), str(e)))

        def finished() -> None:
            self.describe_button.setEnabled(True)
            self.describe_skeleton.hide()

        worker.finished.connect(finished)
        self.work_started.emit(worker)
        worker.start()

    def save(self) -> None:
        house = self._services.house_style
        if house is None:
            return
        style = self.chosen()
        if not dialogs.ask(
            self,
            "Save your house style?"
            if style.enabled
            else "Save, with documents keeping their own look?",
            "Every document you make from now on gets this look, in Word and PDF. "
            "Documents already made are not changed."
            if style.enabled
            else "Documents keep their template's own look until you turn this on.",
            yes="Yes, save it",
        ):
            return
        house.save(style)
        Toast.show_in(self.window(), "Your house style is saved.")

    def restyle(self) -> None:
        """Word files the person picks, copied with the house style (1C)."""
        house = self._services.house_style
        if house is None:
            return
        picked = list(self._services.choose_files(self) or [])
        words = [p for p in picked if p.suffix.lower() == ".docx"]
        if not words:
            if picked:
                Toast.show_in(self.window(), "Only Word files (.docx) can be restyled.")
            return
        style = self.chosen()
        pdf = " and as a PDF" if house.can_make_pdf() else ""
        if not dialogs.ask(
            self,
            "Restyle 1 Word file?" if len(words) == 1 else f"Restyle {len(words)} Word files?",
            f"Each is copied beside it as “name (styled)”{pdf}, with the style "
            "shown here. The files you picked are not changed.",
            yes="Yes, restyle",
        ):
            return
        house.save(style.model_copy(update={"enabled": house.get().enabled}))

        def work(context: WorkContext) -> list[Path]:
            made: list[Path] = []
            for number, path in enumerate(words):
                context.check()
                context.report(number, len(words), f"Restyling {path.name}")
                made += house.restyle(path)
            return made

        def done(made: list[Path]) -> None:
            Toast.show_in(self.window(), "Made " + ", ".join(p.name for p in made) + ".")
            if made:
                self._services.show_in_folder(made[0])

        worker = Worker(work, title="Restyling Word files", parent=self)
        worker.result.connect(done)
        worker.error.connect(lambda e: Toast.show_in(self.window(), str(e)))
        self.work_started.emit(worker)
        worker.start()


def sample_html(style: HouseStyle) -> str:
    """A short page in `style`: a heading, a line of text, a small table."""
    heading_font = escape(style.heading_font or style.font)
    font = escape(style.font)
    header = escape(style.header_text)
    footer = escape(style.footer_text)
    top = f'<p style="color:{style.text_color}"><small>{header}</small></p>' if header else ""
    bottom = " &middot; ".join(
        part for part in (footer, "Page 1" if style.page_numbers else "") if part
    )
    return (
        f"<div style=\"font-family:'{font}'; font-size:{style.font_size}pt; "
        f'color:{style.text_color}">{top}'
        f"<h2 style=\"font-family:'{heading_font}'; color:{style.heading_color}\">"
        "Project proposal</h2>"
        "<p>This is how the text of your documents will look, in "
        f"{font}, {style.font_size} pt.</p>"
        f'<table cellpadding="{SPACE.xs}" cellspacing="0" border="1">'
        f'<tr style="background:{style.table_header_color}"><th>Task</th><th>Due</th></tr>'
        "<tr><td>Research</td><td>1 March</td></tr></table>"
        f"<p><small>{bottom}</small></p></div>"
    )
