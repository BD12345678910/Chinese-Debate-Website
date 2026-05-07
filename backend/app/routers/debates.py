"""Debate corpus search + CRUD (A1, A2, A8)."""
from __future__ import annotations

import re
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.auth import current_user
from app.db import get_conn
from app.embeddings import embed_one, to_blob
from app.models import (
    DebateCreate,
    DebateListItem,
    DebateOut,
    DebateSection,
    DebateSpeaker,
    DebateUpdate,
    Definition,
)


router = APIRouter(prefix="/debates", tags=["debates"])


def _row_to_out(
    row,
    keywords: list[str] | None = None,
    sections: list[DebateSection] | None = None,
    definitions: list[Definition] | None = None,
    speakers: list[DebateSpeaker] | None = None,
) -> DebateOut:
    return DebateOut(
        id=row["id"],
        topic=row["topic"],
        side=row["side"],
        team_a=row["team_a"],
        team_b=row["team_b"],
        competition=row["competition"],
        round=row["round"],
        date=row["date"],
        transcript=row["transcript"],
        keywords=keywords or [],
        sections=sections or [],
        definitions=definitions or [],
        speakers=speakers or [],
        created_at=row["created_at"],
    )


# Strip FTS5 punctuation that confuses the query parser; quote each token.
_FTS_TOKEN_RE = re.compile(r"[^\w一-鿿]+")


def _fts_query(q: str) -> str:
    tokens = [t for t in _FTS_TOKEN_RE.split(q) if t]
    return " OR ".join(f'"{t}"' for t in tokens) if tokens else ""


@router.get("", response_model=list[DebateListItem])
def list_debates(
    q: Optional[str] = Query(default=None, description="Keyword query"),
    competition: Optional[str] = None,
    side: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    semantic: bool = Query(default=False, description="Re-rank by vector similarity"),
    extracted: bool = Query(default=False, description="Only debates with structured sections"),
):
    with get_conn() as conn:
        if q:
            fts_q = _fts_query(q)
            if not fts_q:
                return []
            base_sql = """
              SELECT d.id, d.topic, d.side, d.team_a, d.team_b, d.competition,
                     d.round, d.date, bm25(debates_fts) AS score
              FROM debates_fts
              JOIN debates d ON d.id = debates_fts.rowid
              WHERE debates_fts MATCH ?
            """
            params: list = [fts_q]
            if competition:
                base_sql += " AND d.competition = ?"
                params.append(competition)
            if side:
                base_sql += " AND d.side = ?"
                params.append(side)
            if extracted:
                base_sql += " AND EXISTS (SELECT 1 FROM debate_sections WHERE debate_id = d.id)"
            base_sql += " ORDER BY score LIMIT ? OFFSET ?"
            params += [limit, offset]
            rows = conn.execute(base_sql, params).fetchall()

            if semantic and rows:
                emb = embed_one(q)
                ids = tuple(r["id"] for r in rows)
                placeholders = ",".join("?" * len(ids))
                # Direct cosine over the FTS5 hit set — no KNN, so no `k = ?` constraint.
                vec_rows = conn.execute(
                    f"""SELECT debate_id, vec_distance_cosine(embedding, ?) AS distance
                        FROM debates_vec
                        WHERE debate_id IN ({placeholders})
                        ORDER BY distance""",
                    (to_blob(emb), *ids),
                ).fetchall()
                vec_score = {v["debate_id"]: v["distance"] for v in vec_rows}
                rows = sorted(rows, key=lambda r: vec_score.get(r["id"], 1e9))
            return [
                DebateListItem(
                    id=r["id"], topic=r["topic"], side=r["side"], team_a=r["team_a"],
                    team_b=r["team_b"], competition=r["competition"], round=r["round"],
                    date=r["date"], score=r["score"],
                )
                for r in rows
            ]
        else:
            sql = "SELECT id, topic, side, team_a, team_b, competition, round, date FROM debates"
            conds, params = [], []
            if competition:
                conds.append("competition = ?")
                params.append(competition)
            if side:
                conds.append("side = ?")
                params.append(side)
            if extracted:
                conds.append("EXISTS (SELECT 1 FROM debate_sections WHERE debate_id = debates.id)")
            if conds:
                sql += " WHERE " + " AND ".join(conds)
            sql += " ORDER BY date DESC, id DESC LIMIT ? OFFSET ?"
            params += [limit, offset]
            rows = conn.execute(sql, params).fetchall()
            return [
                DebateListItem(
                    id=r["id"], topic=r["topic"], side=r["side"], team_a=r["team_a"],
                    team_b=r["team_b"], competition=r["competition"], round=r["round"],
                    date=r["date"],
                )
                for r in rows
            ]


@router.get("/competitions", response_model=list[str])
def list_competitions():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT competition FROM debates WHERE competition IS NOT NULL ORDER BY 1"
        ).fetchall()
    return [r["competition"] for r in rows]


@router.get("/{debate_id}", response_model=DebateOut)
def get_debate(debate_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM debates WHERE id = ?", (debate_id,)).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        kws = conn.execute(
            """SELECT k.word FROM keywords k
               JOIN debate_keywords dk ON dk.keyword_id = k.id
               WHERE dk.debate_id = ?""",
            (debate_id,),
        ).fetchall()
        sec_rows = conn.execute(
            """SELECT id, side, section, speaker, text, position
               FROM debate_sections WHERE debate_id = ? ORDER BY position""",
            (debate_id,),
        ).fetchall()
        def_rows = conn.execute(
            """SELECT id, side, term, definition FROM debate_definitions
               WHERE debate_id = ? ORDER BY id""",
            (debate_id,),
        ).fetchall()
        spk_rows = conn.execute(
            """SELECT raw_label, role, side, speaker_name FROM debate_speakers
               WHERE debate_id = ?""",
            (debate_id,),
        ).fetchall()
    sections = [
        DebateSection(
            id=s["id"], side=s["side"], section=s["section"],
            speaker=s["speaker"], text=s["text"], position=s["position"],
        )
        for s in sec_rows
    ]
    definitions = [
        Definition(id=d["id"], side=d["side"], term=d["term"], definition=d["definition"])
        for d in def_rows
    ]
    speakers = [
        DebateSpeaker(
            raw_label=s["raw_label"], role=s["role"],
            side=s["side"], speaker_name=s["speaker_name"],
        )
        for s in spk_rows
    ]
    return _row_to_out(row, [k["word"] for k in kws], sections, definitions, speakers)


@router.post("", response_model=DebateOut, status_code=status.HTTP_201_CREATED)
def create_debate(
    payload: DebateCreate,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        try:
            cur = conn.execute(
                """INSERT INTO debates
                   (topic, side, team_a, team_b, competition, round, date, transcript)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    payload.topic, payload.side, payload.team_a, payload.team_b,
                    payload.competition, payload.round,
                    payload.date.isoformat() if payload.date else None,
                    payload.transcript,
                ),
            )
        except Exception as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
        debate_id = cur.lastrowid
        try:
            emb = embed_one((payload.topic + "\n" + payload.transcript)[:4000])
            conn.execute(
                "INSERT INTO debates_vec (debate_id, embedding) VALUES (?, ?)",
                (debate_id, to_blob(emb)),
            )
        except Exception:
            pass  # search still works via FTS5
        row = conn.execute("SELECT * FROM debates WHERE id = ?", (debate_id,)).fetchone()
    return _row_to_out(row)


@router.put("/{debate_id}", response_model=DebateOut)
def update_debate(
    debate_id: int,
    payload: DebateUpdate,
    user: Annotated[dict, Depends(current_user)],
):
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No fields to update")
    if "date" in fields and fields["date"] is not None:
        fields["date"] = fields["date"].isoformat()

    sets = ", ".join(f"{k} = ?" for k in fields)
    params = list(fields.values()) + [debate_id]
    with get_conn() as conn:
        cur = conn.execute(f"UPDATE debates SET {sets} WHERE id = ?", params)
        if cur.rowcount == 0:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        row = conn.execute("SELECT * FROM debates WHERE id = ?", (debate_id,)).fetchone()
    return _row_to_out(row)


@router.delete("/{debate_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_debate(
    debate_id: int,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        conn.execute("DELETE FROM debates_vec WHERE debate_id = ?", (debate_id,))
        cur = conn.execute("DELETE FROM debates WHERE id = ?", (debate_id,))
        if cur.rowcount == 0:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
