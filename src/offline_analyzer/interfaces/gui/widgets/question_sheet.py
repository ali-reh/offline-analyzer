"""The box that rises over the chat's question field when the chat needs an answer
before it acts (Ali, 2026-11-09: "a pop up from down, like the one Claude offers, so it
can finalize answers with the user"; then "make the questions pop up prettier").

One question at a time: a tag naming it, "Question 1 of 4" and a row of progress dashes,
the question in large type with its hint under it, its likely answers as numbered cards
to click (1-9 on the keyboard), a framed field for an answer in one's own words, then
Back, Skip and Next (Submit on the last), with "Enter to continue - Esc to close" said
quietly. Esc or the close button puts it away and gives the field back. `submitted`
carries the answers: for each question, the answers picked and the words typed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.i18n import language
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets.buttons import Button, IconButton, Variant
from offline_analyzer.interfaces.gui.widgets.icons import Icon
from offline_analyzer.interfaces.gui.widgets.inputs import MessageBox
from offline_analyzer.interfaces.gui.widgets.text import Label
from offline_analyzer.services.interview import Question

#: "Full name? (the person's full name)": the question, and its hint in brackets.
_HINT_AT_END = re.compile(r"^(?P<question>.+?)\s*\((?P<hint>[^()]{3,160})\)\s*$", re.DOTALL)


class QuestionSheet(QFrame):
    """Questions with answers to pick, over the chat's field."""

    #: One list per question: the options picked, then the words typed (if any).
    submitted = Signal(list)
    #: Put away without answering.
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("questionSheet", True)
        self.setAccessibleName("Questions from the assistant")
        # As tall as what it asks, never stretched over the chat.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._questions: list[Question] = []
        self._picked: list[list[int]] = []
        self._typed: list[str] = []
        self._at = 0
        self._arabic = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACE.lg, SPACE.md, SPACE.md, SPACE.md)
        outer.setSpacing(SPACE.sm)

        top = QHBoxLayout()
        top.setSpacing(SPACE.sm)
        self.header = Label("", TYPE.small_strong)
        self.header.setProperty("sheetChip", True)
        top.addWidget(self.header, 0, Qt.AlignmentFlag.AlignVCenter)
        self.step = Label("", TYPE.small, tone="muted")
        top.addWidget(self.step, 0, Qt.AlignmentFlag.AlignVCenter)
        self._dashes_box = QWidget()
        self._dashes = QHBoxLayout(self._dashes_box)
        self._dashes.setContentsMargins(SPACE.xs, 0, 0, 0)
        self._dashes.setSpacing(SPACE.xxs)
        top.addWidget(self._dashes_box, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        self.close_button = IconButton(Icon.CLOSE, "Put the questions away (Esc)")
        self.close_button.clicked.connect(self.dismiss)
        top.addWidget(self.close_button)
        outer.addLayout(top)

        self.question = Label("", TYPE.subtitle, wrap=True)
        outer.addWidget(self.question)
        self.hint = Label("", TYPE.small, tone="muted", wrap=True)
        outer.addWidget(self.hint)

        self._options_box = QWidget()
        self._options = QVBoxLayout(self._options_box)
        self._options.setContentsMargins(0, SPACE.xxs, 0, 0)
        self._options.setSpacing(SPACE.xs)
        outer.addWidget(self._options_box)
        self._option_buttons: list[QPushButton] = []

        self.own_label = Label("Or type your own answer", TYPE.small, tone="muted")
        outer.addWidget(self.own_label)
        self.other = MessageBox(max_lines=4, min_lines=2)
        self.other.setProperty("sheetAnswer", True)
        self.other.setAccessibleName("Your own answer")
        self.other.setToolTip("Type your own answer. Enter goes on; Shift+Enter starts a line.")
        self.other.returnPressed.connect(self.next)
        self.other.textChanged.connect(self._other_typed)
        outer.addWidget(self.other)

        bottom = QHBoxLayout()
        bottom.setSpacing(SPACE.xs)
        self.back_button = Button("Back", Variant.GHOST)
        self.back_button.clicked.connect(self.back)
        bottom.addWidget(self.back_button)
        self.keys = Label("Enter to continue · Esc to close", TYPE.small, tone="subtle")
        bottom.addWidget(self.keys)
        bottom.addStretch(1)
        self.skip_button = Button("Skip", Variant.GHOST)
        self.skip_button.clicked.connect(self.skip)
        bottom.addWidget(self.skip_button)
        self.next_button = Button("Next", Variant.PRIMARY, icon_name=Icon.ARROW_RIGHT)
        self.next_button.clicked.connect(self.next)
        bottom.addWidget(self.next_button)
        outer.addLayout(bottom)
        self.hide()

    # --- asking ----------------------------------------------------------------------

    def ask(self, questions: Sequence[Question], *, arabic: bool = False) -> None:
        """Shows the first of `questions`."""
        self._questions = list(questions)
        self._picked = [[] for _ in self._questions]
        self._typed = ["" for _ in self._questions]
        self._at = 0
        self._arabic = arabic
        # Right to left for Arabic questions, and in the Arabic interface (its words are
        # Arabic there, whatever the questions are in).
        rtl = arabic or language() == "ar"
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )
        if not self._questions:
            return
        self._show_question()
        self.show()
        self._focus_first()

    @property
    def asking(self) -> bool:
        return self.isVisible() and bool(self._questions)

    def _show_question(self) -> None:
        question = self._questions[self._at]
        count = len(self._questions)
        self.header.setText(question.header)
        self.header.setVisible(bool(question.header))
        if count == 1:
            self.step.setText("")
        else:
            self.step.setText(
                f"السؤال {self._at + 1} من {count}"
                if self._arabic
                else f"Question {self._at + 1} of {count}"
            )
        self._draw_dashes(count)
        asked, hint = question.question, ""
        found = _HINT_AT_END.match(asked)
        if found:
            asked, hint = found.group("question"), found.group("hint")
        self.question.setText(asked)
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))
        for button in self._option_buttons:
            self._options.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self._option_buttons = []
        for n, option in enumerate(question.options):
            button = QPushButton(f"{n + 1}    {option}")
            button.setProperty("sheetOption", True)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setChecked(n in self._picked[self._at])
            button.setToolTip(option)
            button.setAccessibleName(option)
            button.clicked.connect(lambda _=False, i=n: self.pick(i))
            self._options.addWidget(button)
            self._option_buttons.append(button)
        self._options_box.setVisible(bool(question.options))
        self.own_label.setVisible(bool(question.options))
        self.own_label.setText("أو اكتب إجابتك" if self._arabic else "Or type your own answer")
        self.other.blockSignals(True)
        self.other.setText(self._typed[self._at])
        self.other.blockSignals(False)
        last = self._at == count - 1
        if self._arabic:
            self.next_button.setText("إرسال" if last else "التالي")
            self.back_button.setText("رجوع")
            self.skip_button.setText("تخطَّ")
            self.keys.setText("Enter للمتابعة · Esc للإغلاق")
        else:
            self.next_button.setText("Submit" if last else "Next")
            self.back_button.setText("Back")
            self.skip_button.setText("Skip")
            self.keys.setText("Enter to continue · Esc to close")
        self.back_button.setVisible(self._at > 0)
        self.skip_button.setVisible(count > 1)
        self._focus_first()

    def _focus_first(self) -> None:
        """The keyboard on the first answer to pick, else on the field: never on the box
        itself (its focus ring drew a second border around it)."""
        if self._option_buttons:
            self._option_buttons[0].setFocus()
        else:
            self.other.setFocus()

    def _draw_dashes(self, count: int) -> None:
        """One dash a question: done and now in the accent, the rest quiet."""
        while self._dashes.count():
            item = self._dashes.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._dashes_box.setVisible(count > 1)
        for n in range(count if count > 1 else 0):
            dash = QFrame()
            dash.setProperty("sheetStep", "done" if n <= self._at else "todo")
            dash.setFixedSize(METRIC.sheet_dash, METRIC.sheet_dash_height)
            self._dashes.addWidget(dash)

    # --- answering ---------------------------------------------------------------------

    def pick(self, n: int) -> None:
        """Option `n` of the question shown: picked (with one answer: picked and on to
        the next question)."""
        question = self._questions[self._at]
        if not 0 <= n < len(question.options):
            return
        picked = self._picked[self._at]
        if question.multi:
            if n in picked:
                picked.remove(n)
            else:
                picked.append(n)
            for i, button in enumerate(self._option_buttons):
                button.setChecked(i in picked)
            return
        self._picked[self._at] = [n]
        self._typed[self._at] = ""
        for i, button in enumerate(self._option_buttons):
            button.setChecked(i == n)
        self.next()

    def _other_typed(self) -> None:
        if not self._questions:
            return
        self._typed[self._at] = self.other.text()
        question = self._questions[self._at]
        if self.other.text().strip() and not question.multi and self._picked[self._at]:
            self._picked[self._at] = []  # their own words in place of a choice
            for button in self._option_buttons:
                button.setChecked(False)

    def next(self) -> None:
        if not self._questions:
            return
        self._typed[self._at] = self.other.text()
        if self._at < len(self._questions) - 1:
            self._at += 1
            self._show_question()
            return
        self.submit()

    def back(self) -> None:
        if self._at > 0:
            self._typed[self._at] = self.other.text()
            self._at -= 1
            self._show_question()

    def skip(self) -> None:
        if not self._questions:
            return
        self._picked[self._at] = []
        self._typed[self._at] = ""
        self.other.blockSignals(True)
        self.other.setText("")
        self.other.blockSignals(False)
        self.next()

    def answers(self) -> list[list[str]]:
        """For each question: the options picked, then the words typed."""
        out = []
        for question, picked, typed in zip(self._questions, self._picked, self._typed, strict=True):
            said = [question.options[i] for i in picked]
            if typed.strip():
                said.append(typed.strip())
            out.append(said)
        return out

    def picked(self) -> list[list[int]]:
        return [list(p) for p in self._picked]

    def submit(self) -> None:
        answers = self.answers()
        self.hide()
        self.submitted.emit(answers)

    def dismiss(self) -> None:
        self.hide()
        self.dismissed.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        if Qt.Key.Key_1 <= key <= Qt.Key.Key_9 and not self.other.hasFocus():
            self.pick(key - Qt.Key.Key_1)
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not self.other.hasFocus():
            self.next()
            event.accept()
            return
        super().keyPressEvent(event)
