"""Cleaning, filtering, reading and end-to-end behaviour of offline_analyzer.dataset_pipeline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from offline_analyzer.dataset_pipeline.cleaning import (
    clean_text,
    count_words,
    dedup_key,
    invalid_char_count,
)
from offline_analyzer.dataset_pipeline.config import (
    CleaningConfig,
    FilterConfig,
    PipelineConfig,
    load_config,
)
from offline_analyzer.dataset_pipeline.discovery import discover, read_records
from offline_analyzer.dataset_pipeline.filtering import RecordFilter
from offline_analyzer.dataset_pipeline.pipeline import run
from offline_analyzer.dataset_pipeline.quality import (
    find_near_duplicates,
    looks_incomplete,
    ocr_artifact_score,
)
from offline_analyzer.dataset_pipeline.reporting import summary, write_reports

ARABIC = "صدر عن المديرية العامة لقوى الأمن الداخلي البيان التالي: أوقفت دورية شخصين في بيروت."


# ---------------- cleaning ----------------


def test_whitespace_is_normalised_but_lines_survive():
    out = clean_text("a  \t b\r\n\r\n\r\n\r\nc \u00a0 d", CleaningConfig())
    assert out.text == "a b\n\nc d"
    assert "normalize_whitespace" in out.operations


def test_arabic_letters_and_punctuation_are_preserved():
    text = "أإآ ة ى «قوى الأمن»: تحذير؛ هل؟ 2026."
    assert clean_text(text, CleaningConfig()).text == text


def test_invisible_and_control_characters_are_removed_but_zwnj_kept():
    text = "ab\u200bc\u200e d\x07e \u200c f"
    out = clean_text(text, CleaningConfig())
    assert out.text == "abc de \u200c f"
    assert {"remove_invisible", "remove_control_chars"} <= set(out.operations)


def test_nfc_composes_and_records_the_operation():
    out = clean_text("Cafe\u0301", CleaningConfig())
    assert out.text == "Café" and out.operations == ["unicode_nfc"]


def test_unicode_none_leaves_text_alone():
    cfg = CleaningConfig(
        unicode_form="none",
        normalize_whitespace=False,
        remove_invisible=False,
        remove_control_chars=False,
    )
    assert clean_text("x  \u200b y", cfg).operations == []


def test_tatweel_only_removed_when_asked():
    assert clean_text("الأمـــن", CleaningConfig()).text == "الأمـــن"
    assert clean_text("الأمـــن", CleaningConfig(remove_tatweel=True)).text == "الأمن"


def test_clean_text_reports_no_operation_for_clean_text():
    assert clean_text(ARABIC, CleaningConfig()).operations == []


def test_word_count_handles_arabic_and_english():
    assert count_words("قوى الأمن arrested 2 people") == 5


def test_invalid_characters_are_detected():
    assert invalid_char_count("ok text") == 0
    assert invalid_char_count("bad \ufffd text") == 1
    assert invalid_char_count("Ø§Ù„Ø£Ù…Ù†") >= 3  # UTF-8 Arabic read as Latin-1


def test_dedup_key_ignores_case_and_spacing_only():
    assert dedup_key("Hello   World\n") == dedup_key("hello world")
    assert dedup_key("قوى الأمن") != dedup_key(
        "قوى الامن"
    )  # a different letter is a different text


# ---------------- filtering ----------------


def test_empty_and_duplicate_records_are_rejected_with_reasons():
    f = RecordFilter(FilterConfig())
    assert f.check(ARABIC, location="a#0").keep
    dup = f.check(ARABIC + "  ", location="a#1")
    assert not dup.keep and dup.primary == "duplicate" and dup.details["duplicate_of"] == "a#0"
    empty = f.check("   ", location="a#2")
    assert not empty.keep and empty.primary == "empty"


def test_duplicates_kept_and_flagged_when_dropping_is_off():
    f = RecordFilter(FilterConfig(drop_duplicates=False))
    f.check("same", location="x#0")
    v = f.check("same", location="x#1")
    assert v.keep and v.reasons == ["duplicate"]


def test_length_thresholds_are_configurable_and_off_by_default():
    assert RecordFilter(FilterConfig()).check("one").keep
    f = RecordFilter(FilterConfig(min_words=3, max_chars=40))
    assert f.check("two words").reasons == ["too_few_words"]
    assert "too_long_chars" in f.check("word " * 20).reasons


def test_malformed_record_is_rejected_first():
    v = RecordFilter(FilterConfig()).check(None, malformed="invalid JSON")
    assert not v.keep and v.primary == "malformed" and v.details["malformed"] == "invalid JSON"


def test_corrupted_text_is_invalid():
    v = RecordFilter(FilterConfig()).check("abc \ufffd\ufffd\ufffd def")
    assert not v.keep and v.primary == "invalid_encoding"


def test_language_filter_keeps_listed_languages():
    f = RecordFilter(FilterConfig(languages=["ar"]))
    assert f.check(ARABIC).keep
    assert f.check("The security forces arrested two people in Beirut.").primary == "language"


def test_unknown_config_key_is_an_error(tmp_path: Path):
    p = tmp_path / "c.toml"
    p.write_text("[filtering]\nmin_word = 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"filtering\.min_word"):
        load_config(p)


def test_inconsistent_thresholds_are_refused():
    with pytest.raises(ValueError):
        load_config(None, {"filtering": {"min_words": 10, "max_words": 5}})


def test_config_digest_is_stable():
    assert PipelineConfig().digest() == PipelineConfig().digest()
    assert load_config(None, {"filtering": {"min_words": 3}}).digest() != PipelineConfig().digest()


# ---------------- quality ----------------


def test_near_duplicates_found_but_different_texts_are_not():
    base = " ".join(f"word{i}" for i in range(80))
    docs = [
        ("a", base),
        ("b", base.replace("word40", "changed")),
        ("c", " ".join(f"other{i}" for i in range(80))),
    ]
    nd = find_near_duplicates(docs, 0.8)
    assert nd.duplicate_of == {"b": "a"}


def test_incomplete_and_ocr_indicators():
    assert not looks_incomplete("A full sentence.")
    assert looks_incomplete("A sentence that stops in the")
    # a news item's trailing separator and editor initials are not its last sentence
    assert not looks_incomplete("أوقفت الدورية المشتبه به.\n\n=========== ل.خ")
    assert not looks_incomplete("أوقفت الدورية المشتبه به. ====== ج.س")
    assert ocr_artifact_score("clean readable text here") == 0
    assert ocr_artifact_score("t h i s i s b r o k e n") > 0.5


# ---------------- end to end ----------------


def _dataset(tmp_path: Path) -> Path:
    src = tmp_path / "downloads"
    src.mkdir()
    rows = [
        {"id": 1, "date": "2026-01-01", "title": "t1", "text": ARABIC},
        {"id": 2, "date": "2026-01-02", "title": "t2", "text": ARABIC},  # duplicate
        {"id": 3, "date": "2026-01-03", "title": "t3", "text": "  "},  # empty
        {
            "id": 4,
            "date": "",
            "title": "t4",
            "text": "نص  آخر\u200b مختلف تماما.",
        },  # cleaned, missing date
    ]
    (src / "a.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n{broken\n", encoding="utf-8"
    )
    (src / "b.csv").write_text('id,text\n1,hello world\n2,"multi, field"\n3\n', encoding="utf-8")
    (src / "c.txt").write_text("A plain document.\n", encoding="utf-8")
    (src / "d.bin").write_bytes(b"\x00\x01")
    return src


def test_end_to_end_counts_outputs_and_originals_untouched(tmp_path: Path):
    src = _dataset(tmp_path)
    before = {p.name: p.read_bytes() for p in src.iterdir()}
    out = tmp_path / "dataset_output"
    result = run(PipelineConfig(), src, out, progress=False)
    data = summary(result)
    write_reports(result, data)

    assert {p.name: p.read_bytes() for p in src.iterdir()} == before  # originals unchanged
    r = data["records"]
    assert r["original"] == 9  # 5 JSONL lines (4 + broken) + 3 CSV rows + 1 TXT
    assert (
        r["duplicate"] == 1 and r["empty"] == 1 and r["invalid"] == 2
    )  # broken JSON + short CSV row
    assert r["final"] == 5 and r["removed"] == 4
    assert r["final"] + r["removed"] == r["original"]
    assert data["files"]["unsupported"] == 1 and data["files"]["processed"] == 3

    cleaned = [
        json.loads(line)
        for line in (out / "cleaned" / "a.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [c["id"] for c in cleaned] == [1, 4]
    assert cleaned[1]["text"] == "نص آخر مختلف تماما."
    rejected = [
        json.loads(line)
        for line in (out / "rejected" / "a.jsonl.rejected.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert sorted(x["reason"] for x in rejected) == ["duplicate", "empty", "malformed"]
    assert all(x["original"] is not None for x in rejected)
    for name in (
        "dataset_summary.json",
        "dataset_summary.csv",
        "dataset_report.html",
        "cleaning_log.txt",
    ):
        assert (out / "reports" / name).is_file()
    log = (out / "reports" / "cleaning_log.txt").read_text(encoding="utf-8")
    assert "REJECT a.jsonl#1: duplicate" in log and "CLEAN a.jsonl#3" in log


def test_dry_run_writes_nothing_and_matches_real_counts(tmp_path: Path):
    src = _dataset(tmp_path)
    out = tmp_path / "dry"
    dry = summary(run(PipelineConfig(), src, out, dry_run=True, progress=False))
    assert not out.exists()
    real = summary(run(PipelineConfig(), src, tmp_path / "real", progress=False))
    assert dry["records"] == real["records"]
    assert dry["size"]["cleaned"]["bytes"] == real["size"]["cleaned"]["bytes"]


def test_existing_output_is_refused_and_output_inside_input_is_refused(tmp_path: Path):
    src = _dataset(tmp_path)
    out = tmp_path / "o"
    run(PipelineConfig(), src, out, progress=False)
    with pytest.raises(FileExistsError):
        run(PipelineConfig(), src, out, progress=False)
    with pytest.raises(ValueError):
        run(PipelineConfig(), src, src, progress=False)


def test_non_utf8_file_is_read_with_fallback(tmp_path: Path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "old.txt").write_bytes("نص عربي قديم".encode("cp1256"))
    files = discover(PipelineConfig(), src)
    assert files[0].encoding == "cp1256"
    rec = next(read_records(files[0], PipelineConfig()))
    assert rec.text == "نص عربي قديم"


def test_minhash_estimates_track_true_jaccard():
    """Regression: a hash family that never wraps made unrelated documents look alike."""
    import random

    from offline_analyzer.dataset_pipeline.quality import _shingles, minhash, similarity

    rng = random.Random(7)
    vocab = [f"w{i}" for i in range(400)]
    for _ in range(40):
        a = " ".join(rng.choice(vocab) for _ in range(120))
        b = " ".join(rng.choice(vocab) for _ in range(120))
        sa, sb = _shingles(a), _shingles(b)
        true = len(sa & sb) / len(sa | sb)
        assert abs(similarity(minhash(sa), minhash(sb)) - true) < 0.2


def test_shared_boilerplate_alone_is_not_a_near_duplicate():
    head = "صدر عن قيادة الجيش مديرية التوجيه البيان الآتي "
    docs = [(str(i), head + " ".join(f"حدث{i}_{k}" for k in range(60))) for i in range(30)]
    assert find_near_duplicates(docs, 0.85).duplicate_of == {}
