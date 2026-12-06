"""Is this machine set up correctly, and if not, what should someone do about it?

One set of checks behind the status bar, the Overview warnings and the Settings
screen, so those three never disagree about whether the app is healthy.

Every check answers in the same shape and carries its own fix instruction. That is
the whole point: an offline app has no support page and no one to ring, so a check
that reports "embedding model missing" without saying which file to put where has
moved the problem rather than solved it.

Checks are cheap and independently re-runnable. Anything touching a socket gets a
short timeout and fails fast, because these run behind a status bar and a health
check that hangs is worse than one that says "not reachable".
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import shutil
import socket
import sqlite3
from collections.abc import Callable
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from offline_analyzer.config.languages import SUPPORTED_LANGUAGES
from offline_analyzer.config.paths import resolve
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import HealthCheck, HealthReport, HealthState
from offline_analyzer.ingestion.ocr.languages import languages_read_by

logger = logging.getLogger(__name__)

#: Check names. Constants rather than literals because the UI keys rows off them and
#: the CLI prints them; a typo should break at import, not in front of a person.
SUMMARY_MODEL = "Summary model"
EMBEDDING_MODEL = "Meaning-search model"
OCR_MODEL = "OCR"
CHAT = "Chat"
GRAPH = "Neo4j graph"
DATA_FOLDER = "Data folder"
NETWORK = "Network"
TEMPLATE_EXPORT = "Template export"

#: Below this the data folder is a warning rather than a fact. Importing a folder of
#: PDFs writes page text, chunks and embeddings that dwarf the originals, so running
#: out mid-import is a real way to lose an afternoon.
MIN_FREE_GB = 2.0

#: How long any one socket check may take. The status bar polls this; a health check
#: that blocks the UI has failed at its job whatever it eventually reports.
DEFAULT_TIMEOUT = 1.0

#: `name-00001-of-00002.gguf`. A split model is only usable with every shard present,
#: and the half-downloaded case is common enough to name precisely.
_SHARD = re.compile(r"^(?P<prefix>.+)-(?P<index>\d{5})-of-(?P<total>\d{5})(?P<suffix>\.gguf)$")


class HealthService:
    def __init__(self, settings: Settings, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        self._settings = settings
        self._timeout = timeout

    @property
    def names(self) -> list[str]:
        return list(self._checks)

    @property
    def _checks(self) -> dict[str, Callable[[], HealthCheck]]:
        return {
            SUMMARY_MODEL: self._summary_model,
            EMBEDDING_MODEL: self._embedding_model,
            OCR_MODEL: self._ocr_model,
            CHAT: self._chat,
            GRAPH: self._graph,
            DATA_FOLDER: self._data_folder,
            NETWORK: self._network,
            TEMPLATE_EXPORT: self._template_export,
        }

    def check_all(self) -> HealthReport:
        """Every check, in the order the Settings screen lists them."""
        return HealthReport(checks=[run() for run in self._checks.values()])

    def check(self, name: str) -> HealthCheck:
        """Re-run one check on demand, for the screen's "Check again" button."""
        run = self._checks.get(name)
        if run is None:
            raise KeyError(f"No health check named {name!r}. Known: {', '.join(self.names)}")
        return run()

    # --- models -------------------------------------------------------------

    def _summary_model(self) -> HealthCheck:
        """The model that summarises and classifies, on whichever backend is set."""
        llm = self._settings.llm
        if llm.backend == "ollama":
            return self._ollama_model(SUMMARY_MODEL, llm.ollama_model)
        return self._weights(SUMMARY_MODEL, resolve(llm.model_path), "llm.model_path")

    def _embedding_model(self) -> HealthCheck:
        """Missing weights are not fatal: keyword search still works, meaning search
        does not, which is exactly a warning rather than a failure."""
        path = resolve(self._settings.embeddings.model_path)
        check = self._weights(EMBEDDING_MODEL, path, "embeddings.model_path")
        if check.state is HealthState.FAILED:
            return check.model_copy(
                update={
                    "state": HealthState.WARNING,
                    "fix": check.fix + " Until then, search falls back to keywords.",
                }
            )
        return check

    def _ocr_model(self) -> HealthCheck:
        """The vision model that reads scanned pages.

        Not a language pack. OCR here is `llm.ollama_vision_model`, which is
        multilingual, so `ocr.languages` is a prompt hint and there is no per-language
        file to install -- see the note on `OcrSection`.
        """
        llm = self._settings.llm
        if llm.backend != "ollama":
            return HealthCheck(
                name=OCR_MODEL,
                state=HealthState.WARNING,
                detail=f"needs llm.backend = 'ollama', which is set to {llm.backend!r}",
                fix=(
                    'Set llm.backend = "ollama" in config and start Ollama. '
                    "Without it, scanned pages import as empty text."
                ),
            )
        check = self._ollama_model(OCR_MODEL, llm.ollama_vision_model)
        if check.state is HealthState.FAILED:
            # Scanned pages come back empty; everything else still works.
            return check.model_copy(
                update={
                    "state": HealthState.WARNING,
                    "detail": check.detail + "; scanned pages will import as empty text",
                }
            )
        return self._ocr_languages(check, llm.ollama_vision_model)

    def _ocr_languages(self, check: HealthCheck, model: str) -> HealthCheck:
        """What OCR will read, said only as far as it is true.

        The app supports English, Arabic and French (config/languages.py), less any
        the model does not read. Nothing ticked means all of those; a ticked language
        outside them is a warning, because its scans would come back as a confident
        guess.
        """
        known = languages_read_by(model)
        readable = [
            lang
            for lang in SUPPORTED_LANGUAGES
            if known is None or lang.casefold() in {k.casefold() for k in known}
        ]
        chosen = list(self._settings.ocr.languages)
        unread = [
            lang for lang in chosen if lang.casefold() not in {r.casefold() for r in readable}
        ]
        if unread:
            listed = ", ".join(unread)
            return check.model_copy(
                update={
                    "state": HealthState.WARNING,
                    "detail": f"{check.detail}; {listed} is not supported",
                    "fix": (
                        f"Untick {listed} in Settings, OCR languages: this app reads "
                        f"{', '.join(readable)}."
                    ),
                }
            )
        reading = ", ".join(chosen or readable)
        return check.model_copy(update={"detail": f"{check.detail}, reading {reading}"})

    def _chat(self) -> HealthCheck:
        """Can Ask answer, and can it answer by meaning as well as by word?

        Two things have to hold and they fail differently. Without a model there is no
        chat at all, which is a failure and names the command that fixes it. Without a
        vector index there is still a chat, answering from keyword matches only, which
        is worse but usable -- a warning, said in those words, because "keyword-only"
        is the difference between asking for "rental contract" and having to know the
        document says "lease".
        """
        llm = self._settings.llm
        chosen = self._settings.chat.model
        if llm.backend == "ollama":
            check = self._ollama_model(CHAT, chosen or llm.ollama_model)
        else:
            setting = "chat.model" if chosen else "llm.model_path"
            weights = resolve(Path(chosen) if chosen else llm.model_path)
            check = self._weights(CHAT, weights, setting)
        if check.state is not HealthState.WORKING:
            return check

        window, window_fix = (
            self._context_note(chosen or llm.ollama_model) if llm.backend == "ollama" else ("", "")
        )
        reason, fix = self._vector_index()
        if reason is None:
            detail = f"{check.detail}, answering by meaning{window}"
            if window_fix:
                # Not a problem, but the one number a person cannot guess: how much
                # of the model's window this app is actually using.
                return check.model_copy(
                    update={"state": HealthState.WARNING, "detail": detail, "fix": window_fix}
                )
            return check.model_copy(update={"detail": detail})
        return check.model_copy(
            update={
                "state": HealthState.WARNING,
                "detail": f"{check.detail}{window}; keyword-only mode ({reason})",
                "fix": fix,
            }
        )

    def _vector_index(self) -> tuple[str | None, str]:
        """Why meaning search is unavailable, and what to do about it.

        Read-only, and opened from the configured path rather than from a connection
        handed in: a health check should not be able to create a database, lock one,
        or keep a handle open behind a status bar that polls it.
        """
        if find_spec("sqlite_vec") is None:
            return (
                "sqlite-vec is not installed",
                "Install it with: pip install 'offline-analyzer[search]', then import again.",
            )
        database = self._settings.paths.db_file
        if not database.exists():
            # Nothing imported yet. Not a chat problem: the index is created with the
            # database, so saying "keyword-only" here would put a warning on every
            # fresh install for something that is already fine.
            return None, ""
        try:
            with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
                found = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunk_vectors'"
                ).fetchone()
        except sqlite3.Error as exc:
            return (f"the database could not be read ({exc})", f"Check {database}.")
        if found is None:
            return (
                "no vector index in the database",
                "The index is created on the next run once sqlite-vec is installed.",
            )
        return None, ""

    def _weights(self, name: str, path: Path, setting: str) -> HealthCheck:
        """A local .gguf, including the every-shard-present case."""
        missing = _missing_shards(path)
        if missing:
            listed = ", ".join(Path(p).name for p in missing)
            return HealthCheck(
                name=name,
                state=HealthState.FAILED,
                detail=f"missing {listed}",
                fix=f"Copy the missing file(s) into {path.parent}, or point {setting} at them.",
            )
        return HealthCheck(name=name, state=HealthState.WORKING, detail=str(path))

    def _ollama_model(self, name: str, model: str) -> HealthCheck:
        """Whether Ollama is up and has this model pulled."""
        url = self._settings.llm.ollama_url
        try:
            installed = self._ollama_tags(url)
        except (OSError, ValueError) as exc:
            return HealthCheck(
                name=name,
                state=HealthState.FAILED,
                detail=f"Ollama not reachable at {url} ({exc})",
                fix=f"Start Ollama, then run `ollama pull {model}`.",
            )
        if not _has_model(installed, model):
            return HealthCheck(
                name=name,
                state=HealthState.FAILED,
                detail=f"{model} is not installed in Ollama at {url}",
                fix=f"Run `ollama pull {model}`.",
            )
        return HealthCheck(name=name, state=HealthState.WORKING, detail=f"{model} via {url}")

    def _ollama_context_length(self, model: str) -> int | None:
        """What the model itself says its window is, or None when it will not say.

        /api/show reports it as `<family>.context_length`. Read rather than assumed,
        because it is the number llm.n_ctx should be compared against and it differs
        per model: qwen3:8b offers 40960 where qwen2.5:7b-instruct offers 32768.
        """
        url = self._settings.llm.ollama_url.rstrip("/")
        try:
            request = Request(
                f"{url}/api/show",
                data=json.dumps({"model": model}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urlopen(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError):
            return None
        info = payload.get("model_info", {}) if isinstance(payload, dict) else {}
        for key, value in info.items():
            if key.endswith(".context_length") and isinstance(value, int):
                return value
        return None

    def _context_note(self, model: str) -> tuple[str, str]:
        """How the configured window compares with the model's, as (detail, fix).

        A `fix` only when something is actually wrong, which here means one thing:
        asking for more than the model holds. Ollama clamps that request quietly, so
        the passages that did not fit are gone without a word.

        Using less than the model offers is reported in the detail and nothing more.
        It is a tuning choice with a memory cost, not a fault, and every other warning
        in this app means something is degraded -- scans importing empty, meaning
        search off. A permanent badge for "you could allocate more RAM" would teach
        people to ignore the badge.
        """
        available = self._ollama_context_length(model)
        wanted = self._settings.llm.n_ctx
        if available is None:
            return "", ""
        if wanted > available:
            return (
                f"; llm.n_ctx is {wanted} but {model} holds {available}",
                f"Lower llm.n_ctx to {available} or less: above it, the oldest "
                "passages are dropped without a word.",
            )
        return f"; using {wanted} of the {available} tokens {model} offers", ""

    def _ollama_tags(self, url: str) -> list[str]:
        with urlopen(f"{url.rstrip('/')}/api/tags", timeout=self._timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        models = payload.get("models", []) if isinstance(payload, dict) else []
        return [str(m.get("name", "")) for m in models if isinstance(m, dict)]

    # --- the rest -----------------------------------------------------------

    def _graph(self) -> HealthCheck:
        """Neo4j is optional and derived (ADR-0002), so "off" is a healthy state.

        Only a graph that is switched on and unreachable is a failure -- which is
        what makes stopping Neo4j turn this check red and nothing else.
        """
        graph = self._settings.graph
        if not graph.enabled:
            return HealthCheck(
                name=GRAPH,
                state=HealthState.WORKING,
                detail="off; entities live in SQLite, so nothing needs it",
            )
        host, port = _host_port(graph.uri, default_port=7687)
        if _reachable(host, port, self._timeout):
            return HealthCheck(
                name=GRAPH, state=HealthState.WORKING, detail=f"reachable at {graph.uri}"
            )
        return HealthCheck(
            name=GRAPH,
            state=HealthState.FAILED,
            detail=f"not reachable at {graph.uri}",
            fix=(
                "Start Neo4j, or set graph.enabled = false. Entity features keep "
                "working either way; only graph traversal needs it."
            ),
        )

    def _template_export(self) -> HealthCheck:
        """Whether a filled template can be exported as PDF as well as DOCX (TF13)."""
        from offline_analyzer.templates import pdf_converter

        soffice = pdf_converter.find_soffice(self._settings.templates.soffice_path)
        if soffice is None:
            return HealthCheck(
                name=TEMPLATE_EXPORT,
                state=HealthState.WARNING,
                detail="DOCX only: LibreOffice was not found, so PDF export is off",
                fix=pdf_converter.HOW_TO_FIX,
            )
        return HealthCheck(
            name=TEMPLATE_EXPORT,
            state=HealthState.WORKING,
            detail=f"DOCX and PDF, through LibreOffice at {soffice}",
        )

    def _data_folder(self) -> HealthCheck:
        """Where everything is written, and whether there is room to write it."""
        data = self._settings.paths.data
        if not data.exists():
            return HealthCheck(
                name=DATA_FOLDER,
                state=HealthState.FAILED,
                detail=f"{data} does not exist",
                fix=f"Run `offline-analyzer system init`, or create {data} by hand.",
            )
        if not _writable(data):
            return HealthCheck(
                name=DATA_FOLDER,
                state=HealthState.FAILED,
                detail=f"{data} is not writable",
                fix=f"Grant write permission on {data}, or point app.data_dir somewhere else.",
            )
        free_gb = shutil.disk_usage(data).free / 1024**3
        if free_gb < MIN_FREE_GB:
            return HealthCheck(
                name=DATA_FOLDER,
                state=HealthState.WARNING,
                detail=f"{data} ({free_gb:.1f} GB free)",
                fix=(
                    f"Free up space on this drive: importing writes page text, chunks "
                    f"and embeddings that outgrow the documents. Under {MIN_FREE_GB:.0f} GB "
                    "an import can stop part-way."
                ),
            )
        return HealthCheck(
            name=DATA_FOLDER,
            state=HealthState.WORKING,
            detail=f"{data} ({free_gb:.1f} GB free)",
        )

    def _network(self) -> HealthCheck:
        """That nothing this app talks to is off this machine.

        Not a connectivity test -- the opposite. The product promise is that
        documents never leave the machine, and the one way to break it by accident is
        to point a configured endpoint at another host. This says so by name.
        """
        offsite = [f"{setting} = {url}" for setting, url in self._endpoints() if not _is_local(url)]
        if offsite:
            return HealthCheck(
                name=NETWORK,
                state=HealthState.WARNING,
                detail="configured to reach another machine: " + "; ".join(offsite),
                fix=(
                    "Point these back at 127.0.0.1 to keep documents on this machine. "
                    "As configured, their contents are sent off it."
                ),
            )
        return HealthCheck(
            name=NETWORK,
            state=HealthState.WORKING,
            detail="no network used; every endpoint is on this machine",
        )

    def _endpoints(self) -> list[tuple[str, str]]:
        """The URLs this build would actually talk to, with the setting that names
        each one, so a warning can point at what to change."""
        endpoints = []
        if self._settings.llm.backend == "ollama":
            endpoints.append(("llm.ollama_url", self._settings.llm.ollama_url))
        if self._settings.graph.enabled:
            endpoints.append(("graph.uri", self._settings.graph.uri))
        return endpoints


# --- helpers ---------------------------------------------------------------


def _missing_shards(path: Path) -> list[str]:
    """Every file this model needs that is not there.

    A split GGUF is unusable without all of its parts, and a half-finished download
    leaves the first shard in place -- so "the file exists" is the wrong question.
    """
    match = _SHARD.match(path.name)
    if match is None:
        return [] if path.exists() else [str(path)]
    total = int(match.group("total"))
    shards = [
        path.with_name(
            f"{match.group('prefix')}-{index:05d}-of-{match.group('total')}{match.group('suffix')}"
        )
        for index in range(1, total + 1)
    ]
    return [str(shard) for shard in shards if not shard.exists()]


def _has_model(installed: list[str], wanted: str) -> bool:
    """Ollama reports `qwen2.5:7b-instruct`; people configure it with or without the
    tag, so match either way rather than failing a machine that is set up correctly."""
    wanted_base = wanted.split(":")[0]
    return any(name == wanted or name.split(":")[0] == wanted_base for name in installed)


def _host_port(uri: str, *, default_port: int) -> tuple[str, int]:
    parsed = urlparse(uri if "//" in uri else f"//{uri}")
    return parsed.hostname or "localhost", parsed.port or default_port


def _reachable(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_local(url: str) -> bool:
    """Whether this endpoint stays on this machine.

    A name that is not an address is only trusted when it is literally localhost:
    resolving arbitrary hostnames here would be both slow and a DNS lookup, which is
    the very thing the check exists to rule out.
    """
    host, _ = _host_port(url, default_port=0)
    if host.lower() in {"localhost", "localhost.localdomain"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _writable(folder: Path) -> bool:
    probe = folder / ".oa-write-test"
    try:
        probe.touch()
        probe.unlink()
    except OSError:
        return False
    return True


__all__ = [
    "DATA_FOLDER",
    "EMBEDDING_MODEL",
    "GRAPH",
    "NETWORK",
    "OCR_MODEL",
    "SUMMARY_MODEL",
    "HealthService",
]
