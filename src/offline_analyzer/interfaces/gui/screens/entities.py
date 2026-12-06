"""KNOWLEDGE: Entities.

Where the history work becomes visible: who someone is, how that changed, and which
page says so. A list of people, organizations and places, filtered by kind; for the
one selected, a profile (initials, other spellings, first seen, how often and where
it is mentioned), the timeline of its changes with each entry's source one click from
the page it came from, the entities it is connected to, and -- when the resolver
could not decide -- the possible duplicate, to merge or keep separate.

Entities live in SQLite (ADR-0002), so none of this needs Neo4j. With Neo4j switched
on but not running, the screen says so and how to fix it, and keeps working.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.errors import GraphUnavailableError
from offline_analyzer.core.models import (
    DuplicateCandidate,
    DuplicateVerdict,
    EntityPicture,
    HealthReport,
    HealthState,
)
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen
from offline_analyzer.interfaces.gui.screens.common import short_date
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.fonts import font, set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, RAMP, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    BannerKind,
    Button,
    Card,
    Column,
    DataTable,
    Icon,
    InlineBanner,
    Label,
    LinkButton,
    SearchField,
    SegmentedControl,
    Timeline,
    TimelineEntry,
    Toast,
    Variant,
    is_rtl,
    isolate,
)
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, SkeletonCover
from offline_analyzer.interfaces.gui.workers import WorkContext, run_in_background

#: The extractor's labels (ner.entity_types) and their shorter forms.
_KIND = {
    "PERSON": "Person",
    "ORG": "Organization",
    "ORGANIZATION": "Organization",
    "PLACE": "Place",
    "LOCATION": "Place",
}
#: The types a person can file an entity under (ner.entity_types' defaults).
TYPES = ["PERSON", "ORGANIZATION", "LOCATION", "EVENT", "PRODUCT"]
ALL = "All"
#: The filter's options, and the kind each one keeps.
KINDS = {ALL: None, "People": "Person", "Organizations": "Organization", "Places": "Place"}
#: The health check's name for the graph, as the health service reports it.
_GRAPH_CHECK = "Neo4j graph"


@dataclass(frozen=True)
class EntityRow:
    id: str
    name: str
    kind: str
    mentions: int
    documents: int


@dataclass(frozen=True)
class Profile:
    picture: EntityPicture
    mentions: int
    documents: int
    duplicate: DuplicateCandidate | None
    other_name: str | None


#: The Arabic definite article: a name such as "the trade ministry" is initialled by
#: the first letter after it, not by the article's alef.
_ARTICLE = "ال"
#: Zero-width non-joiner: two Arabic initials side by side would otherwise join into
#: what reads as a two-letter word.
_ZWNJ = "‌"


def initials(name: str) -> str:
    """Up to two letters for the badge: the first word's and the last word's."""
    words = [word for word in name.replace("-", " ").split() if word[0].isalpha()]
    if not words:
        return name[:1].upper()
    letters = [_initial(word) for word in (words if len(words) == 1 else (words[0], words[-1]))]
    joiner = _ZWNJ if all(is_rtl(letter) for letter in letters) else ""
    return joiner.join(letters).upper()


def _initial(word: str) -> str:
    if word.startswith(_ARTICLE) and len(word) > len(_ARTICLE):
        return word[len(_ARTICLE)]
    return word[0]


class Initials(QWidget):
    """A round badge with an entity's initials: a face for a name, without a photo."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.text = initials(name)
        self.setFixedSize(METRIC.avatar, METRIC.avatar)
        self.setAccessibleName(f"Initials {self.text}")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(RAMP.accent_100))
        painter.drawEllipse(QRectF(self.rect()))
        painter.setPen(QColor(RAMP.accent_700))
        painter.setFont(font(TYPE.subtitle))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text)


class EntitiesScreen(Screen):
    loading_text = "Reading people and organizations"
    loading_skeleton = ((Shape.ROWS, 8),)

    #: A timeline entry's source: open that document at that page.
    open_document = Signal(str, int)
    #: The Neo4j banner's Check again.
    health_check_requested = Signal()

    def __init__(self, services: AppServices) -> None:
        super().__init__(
            ScreenId.ENTITIES, "People, organizations and places, and how they changed."
        )
        self._services = services
        self._all: list[EntityRow] = []
        self._rows: list[EntityRow] = []
        self._wanted: str | None = None
        self.profile: Profile | None = None
        self.timeline: Timeline | None = None
        self.related: list[LinkButton] = []
        self.duplicate_banner: InlineBanner | None = None

        # With Neo4j on and unreachable: what to do, above everything else.
        self.graph_banner: InlineBanner | None = None
        self._banner_slot = QVBoxLayout()
        self._banner_slot.setContentsMargins(0, 0, 0, 0)
        self.body.addLayout(self._banner_slot)

        row = QHBoxLayout()
        row.setSpacing(METRIC.section_gap)

        people = Card(padded=False)
        filters = QHBoxLayout()
        filters.setContentsMargins(SPACE.md, SPACE.md, SPACE.md, SPACE.xs)
        self.kind = SegmentedControl(list(KINDS), label="Show")
        self.kind.changed.connect(lambda _: self._filter())
        filters.addWidget(self.kind)
        filters.addStretch(1)
        people.body.addLayout(filters)
        self.table = DataTable(
            [
                Column("Name", lambda r: r.name),
                Column("Kind", lambda r: r.kind, width=METRIC.rail // 2),
                Column("Mentions", lambda r: r.mentions, numeric=True, width=METRIC.rail // 3),
            ],
            label="People, organizations and places",
        )
        self.table.selectionModel().selectionChanged.connect(self._selected)
        people.body.addWidget(self.table)
        row.addWidget(people, 2)

        self._profile = QWidget()
        self._profile_column = QVBoxLayout(self._profile)
        self._profile_column.setContentsMargins(0, 0, 0, 0)
        self._profile_column.setSpacing(SPACE.md)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setAccessibleName("Profile")
        scroll.setWidget(self._profile)
        row.addWidget(scroll, 3)
        self._profile_cover = SkeletonCover(scroll, Shape.DETAIL, 6)
        self.body.addLayout(row, 1)

    # --- the list -----------------------------------------------------------

    def load(self) -> None:
        def read(_: WorkContext) -> list[EntityRow]:
            store = self._services.entities
            rows = []
            for entity in store.list_entities():
                mentions, documents = store.mention_counts(entity.id)
                rows.append(
                    EntityRow(
                        entity.id,
                        entity.canonical_name,
                        _kind(entity.entity_type),
                        mentions,
                        documents,
                    )
                )
            return sorted(rows, key=lambda r: (-r.mentions, r.name.casefold()))

        self.run(
            read,
            what=self.loading_text,
            on_result=self._show,
            empty_when=lambda rows: not rows,
            empty=self.empty_spec(),
        )

    def _show(self, rows: list[EntityRow]) -> None:
        shown = self.profile.picture.entity.id if self.profile is not None else None
        self._all = rows
        self._filter(keep=self._wanted or shown)

    def _filter(self, keep: str | None = None) -> None:
        """Show the rows of the chosen kind, keeping the selection when it survives."""
        keep = keep or self._wanted
        if keep is None and (index := self.table.selected_row()) is not None:
            keep = self._rows[index].id
        wanted = KINDS[self.kind.current()]
        self._rows = [r for r in self._all if wanted is None or r.kind == wanted]
        self.table.set_rows(self._rows)
        if keep is not None and any(r.id == keep for r in self._rows):
            self.select_entity(keep)
        elif self._rows:
            self.table.select_row(0)
        else:
            self._clear_profile()

    def select_entity(self, entity_id: str) -> None:
        """Select an entity, as the Documents screen's Entities tab and a related entity
        ask. Remembered while the list is still loading; the kind filter goes back to
        All when it would hide the entity asked for."""
        self._wanted = entity_id
        index = next((i for i, r in enumerate(self._rows) if r.id == entity_id), None)
        if index is None and any(r.id == entity_id for r in self._all):
            self.kind.set_current(ALL)  # refilters, and comes back here
            return
        if index is None:
            return
        self._wanted = None
        if self.table.selected_row() == index:
            self._selected()  # already selected: read it again, it may have changed
        else:
            self.table.select_row(index)
        self.table.scrollTo(self.table.model().index(index, 0))

    # --- the profile --------------------------------------------------------

    def _selected(self) -> None:
        index = self.table.selected_row()
        if index is None:
            return
        entity_id = self._rows[index].id
        self._profile_cover.start()
        run_in_background(
            lambda: self._read_profile(entity_id),
            on_done=self._show_profile,
            on_failed=lambda _error: self._profile_cover.stop(),
            context=self,
        )

    def _read_profile(self, entity_id: str) -> Profile | None:
        store = self._services.entities
        picture = store.entity_picture(entity_id)
        if picture is None:
            return None
        mentions, documents = store.mention_counts(entity_id)
        duplicate = next(
            (d for d in store.list_duplicates() if entity_id in (d.entity_id, d.other_id)), None
        )
        other_name = None
        if duplicate is not None:
            other_id = (
                duplicate.other_id if duplicate.entity_id == entity_id else duplicate.entity_id
            )
            other = store.entity_picture(other_id)
            other_name = other.entity.canonical_name if other is not None else None
        return Profile(picture, mentions, documents, duplicate, other_name)

    def _clear_profile(self) -> None:
        self.profile, self.timeline, self.related, self.duplicate_banner = None, None, [], None
        while self._profile_column.count():
            item = self._profile_column.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def _show_profile(self, profile: object) -> None:
        index = self.table.selected_row()
        if not isinstance(profile, Profile) or index is None:
            return
        if self._rows[index].id != profile.picture.entity.id:
            return  # a newer selection's profile is on its way
        self._profile_cover.stop()
        self._clear_profile()
        self.profile = profile
        picture = profile.picture
        if profile.duplicate is not None and profile.other_name:
            candidate = profile.duplicate
            self.duplicate_banner = InlineBanner(
                BannerKind.INFO,
                f"This may be the same as {isolate(profile.other_name)}",
                f"{candidate.reason}. Merging keeps every mention and can be undone.",
                fix=Action("Merge", lambda: self.merge(candidate)),
                secondary=Action("Keep separate", lambda: self.keep_separate(candidate)),
            )
            self._profile_column.addWidget(self.duplicate_banner)
        self._profile_column.addWidget(self._who(profile))
        self._profile_column.addWidget(self._history(picture))
        if picture.connections:
            self._profile_column.addWidget(self._connections(picture))
        self._profile_column.addStretch(1)

    def _who(self, profile: Profile) -> Card:
        entity = profile.picture.entity
        card = Card()
        head = QHBoxLayout()
        head.setSpacing(SPACE.md)
        head.addWidget(Initials(entity.canonical_name), 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(SPACE.xxs)
        text.addWidget(Label(entity.canonical_name, TYPE.title, wrap=True))
        first = min(
            (e.state.valid_from for e in profile.picture.timeline if e.state.valid_from),
            default=None,
        )
        facts = [_kind(entity.entity_type)]
        if first is not None:
            facts.append(f"First seen {short_date(first)}")
        mentions = "mention" if profile.mentions == 1 else "mentions"
        documents = "document" if profile.documents == 1 else "documents"
        facts.append(f"{profile.mentions:,} {mentions} in {profile.documents:,} {documents}")
        # Each fact in the interface language: the line as a whole is in no catalog.
        self.facts = Label(
            " · ".join(t(fact) for fact in facts), TYPE.small, tone="secondary", wrap=True
        )
        text.addWidget(self.facts)
        if entity.aliases:
            text.addWidget(
                Label(
                    "Also written: " + " · ".join(entity.aliases),
                    TYPE.small,
                    tone="muted",
                    wrap=True,
                )
            )
        head.addLayout(text, 1)
        # The model gets some of these wrong; the fix belongs where the mistake shows.
        self.edit_button = Button("Edit…")
        self.edit_button.setAccessibleName(f"Edit {entity.canonical_name}")
        self.edit_button.clicked.connect(self.edit_entity)
        head.addWidget(self.edit_button, 0, Qt.AlignmentFlag.AlignTop)
        self.delete_button = Button("Delete", Variant.GHOST)
        self.delete_button.setAccessibleName(f"Delete {entity.canonical_name}")
        self.delete_button.clicked.connect(self.delete_entity)
        head.addWidget(self.delete_button, 0, Qt.AlignmentFlag.AlignTop)
        card.body.addLayout(head)
        return card

    def _history(self, picture: EntityPicture) -> Card:
        card = Card("How it changed")
        if not picture.timeline:
            card.body.addWidget(
                Label("No dated changes found yet.", TYPE.body, tone="secondary", wrap=True)
            )
            return card
        self.timeline = Timeline(
            [
                TimelineEntry(
                    short_date(entry.state.valid_from) or "Undated",
                    str(entry.state.attributes.get("summary") or _describe(entry.state.attributes)),
                    _source(entry.document_title, entry.page),
                )
                for entry in picture.timeline
            ]
        )
        entries = picture.timeline
        self.timeline.source_opened.connect(
            lambda i: self.open_document.emit(
                entries[i].state.source_document_id, entries[i].page or 1
            )
        )
        card.body.addWidget(self.timeline)
        return card

    def _connections(self, picture: EntityPicture) -> Card:
        card = Card("Related")
        # One edge recorded from both ends reads the same twice; say it once.
        unique = {(c.entity_id, c.relation_type): c for c in picture.connections}
        for connection in unique.values():
            line = QHBoxLayout()
            line.setSpacing(SPACE.xs)
            link = LinkButton(connection.canonical_name)
            link.clicked.connect(lambda _=False, c=connection.entity_id: self.select_entity(c))
            self.related.append(link)
            line.addWidget(link)
            line.addWidget(
                Label(
                    f"{_kind(connection.entity_type)} · {connection.relation_type}",
                    TYPE.small,
                    tone="muted",
                    elide=True,
                ),
                1,
            )
            card.body.addLayout(line)
        return card

    # --- a person's corrections -----------------------------------------------

    def edit_entity(self) -> None:
        """Rename the entity shown, or file it under another type."""
        if self.profile is None:
            return
        entity = self.profile.picture.entity
        others = [row for row in self._all if row.id != entity.id]
        dialog = EditEntityDialog(entity.canonical_name, entity.entity_type, self, others=others)
        self.edit_dialog = dialog  # for tests, which answer it instead of a person
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.merge_into is not None:
            self.merge_into(entity.id, dialog.merge_into, dialog.merged_name)
            return
        name, entity_type = dialog.values()
        if (name, entity_type) == (entity.canonical_name, entity.entity_type):
            return
        store = self._services.entities

        def saved(_: object) -> None:
            Toast.show_in(self.window(), f"Saved {isolate(name)}.")
            self._wanted = entity.id
            self.load()

        run_in_background(
            lambda: store.update_entity(entity.id, name=name, entity_type=entity_type),
            on_done=saved,
            on_failed=self._failed("Not saved"),
            context=self,
        )

    def merge_into(self, entity_id: str, other: EntityRow, name: str = "") -> None:
        """Join the record shown to `other`, because a person said they are the same
        thing -- not because the duplicate queue proposed the pair.

        `name` is which of the two names the one record keeps, and it decides which
        way the merge runs rather than being applied afterwards. An entity cannot be
        renamed to a name another entity still holds -- (entity_type, canonical_name)
        is unique, and the record being folded away holds exactly that name -- so
        keeping the other name means folding the other way instead. Nothing is lost
        either direction: a merge carries the names it absorbs across as spellings.

        The same call the duplicate queue makes, so it is undone the same way, and
        the profile lands on the record that survives.
        """
        store = self._services.entities
        kept_name = name or other.name
        if kept_name == other.name:
            keep_id, gone_id = other.id, entity_id
        else:
            keep_id, gone_id = entity_id, other.id

        def merge(_: WorkContext) -> None:
            store.merge_entities(keep_id, gone_id)

        def merged(_: object) -> None:
            self._wanted = keep_id
            Toast.show_in(
                self.window(),
                f"Merged as {isolate(kept_name)}. Every mention is kept.",
                undo=lambda: self._separate(gone_id),
            )
            QTimer.singleShot(0, self.load)  # after the run lands, or READY hides the reload

        self.run(merge, what="Merging the two records", on_result=merged)

    def _separate(self, merged_id: str) -> None:
        """Undo a merge nobody was asked about, so there is no verdict to put back."""
        store = self._services.entities
        self._wanted = merged_id
        self.run(
            lambda _: store.unmerge_entities(merged_id),
            what="Separating the two records again",
            on_result=lambda _: QTimer.singleShot(0, self.load),
        )

    def _failed(self, what: str) -> Callable[[Exception], None]:
        def tell(error: Exception) -> None:
            Toast.show_in(self.window(), f"{what}: {error}")

        return tell

    def confirm_delete(self, name: str, mentions: int) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Delete entity")
        box.setText(f"Delete {isolate(name)}?")
        found = "mention" if mentions == 1 else "mentions"
        box.setInformativeText(
            f"Its {mentions:,} {found}, history and connections are removed, and it "
            "will not be found again in later imports. The documents are not changed."
        )
        delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("Keep it", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is delete

    def delete_entity(self) -> None:
        """Delete the entity shown, once confirmed, and remember it as rejected."""
        if self.profile is None:
            return
        entity = self.profile.picture.entity
        if not self.confirm_delete(entity.canonical_name, self.profile.mentions):
            return
        store = self._services.entities

        def deleted(_: object) -> None:
            Toast.show_in(self.window(), f"Deleted {isolate(entity.canonical_name)}.")
            self._clear_profile()
            self.load()

        run_in_background(
            lambda: store.delete_entity(entity.id),
            on_done=deleted,
            on_failed=self._failed("Not deleted"),
            context=self,
        )

    # --- duplicates ---------------------------------------------------------

    def merge(self, candidate: DuplicateCandidate) -> None:
        """Fold the other record into the one the resolver matched against; every
        mention, change and connection moves with it."""
        store = self._services.entities
        keep, gone = candidate.entity_id, candidate.other_id

        def merge(_: WorkContext) -> None:
            store.merge_entities(keep, gone)
            store.set_duplicate_verdict(candidate.id, DuplicateVerdict.MERGED)

        def merged(_: object) -> None:
            self._wanted = keep
            Toast.show_in(
                self.window(),
                "Merged. Every mention is kept.",
                undo=lambda: self._unmerge(candidate),
            )
            QTimer.singleShot(0, self.load)  # after the run lands, or READY hides the reload

        self.run(merge, what="Merging the two records", on_result=merged)

    def _unmerge(self, candidate: DuplicateCandidate) -> None:
        store = self._services.entities

        def unmerge(_: WorkContext) -> None:
            store.unmerge_entities(candidate.other_id)
            store.set_duplicate_verdict(candidate.id, DuplicateVerdict.PENDING)

        self.run(
            unmerge,
            what="Separating the two records again",
            on_result=lambda _: QTimer.singleShot(0, self.load),
        )

    def keep_separate(self, candidate: DuplicateCandidate) -> None:
        """Two records it is, and the question is not asked again."""
        store = self._services.entities
        run_in_background(
            lambda: store.set_duplicate_verdict(candidate.id, DuplicateVerdict.SEPARATE),
            on_done=lambda _: self._selected(),
            context=self,
        )

    # --- Neo4j --------------------------------------------------------------

    def show_health(self, report: HealthReport) -> None:
        """With the graph switched on and not reachable, say what to do about it.
        Nothing here needs it, so the rest of the screen carries on."""
        check = next((c for c in report.checks if c.name == _GRAPH_CHECK), None)
        failed = check is not None and check.state is HealthState.FAILED
        if self.graph_banner is not None:
            self.graph_banner.deleteLater()
            self.graph_banner = None
        if not failed or check is None:
            return
        self.graph_banner = InlineBanner(
            BannerKind.WARNING,
            "Neo4j is not reachable",
            f"It is switched on in the settings but {check.detail}. {check.fix or ''} "
            "Everything on this screen is read from the library, so it keeps working.",
            fix=Action("Check again", self.health_check_requested.emit),
        )
        self._banner_slot.addWidget(self.graph_banner)

    def empty_spec(self) -> EmptySpec:
        return EmptySpec(
            Icon.ENTITIES,
            "No people or organizations yet",
            "They are found as documents are imported, with the date and page each fact came from.",
            primary=Action("Import documents", self.open_screen(ScreenId.IMPORT)),
        )

    def sample_error(self) -> BaseException:
        return GraphUnavailableError("Neo4j is not reachable at bolt://localhost:7687")


def _kind(entity_type: str) -> str:
    return _KIND.get(entity_type, entity_type.title())


def _source(title: str | None, page: int | None) -> str | None:
    if not title:
        return None
    return f"{isolate(title)}, page {page}" if page else title


def _describe(attributes: dict[str, object]) -> str:
    return ", ".join(f"{key}: {value}" for key, value in attributes.items())


class MergeIntoDialog(QDialog):
    """Which record to fold this one into.

    Searchable, because a library of four hundred names is not a list to scroll. The
    type is shown beside each name: two records can be worth merging across types --
    a person first read as an organisation -- and refusing that outright would leave
    no way to fix it.
    """

    def __init__(self, name: str, others: Sequence[EntityRow], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Merge entity")
        self.setModal(True)
        self.setMinimumWidth(METRIC.popover_width)
        self._name = name
        self._others = list(others)
        column = QVBoxLayout(self)
        pad = METRIC.screen_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(SPACE.sm)
        column.addWidget(Label("Merge entity", TYPE.title))
        column.addWidget(
            Label(
                f"{isolate(name)} is folded into the record you pick. Its mentions, "
                "history and connections move across, and whichever name you do not "
                "keep stays as another spelling. You can undo it.",
                TYPE.small,
                tone="muted",
                wrap=True,
            )
        )
        self.search = SearchField()
        self.search.setAccessibleName("Search the other entities")
        self.search.textChanged.connect(self._filter)
        column.addWidget(self.search)
        self.list = QListWidget()
        self.list.setAccessibleName("Entities to merge into")
        self.list.currentRowChanged.connect(lambda _: self._check())
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        column.addWidget(self.list, 1)

        # Which of the two names the one record is called afterwards. The merge keeps
        # whichever is not chosen as another spelling, so nothing is lost either way,
        # and the record the mentions move to is not always the one named best.
        column.addWidget(Label("Merged as", TYPE.strong))
        self.merged_as = QComboBox()
        set_text_style(self.merged_as, TYPE.body)
        self.merged_as.setAccessibleName("Merged as")
        self.merged_as.setToolTip("The name the one record keeps.")
        column.addWidget(self.merged_as)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.merge_button = Button("Merge", Variant.PRIMARY)
        self.merge_button.clicked.connect(self.accept)
        buttons.addWidget(self.merge_button)
        column.addSpacing(SPACE.xs)
        column.addLayout(buttons)
        self._filter("")

    def _filter(self, text: str) -> None:
        wanted = text.casefold().strip()
        self.list.clear()
        self._shown = [row for row in self._others if wanted in row.name.casefold()]
        for row in self._shown:
            item = QListWidgetItem(f"{row.name} — {row.kind}")
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{row.name}, {row.kind}")
            self.list.addItem(item)
        self._check()

    def _check(self) -> None:
        chosen = self.chosen()
        self.merge_button.setEnabled(chosen is not None)
        wanted = [chosen.name, self._name] if chosen is not None else []
        if [self.merged_as.itemText(i) for i in range(self.merged_as.count())] == wanted:
            return  # the same pair: leave the choice alone rather than resetting it
        kept = self.merged_as.currentText()
        self.merged_as.clear()
        self.merged_as.addItems(wanted)
        self.merged_as.setEnabled(bool(wanted))
        if kept in wanted:
            self.merged_as.setCurrentIndex(wanted.index(kept))

    def chosen(self) -> EntityRow | None:
        row = self.list.currentRow()
        return self._shown[row] if 0 <= row < len(self._shown) else None

    def merged_name(self) -> str:
        """The name the one record keeps: the one picked, unless the other was."""
        return self.merged_as.currentText()


class EditEntityDialog(QDialog):
    """Name and type of one entity. Save keeps the old name as another spelling.

    Merge sits here too, beside them, because "this is the same thing under another
    name" is the same thought as "this name is wrong" -- and until now it could only
    be answered when the app happened to propose the pair itself.
    """

    def __init__(
        self,
        name: str,
        entity_type: str,
        parent: QWidget | None = None,
        others: Sequence[EntityRow] = (),
    ) -> None:
        super().__init__(parent)
        #: The record this one is to be folded into, when Merge was used instead.
        self.merge_into: EntityRow | None = None
        #: Which of the two names the one record keeps afterwards.
        self.merged_name = ""
        self._name = name
        self._others = list(others)
        self.setWindowTitle("Edit entity")
        self.setModal(True)
        self.setMinimumWidth(METRIC.popover_width)
        column = QVBoxLayout(self)
        pad = METRIC.screen_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(SPACE.sm)
        column.addWidget(Label("Edit entity", TYPE.title))

        column.addWidget(Label("Name", TYPE.strong))
        self.name = QLineEdit(name)
        set_text_style(self.name, TYPE.body)
        self.name.setAccessibleName("Name")
        self.name.textChanged.connect(self._check)
        column.addWidget(self.name)

        column.addWidget(Label("Type", TYPE.strong))
        self.type = QComboBox()
        set_text_style(self.type, TYPE.body)
        self.type.setAccessibleName("Type")
        # The stored label is kept for the type it already has, so a rename alone
        # never turns an "ORG" into "ORGANIZATION".
        for option in TYPES:
            stored = entity_type if _kind(entity_type) == _kind(option) else option
            self.type.addItem(_kind(stored), stored)
        if self.type.findData(entity_type) < 0:
            self.type.addItem(_kind(entity_type), entity_type)
        self.type.setCurrentIndex(self.type.findData(entity_type))
        column.addWidget(self.type)
        column.addWidget(
            Label(
                "The old name is kept as another spelling, so documents that use it "
                "still lead here.",
                TYPE.small,
                tone="muted",
                wrap=True,
            )
        )

        buttons = QHBoxLayout()
        # On its own at the left: merging is not a kind of saving, and a button that
        # opens a second question does not belong beside the one that closes this.
        self.merge_button = Button("Merge into…")
        self.merge_button.setToolTip("Fold this record into another one.")
        self.merge_button.setEnabled(bool(self._others))
        self.merge_button.clicked.connect(self.choose_merge)
        buttons.addWidget(self.merge_button)
        buttons.addStretch(1)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.save_button = Button("Save", Variant.PRIMARY)
        self.save_button.clicked.connect(self.accept)
        buttons.addWidget(self.save_button)
        column.addSpacing(SPACE.xs)
        column.addLayout(buttons)

    def choose_merge(self) -> None:
        """Ask which record to fold this one into, and close with the answer.

        Any name or type typed above is left behind on purpose: the record is about to
        stop existing on its own, so editing it first would be work thrown away.
        """
        dialog = MergeIntoDialog(self._name, self._others, self)
        self.merge_dialog = dialog  # for tests, which answer it instead of a person
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.chosen()
        if chosen is None:
            return
        self.merge_into = chosen
        self.merged_name = dialog.merged_name()
        self.accept()

    def values(self) -> tuple[str, str]:
        return self.name.text().strip(), str(self.type.currentData())

    def _check(self) -> None:
        self.save_button.setEnabled(bool(self.name.text().strip()))
