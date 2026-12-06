import sqlite3

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.storage.sqlite.entity_repository import fold_name


def test_migrations_create_schema_and_fts_sync(settings: Settings) -> None:
    db = build_container(settings).db
    db.execute(
        "INSERT INTO documents (id, path, sha256, file_type, size_bytes, modified_at, "
        "title, language, category, status, error, created_at) VALUES "
        "('d1','/x.txt','h','text',1,'2026-01-01',NULL,NULL,NULL,"
        "'chunked',NULL,'2026-01-01')"
    )
    db.execute(
        "INSERT INTO chunks (id, document_id, idx, text, page_start, page_end, token_count) "
        "VALUES ('c1','d1',0,'Quarterly budget approved',1,1,3)"
    )
    rows = db.execute(
        "SELECT c.id FROM chunks_fts JOIN chunks c ON c.seq = chunks_fts.rowid "
        "WHERE chunks_fts MATCH 'budget'"
    ).fetchall()
    assert [r[0] for r in rows] == ["c1"]


def _seed_document_and_chunk(db) -> None:
    db.execute(
        "INSERT INTO documents (id, path, sha256, file_type, size_bytes, modified_at, "
        "title, language, category, status, error, created_at) VALUES "
        "('d1','/r.pdf','h1','pdf',9,'2026-01-01',NULL,NULL,NULL,"
        "'indexed',NULL,'2026-01-01')"
    )
    db.execute(
        "INSERT INTO chunks (id, document_id, idx, text, page_start, page_end, token_count) "
        "VALUES ('c1','d1',0,'Ahmad Al Mawla was appointed director in 2019.',1,2,9)"
    )


def test_entity_name_search_folds_diacritics_and_matches_aliases(settings: Settings) -> None:
    db = build_container(settings).db
    _seed_document_and_chunk(db)
    db.execute(
        "INSERT INTO entities (id, entity_type, canonical_name, created_at) "
        "VALUES ('e1','PERSON','Ahmad Al Mawla','2026-01-01')"
    )
    # alias_folded is the writer's job (0007): FTS5's remove_diacritics covers Latin,
    # Greek and Cyrillic only, so Arabic is folded in Python before it is indexed.
    db.executemany(
        "INSERT INTO entity_aliases (entity_id, alias, is_canonical, alias_folded) "
        "VALUES (?,?,?,?)",
        [
            ("e1", alias, canonical, fold_name(alias))
            for alias, canonical in [
                ("Ahmad Al Mawla", 1),
                ("Áhmad Al-Máwla", 0),
                ("أحمد المولى", 0),
            ]
        ],
    )
    search = (
        "SELECT DISTINCT a.entity_id FROM entity_names_fts f "
        "JOIN entity_aliases a ON a.seq = f.rowid WHERE entity_names_fts MATCH ?"
    )

    def found(query: str) -> list[str]:
        return [r[0] for r in db.execute(search, (fold_name(query),))]

    assert found("Ahmad") == ["e1"]
    assert found("المولى") == ["e1"]
    # What the test's name has always claimed, and what only works from 0007 on: a
    # hamza carrier typed as a plain alef, and the same name carrying harakat.
    assert found("احمد") == ["e1"]
    assert found("أَحْمَد") == ["e1"]


def test_entity_states_answer_both_timelines(settings: Settings) -> None:
    db = build_container(settings).db
    _seed_document_and_chunk(db)
    db.execute(
        "INSERT INTO entities (id, entity_type, canonical_name, created_at) "
        "VALUES ('e1','PERSON','Ahmad Al Mawla','2026-01-01')"
    )
    db.executemany(
        "INSERT INTO entity_states (id, entity_id, attributes, valid_from, valid_to, "
        "recorded_at, supersedes_id, source_document_id, source_chunk_id) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (
                "s1",
                "e1",
                '{"title":"Analyst"}',
                "2015-01-01",
                "2019-06-01",
                "2026-09-21",
                None,
                "d1",
                "c1",
            ),
            (
                "s2",
                "e1",
                '{"title":"Director"}',
                "2019-06-01",
                None,
                "2026-09-21",
                "s1",
                "d1",
                "c1",
            ),
        ],
    )
    as_of = db.execute(
        "SELECT json_extract(attributes,'$.title') FROM entity_states WHERE entity_id='e1' "
        "AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)",
        ("2017-01-01", "2017-01-01"),
    ).fetchone()
    assert as_of[0] == "Analyst"

    current = db.execute(
        "SELECT json_extract(attributes,'$.title') FROM entity_states "
        "WHERE entity_id='e1' AND valid_to IS NULL"
    ).fetchone()
    assert current[0] == "Director"


def test_deleting_a_document_keeps_the_entity_but_drops_its_evidence(settings: Settings) -> None:
    db = build_container(settings).db
    _seed_document_and_chunk(db)
    db.execute(
        "INSERT INTO entities (id, entity_type, canonical_name, created_at) "
        "VALUES ('e1','PERSON','Ahmad Al Mawla','2026-01-01')"
    )
    db.execute(
        "INSERT INTO mentions (id, entity_id, document_id, chunk_id, text, page, "
        "char_start, char_end, confidence) "
        "VALUES ('m1','e1','d1','c1','Ahmad Al Mawla',1,0,14,0.97)"
    )
    db.execute("DELETE FROM documents WHERE id = 'd1'")

    assert db.execute("SELECT COUNT(*) FROM entities").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM mentions").fetchone()[0] == 0
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_relations_cannot_point_an_entity_at_itself(settings: Settings) -> None:
    db = build_container(settings).db
    _seed_document_and_chunk(db)
    db.execute(
        "INSERT INTO entities (id, entity_type, canonical_name, created_at) "
        "VALUES ('e1','PERSON','Ahmad Al Mawla','2026-01-01')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO entity_relations (id, source_entity_id, target_entity_id, "
            "relation_type, source_document_id, recorded_at) "
            "VALUES ('r1','e1','e1','WORKS_AT','d1','2026-09-21')"
        )


def test_keyword_backfill_folds_case_and_whitespace(settings: Settings) -> None:
    db = build_container(settings).db
    _seed_document_and_chunk(db)
    db.execute(
        "INSERT INTO summaries (document_id, short, detailed, keywords, model, created_at) "
        """VALUES ('d1','s','d','["Budget"," budget ","تقرير",""]','qwen','2026-01-01')"""
    )
    # The backfill in 0002 ran before this row existed; re-run its logic to prove the
    # constraints, not the one-off migration statement.
    db.execute(
        "INSERT OR IGNORE INTO keywords (keyword) SELECT DISTINCT TRIM(je.value) "
        "FROM summaries, json_each(summaries.keywords) AS je WHERE TRIM(je.value) <> ''"
    )
    stored = sorted(r[0] for r in db.execute("SELECT keyword FROM keywords"))
    assert stored == ["Budget", "تقرير"]


def _seed_template_and_project(db) -> None:
    db.execute(
        "INSERT INTO templates (id, name, file_type, created_at, updated_at) "
        "VALUES ('t1','CV','docx','2026-10-26','2026-10-26')"
    )
    db.execute(
        "INSERT INTO template_versions (id, template_id, number, path, sha256, original_name, "
        "created_at) VALUES ('v1','t1',1,'templates/t1/v1.docx','h1','cv.docx','2026-10-26')"
    )
    db.execute(
        "INSERT INTO fill_projects (id, name, template_id, template_version, status, created_at, "
        "updated_at) VALUES ('p1','My CV','t1',1,'draft','2026-10-26','2026-10-26')"
    )
    db.execute(
        "INSERT INTO project_sources (id, project_id, kind, name, added_at) "
        "VALUES ('s1','p1','pasted','Notes','2026-10-26')"
    )
    db.execute(
        "INSERT INTO project_fields (project_id, key, status, source_id, updated_at) "
        "VALUES ('p1','city','user_entered','s1','2026-10-26')"
    )
    db.execute(
        "INSERT INTO project_messages (project_id, role, content, created_at) "
        "VALUES ('p1','user','Hello','2026-10-26')"
    )
    db.execute(
        "INSERT INTO project_versions (id, project_id, number, name, path, sha256, created_at) "
        "VALUES ('pv1','p1',1,'Draft 1','projects/p1/versions/v1.docx','h2','2026-10-26')"
    )


def test_deleting_a_project_takes_what_it_owns_and_leaves_its_template(
    settings: Settings,
) -> None:
    """0023: a project owns its sources, values, messages and versions; the template
    it was filled from is the library's, and has to survive it."""
    db = build_container(settings).db
    _seed_template_and_project(db)

    db.execute("DELETE FROM fill_projects WHERE id = 'p1'")

    for table in ("project_sources", "project_fields", "project_messages", "project_versions"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert db.execute("SELECT COUNT(*) FROM templates").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM template_versions").fetchone()[0] == 1


def test_a_template_in_use_cannot_be_deleted_and_a_project_must_pin_a_real_version(
    settings: Settings,
) -> None:
    """A template is archived, never deleted: the schema refuses to drop a version a
    project was filled from, or to pin a project to a version that does not exist."""
    db = build_container(settings).db
    _seed_template_and_project(db)

    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM template_versions WHERE id = 'v1'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO fill_projects (id, name, template_id, template_version, status, "
            "created_at, updated_at) VALUES ('p2','x','t1',7,'draft','2026-10-26','2026-10-26')"
        )


def test_removing_a_source_unlinks_the_values_that_cited_it(settings: Settings) -> None:
    db = build_container(settings).db
    _seed_template_and_project(db)

    db.execute("DELETE FROM project_sources WHERE id = 's1'")

    row = db.execute("SELECT status, source_id FROM project_fields WHERE key = 'city'").fetchone()
    assert (row["status"], row["source_id"]) == ("user_entered", None)
