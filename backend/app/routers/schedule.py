"""Competition schedule + calendar (A4, A5)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import current_user
from app.db import get_conn
from app.models import (
    CalendarEvent,
    CompetitionCreate,
    CompetitionOut,
    PrepBlockOut,
)


router = APIRouter(tags=["schedule"])


def _generate_prep_blocks(starts_at: datetime) -> list[tuple[datetime, datetime, str]]:
    """Default 3 prep blocks at T-7d, T-3d, T-1d, each 90 minutes ending at the
    same time-of-day as the competition."""
    base = starts_at
    blocks = []
    for days, label in [(7, "T-7天 准备"), (3, "T-3天 准备"), (1, "T-1天 准备")]:
        end = base - timedelta(days=days)
        start = end - timedelta(minutes=90)
        blocks.append((start, end, label))
    return blocks


def _competition_row_to_out(conn, row) -> CompetitionOut:
    pb_rows = conn.execute(
        "SELECT * FROM prep_blocks WHERE competition_id = ? ORDER BY starts_at",
        (row["id"],),
    ).fetchall()
    return CompetitionOut(
        id=row["id"], name=row["name"], motion=row["motion"], side=row["side"],
        starts_at=datetime.fromisoformat(row["starts_at"]),
        ends_at=datetime.fromisoformat(row["ends_at"]) if row["ends_at"] else None,
        location=row["location"], notes=row["notes"],
        prep_blocks=[
            PrepBlockOut(
                id=pb["id"], competition_id=pb["competition_id"],
                starts_at=datetime.fromisoformat(pb["starts_at"]),
                ends_at=datetime.fromisoformat(pb["ends_at"]),
                label=pb["label"],
            )
            for pb in pb_rows
        ],
    )


@router.get("/competitions", response_model=list[CompetitionOut])
def list_competitions(user: Annotated[dict, Depends(current_user)]):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM competitions WHERE user_id = ? ORDER BY starts_at",
            (user["id"],),
        ).fetchall()
        return [_competition_row_to_out(conn, r) for r in rows]


@router.post("/competitions", response_model=CompetitionOut, status_code=status.HTTP_201_CREATED)
def create_competition(
    payload: CompetitionCreate,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO competitions
               (user_id, name, motion, side, starts_at, ends_at, location, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user["id"], payload.name, payload.motion, payload.side,
                payload.starts_at.isoformat(),
                payload.ends_at.isoformat() if payload.ends_at else None,
                payload.location, payload.notes,
            ),
        )
        comp_id = cur.lastrowid
        for start, end, label in _generate_prep_blocks(payload.starts_at):
            conn.execute(
                "INSERT INTO prep_blocks (competition_id, starts_at, ends_at, label) VALUES (?, ?, ?, ?)",
                (comp_id, start.isoformat(), end.isoformat(), label),
            )
        row = conn.execute("SELECT * FROM competitions WHERE id = ?", (comp_id,)).fetchone()
        return _competition_row_to_out(conn, row)


@router.delete("/competitions/{comp_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_competition(
    comp_id: int,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM competitions WHERE id = ? AND user_id = ?",
            (comp_id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")


@router.get("/schedule", response_model=list[CalendarEvent])
def schedule(user: Annotated[dict, Depends(current_user)]):
    """All competitions, prep blocks, and document tasks the user can see."""
    events: list[CalendarEvent] = []
    with get_conn() as conn:
        comps = conn.execute(
            "SELECT * FROM competitions WHERE user_id = ?", (user["id"],),
        ).fetchall()
        for c in comps:
            events.append(CalendarEvent(
                id=f"comp-{c['id']}",
                title=f"🏆 {c['name']}",
                start=datetime.fromisoformat(c["starts_at"]),
                end=datetime.fromisoformat(c["ends_at"]) if c["ends_at"] else None,
                color="#dc2626",
                extendedProps={
                    "type": "competition",
                    "motion": c["motion"],
                    "side": c["side"],
                    "location": c["location"],
                    "notes": c["notes"],
                    "name": c["name"],
                },
            ))
            pbs = conn.execute(
                "SELECT * FROM prep_blocks WHERE competition_id = ?", (c["id"],),
            ).fetchall()
            for pb in pbs:
                events.append(CalendarEvent(
                    id=f"prep-{pb['id']}",
                    title=f"📝 {pb['label']} ({c['name']})",
                    start=datetime.fromisoformat(pb["starts_at"]),
                    end=datetime.fromisoformat(pb["ends_at"]),
                    color="#2563eb",
                    extendedProps={
                        "type": "prep",
                        "competition_id": c["id"],
                        "label": pb["label"],
                        "competition_name": c["name"],
                    },
                ))

        # Tasks with a deadline, on docs the user owns or collaborates on,
        # OR tasks assigned to them by email / @all (in case they're not yet a
        # collaborator in the membership sense).
        email_lc = user["email"].lower()
        task_rows = conn.execute(
            """
            SELECT t.*, d.title AS doc_title
            FROM document_tasks t
            JOIN documents d ON d.id = t.document_id
            WHERE t.deadline IS NOT NULL
              AND (
                d.owner_id = ?
                OR EXISTS (SELECT 1 FROM document_collaborators c
                           WHERE c.document_id = d.id AND c.user_id = ?)
                OR LOWER(t.assignee_email) = ?
                OR t.assignee_label = 'all'
              )
            """,
            (user["id"], user["id"], email_lc),
        ).fetchall()
        for t in task_rows:
            done = bool(t["completed"])
            assignee = t["assignee_email"] or (
                "@所有人" if t["assignee_label"] == "all" else "未指派"
            )
            title = ("✅ " if done else "📌 ") + f"[{assignee}] {t['description'][:60]}"
            events.append(CalendarEvent(
                id=f"task-{t['id']}",
                title=title,
                start=datetime.fromisoformat(t["deadline"]),
                color="#16a34a" if done else "#f59e0b",
                extendedProps={
                    "type": "task",
                    "task_id": t["id"],
                    "document_id": t["document_id"],
                    "document_title": t["doc_title"],
                    "description": t["description"],
                    "assignee_email": t["assignee_email"],
                    "assignee_label": t["assignee_label"],
                    "completed": done,
                },
            ))
    return events
