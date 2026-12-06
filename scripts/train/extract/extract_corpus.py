"""Run the extraction model over a whole corpus into SQLite, so questions across all
documents ("how many drug arrests did ISF announce in 2025?") become queries.

    python scripts/train/extract/extract_corpus.py <corpus.jsonl> <out.sqlite> --model qwen3-extract:ft1 [--only statements|all] [--limit N]

A reading model only ever sees a few passages; counting and comparing across 8,000
statements needs every one read once and the facts stored. Each document gets the
"full" request; the reply is checked like a training label, and kept either way with
its problems recorded (column `problems`), so nothing is silently dropped.

Tables: documents, people, places, organizations, events, seized_items (doc_id links
them). Resumable: documents already in the database are skipped.

Example queries (sqlite3 out.sqlite):
  -- ISF statements per year that mention drugs
  SELECT substr(date,1,4) y, count(*) FROM documents WHERE agency='isf'
    AND id IN (SELECT doc_id FROM seized_items WHERE item LIKE '%مخدر%' OR item LIKE '%حشيش%' OR item LIKE '%كبتاغون%') GROUP BY y;
  -- people arrested by nationality
  SELECT nationality, count(*) FROM people WHERE role LIKE '%موقوف%' GROUP BY nationality ORDER BY 2 DESC;
  -- total arrests announced by each agency
  SELECT agency, sum(arrested) FROM documents GROUP BY agency;
"""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FULL_SCHEMA, build_prompt, check_reply, schema_problems
from eval_extract import parse

DDL = """
CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY, date TEXT, section TEXT, agency TEXT, title TEXT, url TEXT,
  document_type TEXT, issuer TEXT, event_date TEXT, summary TEXT, arrested INTEGER, killed INTEGER, injured INTEGER,
  valid INTEGER, problems TEXT, raw TEXT, model TEXT, seconds REAL);
CREATE TABLE IF NOT EXISTS people (doc_id INTEGER, name TEXT, birth_year INTEGER, nationality TEXT, role TEXT);
CREATE TABLE IF NOT EXISTS places (doc_id INTEGER, place TEXT);
CREATE TABLE IF NOT EXISTS organizations (doc_id INTEGER, organization TEXT);
CREATE TABLE IF NOT EXISTS events (doc_id INTEGER, event TEXT);
CREATE TABLE IF NOT EXISTS seized_items (doc_id INTEGER, item TEXT, quantity TEXT);
CREATE INDEX IF NOT EXISTS people_doc ON people(doc_id);
CREATE INDEX IF NOT EXISTS items_doc ON seized_items(doc_id);
"""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus", type=Path)
    ap.add_argument("db", type=Path)
    ap.add_argument("--model", required=True)
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--only", choices=["statements", "all"], default="statements")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument(
        "--force-schema",
        action="store_true",
        help="hold the reply to the schema (use with a model that was not fine-tuned)",
    )
    args = ap.parse_args()
    con = sqlite3.connect(args.db)
    con.executescript(DDL)
    done = {r[0] for r in con.execute("SELECT id FROM documents")}
    docs = [
        d
        for d in map(json.loads, args.corpus.open(encoding="utf-8"))
        if (args.only == "all" or d.get("agency_statement")) and d["id"] not in done
    ]
    if args.limit:
        docs = docs[: args.limit]
    print(f"{len(docs)} documents to extract with {args.model} ({len(done)} already in {args.db})")
    t0 = time.time()
    for i, d in enumerate(docs, 1):
        payload = {
            "model": args.model,
            "stream": False,
            "think": False,
            "messages": [{"role": "user", "content": build_prompt(d, "full")}],
            "options": {"temperature": 0, "num_ctx": 6144, "num_predict": 1500},
        }
        if args.force_schema:
            payload["format"] = FULL_SCHEMA
        req = urllib.request.Request(
            f"{args.url}/api/chat",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        t = time.time()
        with urllib.request.urlopen(req, timeout=900) as r:
            raw = json.loads(r.read().decode())["message"]["content"]
        secs = time.time() - t
        reply = parse(raw)
        ok = isinstance(reply, dict) and not schema_problems(reply, FULL_SCHEMA)  # usable shape
        problems = (
            check_reply("full", reply, d) if ok else ["not JSON in the expected shape"]
        )  # grounding
        rep = reply if ok else {}
        counts = rep.get("counts") or {}
        con.execute(
            "INSERT OR REPLACE INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                d["id"],
                d.get("date"),
                d.get("section"),
                d.get("agency_statement"),
                d.get("title"),
                d.get("source_url"),
                rep.get("document_type"),
                rep.get("issuer"),
                rep.get("event_date"),
                rep.get("summary"),
                counts.get("arrested"),
                counts.get("killed"),
                counts.get("injured"),
                int(ok and not problems),
                json.dumps(problems, ensure_ascii=False),
                raw,
                args.model,
                secs,
            ),
        )
        if ok:
            con.executemany(
                "INSERT INTO people VALUES (?,?,?,?,?)",
                [
                    (
                        d["id"],
                        p.get("name"),
                        p.get("birth_year"),
                        p.get("nationality"),
                        p.get("role"),
                    )
                    for p in rep.get("people", [])
                ],
            )
            con.executemany(
                "INSERT INTO places VALUES (?,?)", [(d["id"], x) for x in rep.get("places", [])]
            )
            con.executemany(
                "INSERT INTO organizations VALUES (?,?)",
                [(d["id"], x) for x in rep.get("organizations", [])],
            )
            con.executemany(
                "INSERT INTO events VALUES (?,?)", [(d["id"], x) for x in rep.get("events", [])]
            )
            con.executemany(
                "INSERT INTO seized_items VALUES (?,?,?)",
                [(d["id"], s.get("item"), s.get("quantity")) for s in rep.get("seized_items", [])],
            )
        con.commit()
        if i % 25 == 0:
            rate = i / (time.time() - t0)
            print(
                f"{i}/{len(docs)} · {rate * 60:.1f}/min · ~{(len(docs) - i) / rate / 60:.0f} min left",
                flush=True,
            )
    bad = con.execute("SELECT count(*) FROM documents WHERE valid = 0").fetchone()[0]
    total = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    print(
        f"done: {total} documents in {args.db}; {bad} with problems recorded (see documents.problems)"
    )


if __name__ == "__main__":
    main()
