"""Idempotent corpus ingestion.

Usage:
    python -m ingest.ingest [<corpus_dir>]

Reads every .docx in <corpus_dir>, parses metadata from filename, extracts
transcript via python-docx, computes BGE-M3 embedding, and upserts into the
SQLite database. Re-running on an unchanged file is a no-op (skipped via
file_hash check). Re-running on a changed file replaces the existing row
and its embedding.
"""
from __future__ import annotations

import hashlib
import logging
import sys
from pathlib import Path

import jieba.analyse

from app.config import settings
from app.db import bootstrap, get_conn
from app.embeddings import embed_one, to_blob
from ingest.parse_docx import extract_text
from ingest.parse_filename import parse


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_keywords(text: str, k: int = 10) -> list[str]:
    return [w for w in jieba.analyse.extract_tags(text, topK=k) if len(w) >= 2]


def _link_keywords(conn, debate_id: int, words: list[str]) -> None:
    for w in words:
        conn.execute("INSERT OR IGNORE INTO keywords (word) VALUES (?)", (w,))
        kw = conn.execute("SELECT id FROM keywords WHERE word = ?", (w,)).fetchone()
        if kw:
            conn.execute(
                "INSERT OR IGNORE INTO debate_keywords (debate_id, keyword_id) VALUES (?, ?)",
                (debate_id, kw["id"]),
            )


def ingest_file(conn, path: Path) -> str:
    """Ingest a single .docx. Returns 'inserted' | 'updated' | 'skipped' | 'failed'."""
    source = path.name
    digest = _file_hash(path)

    existing = conn.execute(
        "SELECT id, file_hash FROM debates WHERE source_file = ?", (source,)
    ).fetchone()
    if existing and existing["file_hash"] == digest:
        return "skipped"

    try:
        transcript = extract_text(path)
    except Exception as e:
        log.warning("docx parse failed for %s: %s", source, e)
        return "failed"

    if not transcript:
        log.warning("empty transcript for %s", source)
        return "failed"

    parsed = parse(source)
    topic = parsed.motion or source  # fallback so NOT NULL CHECK passes

    embed_text = (topic + "\n" + transcript)[:4000]
    try:
        emb = embed_one(embed_text)
    except Exception as e:
        log.error("embed failed for %s: %s", source, e)
        return "failed"

    if existing:
        conn.execute(
            """UPDATE debates SET topic=?, team_a=?, team_b=?, round=?, transcript=?,
               file_hash=? WHERE id=?""",
            (
                topic,
                parsed.team_a,
                parsed.team_b,
                parsed.round,
                transcript,
                digest,
                existing["id"],
            ),
        )
        debate_id = existing["id"]
        conn.execute("DELETE FROM debates_vec WHERE debate_id = ?", (debate_id,))
        conn.execute("DELETE FROM debate_keywords WHERE debate_id = ?", (debate_id,))
        result = "updated"
    else:
        cur = conn.execute(
            """INSERT INTO debates
               (topic, team_a, team_b, round, transcript, source_file, file_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                topic,
                parsed.team_a,
                parsed.team_b,
                parsed.round,
                transcript,
                source,
                digest,
            ),
        )
        debate_id = cur.lastrowid
        result = "inserted"

    conn.execute(
        "INSERT INTO debates_vec (debate_id, embedding) VALUES (?, ?)",
        (debate_id, to_blob(emb)),
    )
    _link_keywords(conn, debate_id, _extract_keywords(transcript))
    return result


def ingest_dir(corpus_dir: Path) -> dict[str, int]:
    bootstrap()
    counts = {"inserted": 0, "updated": 0, "skipped": 0, "failed": 0}
    files = sorted(corpus_dir.rglob("*.docx"))
    log.info("found %d .docx files under %s", len(files), corpus_dir)

    with get_conn() as conn:
        for i, p in enumerate(files, 1):
            try:
                result = ingest_file(conn, p)
            except Exception as e:
                log.exception("ingest failed for %s: %s", p.name, e)
                result = "failed"
            counts[result] += 1
            if i % 50 == 0:
                log.info("progress %d/%d  counts=%s", i, len(files), counts)
                conn.commit()  # checkpoint

    log.info("done counts=%s", counts)
    return counts


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else settings.corpus_dir
    if not target.exists():
        log.error("corpus dir does not exist: %s", target)
        sys.exit(1)
    ingest_dir(target)
