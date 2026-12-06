"""Timing one call to the model, without putting a stopwatch through ChatService.

`ChatService.ask` is already the longest method in the app and reads as a sequence of
decisions. Wrapping each model call in a `with` that records what it was and how long it
took keeps that readable, and keeps every caller that does not want a trace paying
nothing: `record(None, ...)` is an empty context manager.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from offline_analyzer.core.models import ChatTrace, LlmCall

#: The names a call can have, in the order they happen. Kept here beside the recorder
#: so the Literal on LlmCall and the strings passed in cannot drift apart.
CallName = str


@contextmanager
def record(
    trace: ChatTrace | None,
    name: str,
    *,
    model: str = "",
    prompt_chars: int = 0,
    max_tokens: int | None = None,
    temperature: float | None = None,
    think: bool | None = None,
) -> Iterator[None]:
    """Time the block and append it to `trace`, or do nothing when there is no trace.

    The call is recorded even when the block raises: a question that failed after six
    seconds in the answer call is exactly the one worth knowing about, and re-raising
    after appending loses nothing.
    """
    if trace is None:
        yield
        return
    started = time.perf_counter()
    call = LlmCall(
        name=name,  # type: ignore[arg-type]  # validated by the model
        model=model or trace.model,
        max_tokens=max_tokens,
        temperature=temperature,
        think=think,
        prompt_chars=prompt_chars,
    )
    try:
        yield
    finally:
        call.ms = round((time.perf_counter() - started) * 1000)
        trace.calls.append(call)


@contextmanager
def whole(trace: ChatTrace | None) -> Iterator[None]:
    """Time the whole answer, which is more than its calls: retrieval, the router's
    reads of the library's own rows, and resolving citations all happen between them."""
    if trace is None:
        yield
        return
    started = time.perf_counter()
    try:
        yield
    finally:
        trace.latency_ms = round((time.perf_counter() - started) * 1000)
