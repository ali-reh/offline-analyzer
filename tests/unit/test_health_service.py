"""Health checks (OA-26).

The ticket's "Done when" is two behaviours, both here: a missing OCR model becomes a
warning that names what to run, and stopping Neo4j turns *only* its own check red.

Nothing here touches a real Ollama or Neo4j. Where a socket is needed the tests point
at a closed port, which is the same code path as a server that is down.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.config.languages import SUPPORTED_LANGUAGES
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import HealthCheck, HealthState
from offline_analyzer.services.health_service import (
    CHAT,
    DATA_FOLDER,
    EMBEDDING_MODEL,
    GRAPH,
    NETWORK,
    OCR_MODEL,
    SUMMARY_MODEL,
    TEMPLATE_EXPORT,
    HealthService,
)

#: Nothing listens here, so a connection fails immediately.
CLOSED = "http://127.0.0.1:1"


@pytest.fixture(autouse=True)
def _libreoffice_installed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """LibreOffice, as far as these tests know, is installed: whether the machine
    running them has it must not change what they see. A test that wants it gone
    says so."""
    soffice = tmp_path / "soffice.exe"
    soffice.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        "offline_analyzer.templates.pdf_converter.find_soffice",
        lambda configured=None: soffice,
    )
    return soffice


def build(tmp_path: Path, **overrides: Any) -> HealthService:
    """Settings pointed at a temp data dir, with models that exist unless a test
    says otherwise."""
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    (models / "llm.gguf").write_bytes(b"weights")
    (models / "embed.gguf").write_bytes(b"weights")
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)

    config: dict[str, Any] = {
        "app": {"data_dir": data},
        "llm": {"backend": "llama_cpp", "model_path": models / "llm.gguf"},
        "embeddings": {"model_path": models / "embed.gguf"},
        "graph": {"enabled": False},
    }
    for section, values in overrides.items():
        config.setdefault(section, {})
        config[section] = {**config[section], **values} if isinstance(values, dict) else values
    return HealthService(Settings(**config), timeout=0.2)


def healthy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> HealthService:
    """A machine with nothing wrong with it.

    That means the Ollama backend: on llama_cpp the OCR check warns, correctly, because
    scanned pages cannot be read without a vision model.
    """
    llm = {"backend": "ollama", "ollama_url": "http://127.0.0.1:11434", **overrides.pop("llm", {})}
    service = build(tmp_path, llm=llm, **overrides)
    monkeypatch.setattr(
        HealthService,
        "_ollama_tags",
        lambda self, url: ["qwen2.5:7b-instruct", "qwen2.5vl:7b"],
    )
    # No opinion on the window unless a test gives one. Left alone, this reaches the
    # real Ollama on the developer's machine and the result changes with their model.
    monkeypatch.setattr(HealthService, "_ollama_context_length", lambda self, model: None)
    return service


def state(service: HealthService, name: str) -> HealthState:
    return service.check(name).state


# --- shape ----------------------------------------------------------------------


def test_every_check_reports_a_name_a_state_and_a_detail(tmp_path: Path) -> None:
    report = build(tmp_path).check_all()

    assert len(report.checks) == 8
    assert {c.name for c in report.checks} == {
        SUMMARY_MODEL,
        EMBEDDING_MODEL,
        OCR_MODEL,
        CHAT,
        GRAPH,
        DATA_FOLDER,
        NETWORK,
        TEMPLATE_EXPORT,
    }
    assert all(c.detail for c in report.checks)


def test_anything_not_working_carries_a_fix_instruction(tmp_path: Path) -> None:
    """The reason the type has a `fix` field: an offline app has no support page."""
    service = build(
        tmp_path,
        embeddings={"model_path": tmp_path / "gone.gguf"},
        llm={"backend": "ollama", "ollama_url": CLOSED},
    )

    report = service.check_all()

    for check in report.warnings + report.failures:
        assert check.fix, f"{check.name} reports a problem with no way to fix it"


def test_a_healthy_machine_reports_no_badge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = healthy(tmp_path, monkeypatch).check_all()

    assert report.ok
    assert report.badge == 0


def test_a_llama_cpp_machine_warns_about_ocr_and_nothing_else(tmp_path: Path) -> None:
    """Not a broken machine: llama_cpp reads text documents fine and cannot read a
    scan, which is one warning and no failures."""
    report = build(tmp_path).check_all()

    assert [c.name for c in report.warnings] == [OCR_MODEL]
    assert report.failures == []


def test_one_check_can_be_re_run_on_demand(tmp_path: Path) -> None:
    """What the Settings screen's "Check again" button calls."""
    service = build(tmp_path)

    assert service.check(DATA_FOLDER).name == DATA_FOLDER
    assert set(service.names) == set(build(tmp_path).names)


def test_an_unknown_check_says_what_the_names_are(tmp_path: Path) -> None:
    with pytest.raises(KeyError, match="Summary model"):
        build(tmp_path).check("Nonsense")


# --- models ---------------------------------------------------------------------


def test_missing_weights_name_the_folder_to_copy_them_into(tmp_path: Path) -> None:
    service = build(tmp_path, llm={"model_path": tmp_path / "models" / "absent.gguf"})

    check = service.check(SUMMARY_MODEL)

    assert check.state is HealthState.FAILED
    assert "absent.gguf" in check.detail
    assert str(tmp_path / "models") in check.fix


def test_a_half_downloaded_split_model_is_a_failure(tmp_path: Path) -> None:
    """The common case: the first shard arrived and the second did not. "The file
    exists" is the wrong question for a split GGUF."""
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    first = models / "qwen-00001-of-00002.gguf"
    first.write_bytes(b"shard")
    service = build(tmp_path, llm={"model_path": first})

    check = service.check(SUMMARY_MODEL)

    assert check.state is HealthState.FAILED
    assert "qwen-00002-of-00002.gguf" in check.detail


def test_all_shards_present_is_working(tmp_path: Path) -> None:
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    for n in (1, 2):
        (models / f"qwen-{n:05d}-of-00002.gguf").write_bytes(b"shard")
    service = build(tmp_path, llm={"model_path": models / "qwen-00001-of-00002.gguf"})

    assert state(service, SUMMARY_MODEL) is HealthState.WORKING


def test_a_missing_embedding_model_is_a_warning_not_a_failure(tmp_path: Path) -> None:
    """Keyword search still works without it; meaning search does not. That is the
    middle state exactly."""
    service = build(tmp_path, embeddings={"model_path": tmp_path / "models" / "gone.gguf"})

    check = service.check(EMBEDDING_MODEL)

    assert check.state is HealthState.WARNING
    assert "keyword" in check.fix.lower()


# --- OCR ------------------------------------------------------------------------


def test_ocr_warns_when_the_backend_cannot_do_it(tmp_path: Path) -> None:
    """OCR runs through the Ollama vision model, so llama_cpp cannot read a scan."""
    check = build(tmp_path, llm={"backend": "llama_cpp"}).check(OCR_MODEL)

    assert check.state is HealthState.WARNING
    assert "ollama" in check.fix.lower()
    assert "empty" in check.fix.lower()  # says what goes wrong, not just what is off


def test_a_missing_vision_model_names_the_command_to_run(tmp_path: Path) -> None:
    """The ticket's "Done when", in this app's terms: there is no language pack to
    copy, there is a model to pull."""
    service = build(tmp_path, llm={"backend": "ollama", "ollama_url": CLOSED})

    check = service.check(OCR_MODEL)

    assert check.state is HealthState.WARNING
    assert "ollama pull" in check.fix
    assert "scanned pages" in check.detail


def test_a_vision_model_that_is_installed_is_working(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = build(tmp_path, llm={"backend": "ollama", "ollama_vision_model": "qwen2.5vl:7b"})
    monkeypatch.setattr(
        HealthService, "_ollama_tags", lambda self, url: ["qwen2.5vl:7b", "qwen2.5:7b-instruct"]
    )

    check = service.check(OCR_MODEL)

    assert check.state is HealthState.WORKING
    assert "Arabic" in check.detail  # the configured languages, for the Settings screen


def test_a_model_configured_without_its_tag_still_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ollama reports `qwen2.5vl:7b`; people write it both ways, and a machine that
    is set up correctly must not be reported as broken."""
    service = build(tmp_path, llm={"backend": "ollama", "ollama_vision_model": "qwen2.5vl"})
    monkeypatch.setattr(HealthService, "_ollama_tags", lambda self, url: ["qwen2.5vl:7b"])

    assert state(service, OCR_MODEL) is HealthState.WORKING


def test_a_server_that_answers_with_nonsense_is_treated_as_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(self: HealthService, url: str) -> list[str]:
        raise json.JSONDecodeError("not json", "", 0)

    service = build(tmp_path, llm={"backend": "ollama"})
    monkeypatch.setattr(HealthService, "_ollama_tags", explode)

    assert state(service, SUMMARY_MODEL) is HealthState.FAILED


# --- the graph ------------------------------------------------------------------


def test_a_graph_that_is_off_is_healthy(tmp_path: Path) -> None:
    """Neo4j is optional and derived (ADR-0002), so "off" is not a problem."""
    check = build(tmp_path, graph={"enabled": False}).check(GRAPH)

    assert check.state is HealthState.WORKING
    assert check.fix == ""


def test_stopping_neo4j_turns_only_its_check_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ticket's second "Done when", asserted as written: one check red, the rest
    untouched."""
    service = healthy(tmp_path, monkeypatch, graph={"enabled": True, "uri": "bolt://127.0.0.1:1"})

    report = service.check_all()

    assert [c.name for c in report.failures] == [GRAPH]
    assert report.warnings == []
    assert report.badge == 1
    assert "start neo4j" in service.check(GRAPH).fix.lower()


# --- storage --------------------------------------------------------------------


def test_a_missing_data_folder_says_how_to_make_one(tmp_path: Path) -> None:
    service = HealthService(Settings(app={"data_dir": tmp_path / "nowhere"}))

    check = service.check(DATA_FOLDER)

    assert check.state is HealthState.FAILED
    assert "system init" in check.fix


def test_a_nearly_full_disk_is_a_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    service = build(tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: type("U", (), {"free": 500 * 1024**2})())

    check = service.check(DATA_FOLDER)

    assert check.state is HealthState.WARNING
    assert "0.5 GB free" in check.detail


def test_a_roomy_disk_reports_the_space_it_has(tmp_path: Path) -> None:
    check = build(tmp_path).check(DATA_FOLDER)

    assert check.state is HealthState.WORKING
    assert "GB free" in check.detail


# --- network --------------------------------------------------------------------


def test_a_local_only_setup_reports_no_network_used(tmp_path: Path) -> None:
    check = build(
        tmp_path, llm={"backend": "ollama", "ollama_url": "http://127.0.0.1:11434"}
    ).check(NETWORK)

    assert check.state is HealthState.WORKING
    assert "no network used" in check.detail.lower()


@pytest.mark.parametrize(
    "url", ["http://192.168.1.50:11434", "http://ollama.example.com:11434", "http://10.0.0.5:11434"]
)
def test_an_endpoint_on_another_machine_is_a_warning(tmp_path: Path, url: str) -> None:
    """The one way to break the offline promise by accident. The check names the
    setting so it can be put back."""
    check = build(tmp_path, llm={"backend": "ollama", "ollama_url": url}).check(NETWORK)

    assert check.state is HealthState.WARNING
    assert "llm.ollama_url" in check.detail
    assert "127.0.0.1" in check.fix


def test_localhost_by_name_counts_as_local(tmp_path: Path) -> None:
    check = build(
        tmp_path, llm={"backend": "ollama", "ollama_url": "http://localhost:11434"}
    ).check(NETWORK)

    assert check.state is HealthState.WORKING


def test_a_backend_that_is_off_is_not_checked_for_network(tmp_path: Path) -> None:
    """llama_cpp talks to nothing, so a stale ollama_url is not a finding."""
    check = build(
        tmp_path, llm={"backend": "llama_cpp", "ollama_url": "http://ollama.example.com:11434"}
    ).check(NETWORK)

    assert check.state is HealthState.WORKING


# --- OCR languages: only what the model reads ----------------------------------------------------


def _ocr_with(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, languages: list[str]) -> HealthCheck:
    monkeypatch.setattr(
        HealthService, "_ollama_tags", lambda self, url: ["qwen2.5vl:7b", "qwen2.5:7b-instruct"]
    )
    settings = Settings(
        app={"data_dir": tmp_path / "data"},
        llm={"backend": "ollama"},
        ocr={"languages": languages},
    )
    return HealthService(settings).check(OCR_MODEL)


def test_nothing_ticked_lists_the_supported_languages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = _ocr_with(tmp_path, monkeypatch, [])
    assert check.state is HealthState.WORKING
    assert check.detail.endswith("reading English, Arabic, French")
    assert len(SUPPORTED_LANGUAGES) == 3


def test_a_language_the_app_does_not_support_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Qwen reads Spanish; this app supports English, Arabic and French.
    check = _ocr_with(tmp_path, monkeypatch, ["Arabic", "Spanish"])
    assert check.state is HealthState.WARNING
    assert "Spanish is not supported" in check.detail
    assert check.fix.startswith("Untick Spanish")


def test_languages_it_reads_are_reported_as_they_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = _ocr_with(tmp_path, monkeypatch, ["Arabic", "French"])
    assert check.state is HealthState.WORKING
    assert check.detail.endswith("reading Arabic, French")


# --- chat (Task 9) --------------------------------------------------------------


def _with_vector_index(tmp_path: Path) -> None:
    """A database that has been through migration 0004, so meaning search is on."""
    import sqlite3

    database = tmp_path / "data" / "db" / "analyzer.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS chunk_vectors (chunk_seq INTEGER)")


def test_a_chat_model_that_is_not_pulled_names_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ticket's own check: a failing model has to say `ollama pull ...`, because
    an offline app has nowhere else to send someone."""
    service = healthy(tmp_path, monkeypatch, chat={"model": "qwen3:8b"})

    check = service.check(CHAT)

    assert check.state is HealthState.FAILED
    assert "qwen3:8b" in check.detail
    assert "ollama pull qwen3:8b" in check.fix


def test_a_stopped_ollama_fails_chat_with_the_pull_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = healthy(tmp_path, monkeypatch)
    monkeypatch.setattr(
        HealthService, "_ollama_tags", lambda self, url: (_ for _ in ()).throw(OSError("refused"))
    )

    check = service.check(CHAT)

    assert check.state is HealthState.FAILED
    assert "not reachable" in check.detail
    assert "Start Ollama" in check.fix
    assert "ollama pull" in check.fix


def test_chat_falls_back_to_the_shared_model_when_none_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """chat.model unset means [llm]'s model, so the check must test that one."""
    service = healthy(tmp_path, monkeypatch)
    _with_vector_index(tmp_path)

    check = service.check(CHAT)

    assert check.state is HealthState.WORKING
    assert "qwen2.5:7b-instruct" in check.detail


def test_chat_without_a_vector_index_is_keyword_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A warning, not a failure: there is still a chat, it just cannot match by
    meaning. The screen has to say which of the two it is.

    A database that exists without the table is the real case -- one written before
    sqlite-vec was installed, so migration 0004 was skipped."""
    import sqlite3

    service = healthy(tmp_path, monkeypatch)
    database = tmp_path / "data" / "db" / "analyzer.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE documents (id TEXT)")

    check = service.check(CHAT)

    assert check.state is HealthState.WARNING
    assert "keyword-only mode" in check.detail
    assert check.fix


def test_chat_with_a_vector_index_answers_by_meaning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = healthy(tmp_path, monkeypatch)
    _with_vector_index(tmp_path)

    check = service.check(CHAT)

    assert check.state is HealthState.WORKING
    assert "meaning" in check.detail


def test_chat_without_sqlite_vec_says_to_install_the_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = healthy(tmp_path, monkeypatch)
    _with_vector_index(tmp_path)
    monkeypatch.setattr("offline_analyzer.services.health_service.find_spec", lambda name: None)

    check = service.check(CHAT)

    assert check.state is HealthState.WARNING
    assert "keyword-only mode" in check.detail
    assert "search" in check.fix


def test_a_llama_cpp_chat_checks_the_weights_on_disk(tmp_path: Path) -> None:
    """No Ollama to ask, so the question is whether the GGUF is there."""
    service = build(tmp_path, chat={"model": str(tmp_path / "models" / "absent.gguf")})

    check = service.check(CHAT)

    assert check.state is HealthState.FAILED
    assert "absent.gguf" in check.detail


def test_a_fresh_install_does_not_warn_about_the_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing imported yet is not a chat problem: the index is created with the
    database, so a warning here would be on every new install for nothing."""
    service = healthy(tmp_path, monkeypatch)

    assert service.check(CHAT).state is HealthState.WORKING


def test_chat_is_one_of_the_checks_the_screen_lists(tmp_path: Path) -> None:
    """The Settings screen builds a row per check, so appearing in this list is what
    puts chat on the screen."""
    service = build(tmp_path)

    assert CHAT in service.names
    assert CHAT in {check.name for check in service.check_all().checks}


# --- the context window (Task 11) -----------------------------------------------


def test_a_window_smaller_than_the_model_is_reported_not_warned_about(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Worth saying -- it is the one number a person cannot guess -- but not worth a
    badge. Every other warning here means something is degraded, so a permanent one
    for "you could allocate more RAM" would teach people to ignore the badge."""
    # The budget has to fit the smaller window too, or Settings refuses to load --
    # which is the other half of this task working.
    service = healthy(
        tmp_path,
        monkeypatch,
        llm={"n_ctx": 8192},
        chat={"context_tokens": 4000, "max_tokens": 2048, "overhead_tokens": 1500},
    )
    monkeypatch.setattr(HealthService, "_ollama_context_length", lambda self, model: 40960)

    _with_vector_index(tmp_path)

    check = service.check(CHAT)

    assert check.state is HealthState.WORKING
    assert "8192 of the 40960" in check.detail
    assert check.fix == ""


def test_asking_for_more_than_the_model_has_is_flagged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ollama clamps silently, so the passages that did not fit are gone without a
    word. Worth saying out loud."""
    service = healthy(tmp_path, monkeypatch, llm={"n_ctx": 60000}, chat={"context_tokens": 4000})
    monkeypatch.setattr(HealthService, "_ollama_context_length", lambda self, model: 40960)

    check = service.check(CHAT)

    assert check.state is HealthState.WARNING
    assert "holds 40960" in check.detail
    assert "Lower llm.n_ctx" in check.fix


def test_a_sensible_window_is_reported_without_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = healthy(tmp_path, monkeypatch, llm={"n_ctx": 32768})
    _with_vector_index(tmp_path)
    monkeypatch.setattr(HealthService, "_ollama_context_length", lambda self, model: 40960)

    check = service.check(CHAT)

    assert check.state is HealthState.WORKING
    assert "32768 of the 40960" in check.detail


def test_a_model_that_will_not_say_its_window_is_not_guessed_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older Ollama, or a model with no model_info: report nothing rather than
    inventing a ceiling."""
    service = healthy(tmp_path, monkeypatch)
    _with_vector_index(tmp_path)
    monkeypatch.setattr(HealthService, "_ollama_context_length", lambda self, model: None)

    check = service.check(CHAT)

    assert check.state is HealthState.WORKING
    assert "tokens" not in check.detail.rsplit(",", 1)[-1]


# --- template export (TF13) ----------------------------------------------------------


def test_template_export_says_pdf_works_and_through_what(
    tmp_path: Path, _libreoffice_installed: Path
) -> None:
    check = build(tmp_path).check(TEMPLATE_EXPORT)

    assert check.state is HealthState.WORKING
    assert str(_libreoffice_installed) in check.detail and "PDF" in check.detail


def test_without_libreoffice_template_export_warns_and_says_how_to_fix_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "offline_analyzer.templates.pdf_converter.find_soffice", lambda configured=None: None
    )

    check = build(tmp_path).check(TEMPLATE_EXPORT)

    assert check.state is HealthState.WARNING and "DOCX only" in check.detail
    assert "libreoffice.org" in check.fix and "soffice_path" in check.fix
