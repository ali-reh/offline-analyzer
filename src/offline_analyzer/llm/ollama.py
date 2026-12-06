"""Optional backend: a local Ollama server over HTTP (127.0.0.1 only)."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable, Iterable, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from offline_analyzer.config.settings import EmbeddingsSection, LlmSection
from offline_analyzer.core.errors import AnalyzerError, ModelNotAvailableError
from offline_analyzer.core.ports import ChatMessage
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.loops import Repeats, without_circle

logger = logging.getLogger(__name__)


#: How many times a streamed answer that hit its token cap is carried on.
CONTINUATIONS = 3


class _NoThinking(Exception):
    """The model turned down a request for reasoning: it has none."""


class OllamaModel:
    def __init__(self, cfg: LlmSection) -> None:
        self.name = cfg.ollama_model
        self._cfg = cfg
        #: False once the model has said it cannot reason, so it is not asked again.
        self._can_think = True

    def use_gpu_layers(self, layers: int) -> None:
        """GPU or CPU from the next request on: Ollama is told with each one."""
        self._cfg.n_gpu_layers = layers

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        return self.chat(
            single_turn(prompt, system),
            max_tokens=max_tokens,
            temperature=temperature,
            json_schema=json_schema,
        )

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
        on_token: Callable[[str], None] | None = None,
        think: bool | None = None,
    ) -> str:
        # Streamed only when someone is listening: a whole reply in one response is
        # what complete() has always sent, and it is one parse instead of hundreds.
        wanted = self._cfg.think if think is None else think
        payload: dict[str, object] = {
            "model": self.name,
            "messages": list(messages),
            "stream": on_token is not None,
            "think": bool(wanted) and self._can_think,
            "options": {
                "num_ctx": self._cfg.n_ctx,
                "num_predict": max_tokens or self._cfg.max_tokens,
                "temperature": temperature if temperature is not None else self._cfg.temperature,
                **self._gpu,
            },
        }
        if json_schema is not None:
            payload["format"] = json_schema
        try:
            reply = self._send(payload, on_token)
            if on_token is not None and json_schema is None:
                reply = self._carry_on(payload, reply, on_token)
            return reply
        except _NoThinking:
            # Reasoning is asked for where it helps (a count, a library listing), not
            # where the model can do it: qwen2.5 answers 400 "does not support
            # thinking" to it, which took every such question down on the default
            # model. Asked again without it, and not offered it again.
            logger.info("%s does not support thinking; answering without it", self.name)
            self._can_think = False
            payload["think"] = False
            return self._send(payload, on_token)

    def _carry_on(
        self, payload: dict[str, object], reply: str, on_token: Callable[[str], None]
    ) -> str:
        """A streamed answer that hit its token cap goes on where it stopped, instead
        of ending mid-sentence: the words so far are sent back as the start of the
        assistant's message, which Ollama continues. At most CONTINUATIONS times.

        Once the answer is really finished, qwen3 may write "</think>" and start it
        over instead of stopping: a continuation ends there, and what follows the
        marker is never shown."""
        for _round in range(CONTINUATIONS):
            if self._last_stop != "length":
                break
            messages = [*payload["messages"], {"role": "assistant", "content": reply}]  # type: ignore[misc]
            guard = _UntilThinkEnd(on_token)
            more = self._send(
                {**payload, "messages": messages, "think": False}, guard.feed, said=reply
            )
            guard.flush()
            reply += guard.kept if guard.tripped else more
            if guard.tripped:
                break
        return reply

    def _send(
        self,
        payload: dict[str, object],
        on_token: Callable[[str], None] | None,
        *,
        said: str = "",
    ) -> str:
        """`said` is what the answer has said in the rounds before this one: a circle
        is told from the whole of it (llm/loops.py)."""
        request = Request(
            f"{self._cfg.ollama_url.rstrip('/')}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=600) as response:
                if on_token is None:
                    whole = str(json.loads(response.read())["message"]["content"])
                    return whole if payload.get("format") else without_circle(whole)
                text, self._last_stop = _streamed(response, on_token, said)
                return text
        except HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace")
            if exc.code == 400 and payload.get("think") and "support thinking" in details:
                raise _NoThinking from exc
            message = f"Could not connect to Ollama at {self._cfg.ollama_url}: {exc}"
            raise RuntimeError(message) from exc
        except URLError as exc:
            message = f"Could not connect to Ollama at {self._cfg.ollama_url}: {exc}"
            raise RuntimeError(message) from exc

    def complete_image(self, image: bytes, prompt: str) -> str:
        text, _ = self.read_image(image, prompt)
        return text

    def read_image(
        self,
        image: bytes,
        prompt: str,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        n_ctx: int | None = None,
    ) -> tuple[str, list[tuple[bytes, float]]]:
        """Read an image and return the text with each token's log probability.

        The scores are what per-word OCR confidence is built from; a caller that
        only wants the text can use `complete_image`.

        `n_ctx` is the vision model's own window. Left unset it falls back to the text
        model's, which is how raising the chat context used to load the vision model
        with the same window and fill the card.
        """
        payload = {
            "model": self._cfg.ollama_vision_model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [base64.b64encode(image).decode("ascii")],
                }
            ],
            "stream": False,
            "logprobs": True,
            "options": {
                "num_ctx": n_ctx or self._cfg.n_ctx,
                "num_predict": max_tokens or self._cfg.max_tokens,
                "temperature": temperature if temperature is not None else self._cfg.temperature,
                **self._gpu,
            },
        }
        request = Request(
            f"{self._cfg.ollama_url.rstrip('/')}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=600) as response:
                result = json.loads(response.read())
        except HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace").strip()
            message = (
                f"Ollama could not use vision model '{self._cfg.ollama_vision_model}'. "
                f"Run 'ollama pull {self._cfg.ollama_vision_model}'."
            )
            if details:
                message += f" Details: {details}"
            raise RuntimeError(message) from exc
        except URLError as exc:
            message = f"Could not connect to Ollama at {self._cfg.ollama_url}: {exc}"
            raise RuntimeError(message) from exc

        scores = [
            (bytes(entry["bytes"]), float(entry["logprob"]))
            for entry in result.get("logprobs") or []
            if "bytes" in entry and "logprob" in entry
        ]
        return str(result["message"]["content"]), scores

    @property
    def _gpu(self) -> dict[str, int]:
        """CPU only when llm.n_gpu_layers is 0 (Settings' "Use the GPU" off); otherwise
        Ollama decides how much fits on the GPU, as it does by default."""
        return {"num_gpu": 0} if self._cfg.n_gpu_layers == 0 else {}

    def count_tokens(self, text: str) -> int:
        return len(text) // 2


class OllamaEmbedder:
    """Passages and questions turned into vectors by the Ollama server, on the GPU when
    there is one (EmbeddingsSection.backend says why)."""

    def __init__(self, cfg: EmbeddingsSection, url: str) -> None:
        self.dimensions = cfg.dimensions
        self._cfg = cfg
        self._url = url.rstrip("/")

    def use_gpu_layers(self, layers: int) -> None:
        """GPU or CPU from the next call on: Ollama is told with each one."""
        self._cfg.n_gpu_layers = layers

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        payload = {
            "model": self._cfg.ollama_model,
            "input": list(texts),
            # As llama.cpp is told (LlamaCppEmbedder): a passage cut short would leave
            # its end unfindable by meaning. Too long is an error, not a quiet cut.
            "truncate": False,
            "options": {
                "num_ctx": self._cfg.n_ctx,
                **({"num_gpu": 0} if self._cfg.n_gpu_layers == 0 else {}),
            },
        }
        request = Request(
            f"{self._url}/api/embed",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=600) as response:
                vectors = json.loads(response.read())["embeddings"]
        except HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace")
            if exc.code == 404 or "not found" in details:
                raise ModelNotAvailableError(
                    f"Ollama has no embedding model {self._cfg.ollama_model!r}: make it "
                    "from the app's file with `ollama create` (see "
                    "EmbeddingsSection.ollama_model) or `ollama pull qwen3-embedding:0.6b`"
                ) from exc
            raise AnalyzerError(
                f"Ollama could not embed {len(texts)} text(s) ({details.strip()}). A "
                "text longer than embeddings.n_ctx is refused rather than cut: lower "
                "processing.chunk_size_tokens or raise embeddings.n_ctx."
            ) from exc
        except URLError as exc:
            raise ModelNotAvailableError(
                f"Could not connect to Ollama at {self._url} to embed: {exc}"
            ) from exc
        if len(vectors) != len(texts) or any(len(v) != self.dimensions for v in vectors):
            raise AnalyzerError(
                f"Ollama's {self._cfg.ollama_model!r} gave {len(vectors)} vector(s) of "
                f"{len(vectors[0]) if vectors else 0} dimensions for {len(texts)} text(s); "
                f"the library's vectors have {self.dimensions} (embeddings.dimensions)"
            )
        return [list(map(float, v)) for v in vectors]


def _streamed(
    lines: Iterable[bytes], on_token: Callable[[str], None], said: str = ""
) -> tuple[str, str]:
    """Read a streamed /api/chat reply: one JSON object per line, each carrying the
    next piece of the message, the last one marked done. Returns the text and why it
    stopped ("stop", "length" when it hit the token cap, or "loop" when it began to say
    the same lines over again: read no further, and returned without the repeat)."""
    pieces: list[str] = []
    stopped = "stop"
    watch = Repeats(said)
    for line in lines:
        if not line.strip():
            continue
        event = json.loads(line)
        # A failure after the response has started arrives as a line, not a status.
        if "error" in event:
            raise RuntimeError(f"Ollama stopped mid-reply: {event['error']}")
        piece = event.get("message", {}).get("content", "")
        if piece:
            pieces.append(piece)
            on_token(piece)
            if watch.feed(piece):
                # Leaving the response closes it, and Ollama stops writing.
                logger.warning(
                    "The reply went round in a circle; stopped after %d characters",
                    len(watch.kept()),
                )
                return watch.kept()[len(said) :], "loop"
        if event.get("done"):
            stopped = str(event.get("done_reason") or "stop")
            break
    return "".join(pieces), stopped


class _UntilThinkEnd:
    """Passes streamed pieces on until "</think>" appears, holding back a few
    characters so a marker split over pieces is still caught."""

    MARK = "</think>"

    def __init__(self, on_token: Callable[[str], None]) -> None:
        self._on_token = on_token
        self._held = ""
        self.kept = ""
        self.tripped = False

    def feed(self, piece: str) -> None:
        if self.tripped:
            return
        self._held += piece
        at = self._held.find(self.MARK)
        if at >= 0:
            self._emit(self._held[:at].rstrip())
            self._held = ""
            self.tripped = True
            return
        safe = len(self._held) - len(self.MARK)
        if safe > 0:
            self._emit(self._held[:safe])
            self._held = self._held[safe:]

    def flush(self) -> None:
        if not self.tripped and self._held:
            self._emit(self._held)
        self._held = ""

    def _emit(self, text: str) -> None:
        if text:
            self.kept += text
            self._on_token(text)
