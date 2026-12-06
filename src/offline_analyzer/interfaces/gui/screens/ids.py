"""The one list of screens: the rail, the Ctrl+1..9 shortcuts and the command palette
are all built from it."""

from __future__ import annotations

from enum import Enum

from offline_analyzer.interfaces.gui.widgets.icons import Icon


class Group(Enum):
    LIBRARY = "Library"
    ACTIONS = "Actions"
    KNOWLEDGE = "Knowledge"
    PINNED = ""  # Settings & health, at the bottom of the rail


class ScreenId(Enum):
    OVERVIEW = ("Overview", Icon.OVERVIEW, Group.LIBRARY)
    DOCUMENTS = ("Documents", Icon.DOCUMENT, Group.LIBRARY)
    SEARCH = ("Search", Icon.SEARCH, Group.LIBRARY)
    IMPORT = ("Import", Icon.IMPORT, Group.ACTIONS)
    ORGANIZE = ("Organize", Icon.FOLDER, Group.ACTIONS)
    EXPORT = ("Export", Icon.EXPORT, Group.ACTIONS)
    ENTITIES = ("Entities", Icon.ENTITIES, Group.KNOWLEDGE)
    CHAT = ("Chat", Icon.CHAT, Group.KNOWLEDGE)
    SETTINGS = ("Settings & health", Icon.SETTINGS, Group.PINNED)

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def icon(self) -> Icon:
        return self.value[1]

    @property
    def group(self) -> Group:
        return self.value[2]
