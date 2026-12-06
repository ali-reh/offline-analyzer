""" "Are you sure?" -- asked before anything that changes, creates or removes something.

The app is for people who are not technical, so nothing that changes their files or
library happens on one click by mistake: `ask()` says what will happen in plain words
and offers two clearly named buttons, the safe one the default (Enter or Esc keeps
things as they are).

Tests answer for the person: `AUTO_ANSWER` set to True or False answers every
question at once and records it in `ASKED`, so a test can check what was asked.
"""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget

#: For tests: an answer given to every question without showing it. None shows it.
AUTO_ANSWER: bool | None = None
#: For tests: the questions asked while AUTO_ANSWER was set.
ASKED: list[str] = []


def ask(
    parent: QWidget | None,
    question: str,
    detail: str = "",
    *,
    yes: str = "Yes, go ahead",
    no: str = "No, keep it as it is",
    danger: bool = False,
) -> bool:
    """True when the person chose `yes`. `danger` marks a step that removes or
    replaces something, so the box says so with its warning icon."""
    if AUTO_ANSWER is not None:
        ASKED.append(question)
        return AUTO_ANSWER
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    box.setWindowTitle("Are you sure?")
    box.setText(question)
    if detail:
        box.setInformativeText(detail)
    go = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    keep = box.addButton(no, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    return box.clickedButton() is go


#: For tests: the key `choose()` picks without showing anything. None: with
#: AUTO_ANSWER True the first option is picked, with False none is.
AUTO_CHOICE: str | None = None


def choose(
    parent: QWidget | None,
    question: str,
    detail: str,
    options: list[tuple[str, str]],
    *,
    cancel: str = "Cancel",
) -> str | None:
    """One of several ways to go on, each a clearly named button, as (key, label);
    the key of the one chosen, or None for `cancel` (also Esc, and the default)."""
    if AUTO_CHOICE is not None or AUTO_ANSWER is not None:
        ASKED.append(question)
        if AUTO_CHOICE is not None:
            return AUTO_CHOICE
        return options[0][0] if AUTO_ANSWER and options else None
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Choose how to go on")
    box.setText(question)
    if detail:
        box.setInformativeText(detail)
    buttons = [
        (box.addButton(label, QMessageBox.ButtonRole.AcceptRole), key) for key, label in options
    ]
    keep = box.addButton(cancel, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    clicked = box.clickedButton()
    return next((key for button, key in buttons if button is clicked), None)
