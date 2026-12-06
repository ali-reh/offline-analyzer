"""The components every screen is built from.

Screens import from here and add no styling of their own: a look a screen needs that
no component has goes into a component (and its rules into theme/), not into the
screen. `offline-analyzer gui --demo components` shows each one in every state.
"""

from offline_analyzer.interfaces.gui.widgets.buttons import (
    Button,
    IconButton,
    LinkButton,
    ToggleButton,
    Variant,
)
from offline_analyzer.interfaces.gui.widgets.check import CheckBox
from offline_analyzer.interfaces.gui.widgets.containers import Card, HeaderLevel, SectionHeader
from offline_analyzer.interfaces.gui.widgets.feedback import (
    Action,
    BannerKind,
    EmptyState,
    InlineBanner,
    ProgressCard,
    Toast,
)
from offline_analyzer.interfaces.gui.widgets.health import HealthRow
from offline_analyzer.interfaces.gui.widgets.icons import Icon, IconLabel, icon
from offline_analyzer.interfaces.gui.widgets.inputs import (
    FilterChip,
    MessageBox,
    SearchField,
    SegmentedControl,
)
from offline_analyzer.interfaces.gui.widgets.pills import Status, StatusPill, Tag
from offline_analyzer.interfaces.gui.widgets.table import Column, DataTable, TableModel
from offline_analyzer.interfaces.gui.widgets.text import (
    ARABIC_ALIGN,
    Label,
    display_path,
    is_pure_rtl,
    is_rtl,
    isolate,
)
from offline_analyzer.interfaces.gui.widgets.timeline import Timeline, TimelineEntry

__all__ = [
    "ARABIC_ALIGN",
    "Action",
    "BannerKind",
    "Button",
    "Card",
    "CheckBox",
    "Column",
    "DataTable",
    "EmptyState",
    "FilterChip",
    "HeaderLevel",
    "HealthRow",
    "Icon",
    "IconButton",
    "IconLabel",
    "InlineBanner",
    "Label",
    "LinkButton",
    "MessageBox",
    "ProgressCard",
    "SearchField",
    "SectionHeader",
    "SegmentedControl",
    "Status",
    "StatusPill",
    "TableModel",
    "Tag",
    "Timeline",
    "TimelineEntry",
    "Toast",
    "ToggleButton",
    "Variant",
    "display_path",
    "icon",
    "is_pure_rtl",
    "is_rtl",
    "isolate",
]
