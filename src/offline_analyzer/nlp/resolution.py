"""Entity resolution: link a Mention to an existing Entity (exact alias, then fuzzy name,
then embedding similarity within the same type), or create a new one.

Embedding similarity is deliberately not here. Names are short strings where an
embedder's judgement is weak and its cost is per-mention; the normalisation pass plus
a string ratio settles almost everything, and what it cannot settle is a question for
a person, not for a third guess.

No SQL and no repository: this takes the entities it has been told about and returns
decisions. That keeps the matching rules testable with plain lists, and keeps the
service in charge of what is written.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from offline_analyzer.core.models import DuplicateCandidate, Entity, Mention
from offline_analyzer.nlp.normalization import canonical_form, match_key

logger = logging.getLogger(__name__)

#: At or above: the same entity, no question asked.
DEFAULT_MATCH_THRESHOLD = 0.87
#: Between this and the match threshold: plausibly the same, so a person is asked.
DEFAULT_CANDIDATE_THRESHOLD = 0.75


@dataclass(frozen=True, slots=True)
class Resolution:
    """What a mention resolved to, and what that cost."""

    entity: Entity
    mention: Mention
    created: bool
    #: A surface form this entity had not been seen under before.
    new_alias: str | None = None
    candidates: tuple[DuplicateCandidate, ...] = ()


@dataclass(slots=True)
class _Known:
    """One entity plus every key it answers to, so lookups stay a dict hit."""

    entity: Entity
    keys: set[str] = field(default_factory=set)


class EntityResolver:
    """Decides which entity a mention belongs to.

    Seeded with the entities already in the library and updated as it goes, so two
    mentions of one new name in the same run resolve to one entity rather than two.
    """

    def __init__(
        self,
        known: Iterable[Entity] = (),
        *,
        match_threshold: float = DEFAULT_MATCH_THRESHOLD,
        candidate_threshold: float = DEFAULT_CANDIDATE_THRESHOLD,
    ) -> None:
        self._match_threshold = match_threshold
        self._candidate_threshold = candidate_threshold
        #: entity_type -> match_key -> entity id
        self._by_key: dict[str, dict[str, str]] = {}
        self._known: dict[str, _Known] = {}
        for entity in known:
            self.remember(entity)

    @property
    def entities(self) -> list[Entity]:
        return [item.entity for item in self._known.values()]

    def remember(self, entity: Entity) -> None:
        """Index an entity under its canonical name and every alias."""
        item = self._known.setdefault(entity.id, _Known(entity=entity))
        item.entity = entity
        keys = self._by_key.setdefault(entity.entity_type, {})
        for name in (entity.canonical_name, *entity.aliases):
            key = match_key(name)
            if key:
                item.keys.add(key)
                keys.setdefault(key, entity.id)

    def resolve(self, mention: Mention) -> Resolution | None:
        """The entity for one mention, creating it if this name is new.

        None when the mention carries no usable name -- a surface form that
        normalises to nothing is punctuation the model mistook for a person.
        """
        surface = mention.text.strip()
        name = canonical_form(surface)
        key = match_key(name)
        if not key:
            logger.debug("Mention %r normalises to nothing; dropped", surface)
            return None

        existing_id = self._by_key.get(mention.entity_type, {}).get(key)
        if existing_id is not None:
            return self._matched(self._known[existing_id], mention, surface, key, ())

        best, runner_up = self._closest(mention.entity_type, key)
        if best is not None and best[1] >= self._match_threshold:
            item, score = best
            candidates = self._tie(item, runner_up, score)
            return self._matched(item, mention, surface, key, candidates)

        entity = Entity(
            entity_type=mention.entity_type,
            canonical_name=name,
            aliases=[surface] if surface != name else [],
        )
        self.remember(entity)
        return Resolution(
            entity=entity,
            mention=mention,
            created=True,
            candidates=self._near_miss(entity, best),
        )

    # --- internals ----------------------------------------------------------

    def _matched(
        self,
        item: _Known,
        mention: Mention,
        surface: str,
        key: str,
        candidates: tuple[DuplicateCandidate, ...],
    ) -> Resolution:
        """Attach a mention to an entity already known, learning the surface form."""
        new_alias: str | None = None
        known_forms = (item.entity.canonical_name, *item.entity.aliases)
        if key not in item.keys or surface not in known_forms:
            new_alias = surface
            item.entity = item.entity.model_copy(
                update={"aliases": [*item.entity.aliases, surface]}
            )
            item.keys.add(key)
            self._by_key.setdefault(mention.entity_type, {}).setdefault(key, item.entity.id)
        return Resolution(
            entity=item.entity,
            mention=mention,
            created=False,
            new_alias=new_alias,
            candidates=candidates,
        )

    def _closest(
        self, entity_type: str, key: str
    ) -> tuple[tuple[_Known, float] | None, tuple[_Known, float] | None]:
        """The two best-scoring entities of this type, best first."""
        scored: list[tuple[_Known, float]] = []
        for entity_id in set(self._by_key.get(entity_type, {}).values()):
            item = self._known[entity_id]
            score = max((_ratio(key, known_key) for known_key in item.keys), default=0.0)
            if score > 0.0:
                scored.append((item, score))
        # Ties broken by canonical name, so the same library always resolves the same
        # way regardless of the order rows came back in.
        scored.sort(key=lambda pair: (-pair[1], pair[0].entity.canonical_name))
        best = scored[0] if scored else None
        runner_up = scored[1] if len(scored) > 1 else None
        return best, runner_up

    def _tie(
        self, chosen: _Known, runner_up: tuple[_Known, float] | None, score: float
    ) -> tuple[DuplicateCandidate, ...]:
        """Flag a second entity that also cleared the bar for "this is the same one".

        Not a margin between the two scores, which would be an arbitrary number on
        top of an arbitrary number. If two entities both qualify as the same entity
        as this mention, then by the resolver's own rule they are each other's
        duplicate -- and picking the higher one silently is how one person stays two.
        """
        if runner_up is None or runner_up[1] < self._match_threshold:
            return ()
        other, other_score = runner_up
        return (
            DuplicateCandidate(
                entity_id=chosen.entity.id,
                other_id=other.entity.id,
                score=other_score,
                reason=(
                    f"both matched {chosen.entity.canonical_name!r} at {score:.2f} and "
                    f"{other.entity.canonical_name!r} at {other_score:.2f}"
                ),
            ),
        )

    def _near_miss(
        self, created: Entity, best: tuple[_Known, float] | None
    ) -> tuple[DuplicateCandidate, ...]:
        """A new entity that nearly matched an old one is worth a second opinion."""
        if best is None or best[1] < self._candidate_threshold:
            return ()
        item, score = best
        return (
            DuplicateCandidate(
                entity_id=created.id,
                other_id=item.entity.id,
                score=score,
                reason=f"{created.canonical_name!r} is close to {item.entity.canonical_name!r}",
            ),
        )


def resolve_all(resolver: EntityResolver, mentions: Sequence[Mention]) -> list[Resolution]:
    """Resolve a document's mentions in order, dropping the unusable ones."""
    return [
        resolution for mention in mentions if (resolution := resolver.resolve(mention)) is not None
    ]


def _ratio(left: str, right: str) -> float:
    """How alike two match keys are, 0..1.

    `SequenceMatcher` rather than a dependency: the keys reaching it have already had
    case, accents, harakat, hamza carriers and punctuation removed, so what is left to
    measure is typos and dropped words, which a ratio handles well enough to decide
    "same, different, or ask".
    """
    return SequenceMatcher(None, left, right).ratio()
