from __future__ import annotations

import hashlib
from functools import cache
from string import Template

from offline_analyzer.config.paths import package_root

#: Enough of the hash to tell two versions of a prompt apart, short enough to sit in a
#: database row and be read at a glance.
_DIGEST_CHARS = 12


@cache
def _raw(name: str) -> str:
    return (package_root() / "llm" / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def render(name: str, **values: str) -> str:
    return Template(_raw(name)).safe_substitute(values)


@cache
def digest(name: str) -> str:
    """Which version of a prompt this is.

    Recorded beside anything collected from the model, because a prompt is an input: an
    edit to chat_route.md changes what the model was asked, and without this a dataset
    gathered under the old wording and one gathered under the new are indistinguishable.
    The text itself stays in git rather than being copied into every row.
    """
    return hashlib.sha1(_raw(name).encode("utf-8"), usedforsecurity=False).hexdigest()[
        :_DIGEST_CHARS
    ]
