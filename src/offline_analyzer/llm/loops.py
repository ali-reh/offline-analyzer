"""A reply that has started saying the same thing over again is stopped there.

Asked for every sit-in with its number of participants, the chat model wrote nine
paragraphs and then the same nine again, ten times over: four rounds of 4096 tokens,
thirty-nine minutes, and an answer of 98 paragraphs of which 21 were different (Ali's
test of the archive, 2026-11-11). Nothing in a token cap tells a long answer from one
that goes round in a circle; the words do.
"""

from __future__ import annotations

import re

#: A line shorter than this may well come three times in an honest answer ("- yes",
#: the rule under a table's header).
_LONG = 40
#: The third time a line comes, the reply is going round.
_TIMES = 3
#: A reply written as one line with no end: looked at once it is this long, by whether
#: its last words have come before.
_ONE_LINE = 1500
_TAIL = 120
#: The number a list puts before each line: «12. » -- a circle counts on.
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+")


class Repeats:
    """Fed a reply piece by piece as it streams. `feed` returns True once the reply is
    going round in a circle; `kept` is then the reply up to where it began to."""

    def __init__(self, said: str = "") -> None:
        self._text = ""
        self._done = 0  # up to where whole lines have been read
        self._starts: dict[str, list[int]] = {}
        self._cut: int | None = None
        if said:
            self.feed(said)

    @property
    def looping(self) -> bool:
        return self._cut is not None

    def feed(self, piece: str) -> bool:
        if self._cut is not None:
            return True
        self._text += piece
        while True:
            end = self._text.find("\n", self._done)
            if end < 0:
                break
            self._line(self._done, end)
            self._done = end + 1
            if self._cut is not None:
                return True
        if len(self._text) - self._done >= _ONE_LINE:
            self._one_line()
        return self._cut is not None

    def kept(self) -> str:
        """The reply without its circle: everything before it came round again."""
        return self._text if self._cut is None else self._text[: self._cut].rstrip()

    @property
    def cut(self) -> int | None:
        """Where the circle begins, counted from the start of everything fed."""
        return self._cut

    def _line(self, start: int, end: int) -> None:
        line = _NUMBERED.sub("", " ".join(self._text[start:end].split()))
        if len(line) < _LONG or not any(c.isalpha() for c in line):
            return
        starts = self._starts.setdefault(line, [])
        starts.append(start)
        if len(starts) >= _TIMES:
            # From its second coming on, it is the circle: the first is the answer.
            self._cut = starts[1]

    def _one_line(self) -> None:
        line = self._text[self._done :]
        tail = line[-_TAIL:]
        first = line.find(tail)
        second = line.find(tail, first + 1) if first >= 0 else -1
        third = line.find(tail, second + 1) if second >= 0 else -1
        if third < 0 or not any(c.isalpha() for c in tail):
            return
        # The circle is as long as from one coming of these words to the next; it began
        # where the text first matches itself that far on. One round of it is kept.
        circle = second - first
        start = first
        while start > 0 and line[start - 1] == line[start - 1 + circle]:
            start -= 1
        end = start + circle
        # Where a round ends is where a sentence does: the stop that closes it is kept.
        while end < len(line) and line[end] in ".!?؟،…":
            end += 1
        self._cut = self._done + end


def without_circle(reply: str) -> str:
    """A whole reply, cut where it began to go round (one read in one piece, not
    streamed: it cannot be stopped, but need not be shown)."""
    watch = Repeats()
    watch.feed(reply if reply.endswith("\n") else reply + "\n")
    return watch.kept() if watch.looping else reply
