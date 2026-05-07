"""Collaborative documents — owner CRUD + share-by-token + WebSocket co-edit."""
from __future__ import annotations

import asyncio
import secrets
from collections import defaultdict
from typing import Annotated, Optional

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)

from datetime import datetime

from app import authorship
from app.auth import current_user, decode_token, optional_user
from app.db import get_conn
from app.demo_doc import ensure_demo_doc
from app.models import (
    CollaboratorOut,
    DocumentCreate,
    DocumentOut,
    DocumentSummary,
    DocumentTaskCreate,
    DocumentTaskOut,
    DocumentTaskUpdate,
    DocumentUpdate,
    ShareRequest,
)


router = APIRouter(prefix="/documents", tags=["documents"])


# ---------- helpers ----------

def _row_to_out(row, *, is_owner: bool, can_edit: bool) -> DocumentOut:
    is_demo = bool(row["is_demo"]) if "is_demo" in row.keys() else False
    keys = row.keys() if hasattr(row, "keys") else ()
    raw_author = row["authorship_json"] if "authorship_json" in keys else None
    return DocumentOut(
        id=row["id"],
        title=row["title"],
        content=row["content"],
        is_owner=is_owner,
        # Demo docs are always read-only, even for the owner.
        can_edit=can_edit and not is_demo,
        is_demo=is_demo,
        share_token=row["share_token"] if is_owner else None,
        share_permission=row["share_permission"],
        version=row["version"],
        updated_at=row["updated_at"],
        authorship=authorship.to_wire(authorship.loads(raw_author)),
    )


def _resolve_access(
    conn,
    doc_id: int,
    user: Optional[dict],
    share_token: Optional[str],
) -> tuple[dict, bool, bool]:
    """Look up the doc and decide (row, is_owner, can_edit). Raises 403/404.

    Also auto-registers the user as a collaborator the first time they reach a
    shared doc, so the doc shows up in their `我的文档` sidebar afterwards.
    """
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    # Demo documents are *always* read-only, even for the owner.
    is_demo = bool(row["is_demo"])
    is_owner = user is not None and row["owner_id"] == user["id"]
    if is_owner:
        return row, True, not is_demo

    # Collaborators with an existing membership row keep access without needing
    # the share token re-presented every time.
    if user is not None:
        member = conn.execute(
            "SELECT 1 FROM document_collaborators WHERE document_id = ? AND user_id = ?",
            (doc_id, user["id"]),
        ).fetchone()
        if member:
            conn.execute(
                "UPDATE document_collaborators SET last_seen_at = datetime('now') "
                "WHERE document_id = ? AND user_id = ?",
                (doc_id, user["id"]),
            )
            can_edit = (row["share_permission"] == "edit") and not is_demo
            return row, False, can_edit

    if share_token and row["share_token"] and secrets.compare_digest(
        share_token, row["share_token"]
    ):
        # First-time access via share link — register if logged in.
        if user is not None:
            conn.execute(
                "INSERT OR IGNORE INTO document_collaborators (document_id, user_id) "
                "VALUES (?, ?)",
                (doc_id, user["id"]),
            )
        return row, False, (row["share_permission"] == "edit") and not is_demo
    raise HTTPException(status.HTTP_403_FORBIDDEN, "No access to this document")


# ---------- REST: owner-only listing ----------

@router.get("", response_model=list[DocumentSummary])
def list_documents(user: Annotated[dict, Depends(current_user)]):
    """Owned docs + docs the user has joined as a collaborator. Most-recently
    updated first. Backfills the per-account demo doc on first call so existing
    pre-feature accounts also see it."""
    with get_conn() as conn:
        ensure_demo_doc(conn, user["id"])
        rows = conn.execute(
            """
            SELECT d.id, d.title, d.updated_at, d.share_token, d.owner_id, d.is_demo
            FROM documents d
            WHERE d.owner_id = ?
            UNION ALL
            SELECT d.id, d.title, d.updated_at, d.share_token, d.owner_id, d.is_demo
            FROM documents d
            JOIN document_collaborators c ON c.document_id = d.id
            WHERE c.user_id = ? AND d.owner_id != ?
            ORDER BY 3 DESC
            """,
            (user["id"], user["id"], user["id"]),
        ).fetchall()
    return [
        DocumentSummary(
            id=r["id"], title=r["title"], updated_at=r["updated_at"],
            is_owner=r["owner_id"] == user["id"],
            has_share=r["share_token"] is not None,
            is_demo=bool(r["is_demo"]),
        )
        for r in rows
    ]


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def create_document(
    payload: DocumentCreate,
    user: Annotated[dict, Depends(current_user)],
):
    content = payload.content or ""
    # Imported docs (POSTed with non-empty content from a .md upload) are not
    # tracked, since the text was authored outside this app. Empty docs start
    # tracked so the user gets attribution from the first character they type.
    if content:
        author_blob = None
    else:
        author_blob = authorship.dumps([])
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO documents (owner_id, title, content, authorship_json) "
            "VALUES (?, ?, ?, ?)",
            (user["id"], payload.title or "未命名", content, author_blob),
        )
        row = conn.execute(
            "SELECT * FROM documents WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return _row_to_out(row, is_owner=True, can_edit=True)


# ---------- Resolve a share token to a doc (declared BEFORE /{doc_id}) ----------

@router.get("/by-share/{token}", response_model=DocumentOut)
def get_via_share(token: str, user: Annotated[Optional[dict], Depends(optional_user)]):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE share_token = ?", (token,)
        ).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Invalid or revoked share link")
        is_owner = user is not None and row["owner_id"] == user["id"]
        can_edit = is_owner or row["share_permission"] == "edit"
    return _row_to_out(row, is_owner=is_owner, can_edit=can_edit)


# ---------- REST: anyone-with-access ----------

@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(
    doc_id: int,
    user: Annotated[Optional[dict], Depends(optional_user)],
    share: Annotated[Optional[str], Query()] = None,
):
    with get_conn() as conn:
        row, is_owner, can_edit = _resolve_access(conn, doc_id, user, share)
    return _row_to_out(row, is_owner=is_owner, can_edit=can_edit)


@router.put("/{doc_id}", response_model=DocumentOut)
def update_document(
    doc_id: int,
    payload: DocumentUpdate,
    user: Annotated[Optional[dict], Depends(optional_user)],
    share: Annotated[Optional[str], Query()] = None,
):
    with get_conn() as conn:
        row, is_owner, can_edit = _resolve_access(conn, doc_id, user, share)
        if row["is_demo"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo document is read-only")
        if not can_edit:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Read-only access")

        sets, params = [], []
        if payload.title is not None:
            sets.append("title = ?"); params.append(payload.title)
        if payload.content is not None:
            sets.append("content = ?"); params.append(payload.content)
            # Recompute authorship runs against the new content. Anonymous /
            # share-link editors still have a JWT-derived email; if not, fall
            # back to a sentinel so we never silently credit the previous user.
            new_runs = authorship.update(
                authorship.loads(row["authorship_json"]),
                row["content"],
                payload.content,
                (user.get("email") if user else "") or "anon",
            )
            sets.append("authorship_json = ?")
            params.append(authorship.dumps(new_runs))
        if not sets:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "No fields to update")
        sets.append("updated_at = datetime('now')")
        sets.append("version = version + 1")
        params.append(doc_id)
        conn.execute(f"UPDATE documents SET {', '.join(sets)} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return _row_to_out(row, is_owner=is_owner, can_edit=can_edit)


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    doc_id: int,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT owner_id, is_demo FROM documents WHERE id = ?", (doc_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if row["owner_id"] != user["id"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can delete")
        if row["is_demo"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Demo document cannot be deleted")
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))


# ---------- Share link management ----------

@router.post("/{doc_id}/share", response_model=DocumentOut)
def enable_share(
    doc_id: int,
    payload: ShareRequest,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE id = ?", (doc_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if row["owner_id"] != user["id"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can share")
        token = row["share_token"] or secrets.token_urlsafe(24)
        conn.execute(
            "UPDATE documents SET share_token = ?, share_permission = ?, "
            "updated_at = datetime('now') WHERE id = ?",
            (token, payload.permission, doc_id),
        )
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return _row_to_out(row, is_owner=True, can_edit=True)


@router.delete("/{doc_id}/share", response_model=DocumentOut)
def disable_share(
    doc_id: int,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE id = ?", (doc_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if row["owner_id"] != user["id"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can share")
        conn.execute(
            "UPDATE documents SET share_token = NULL, share_permission = NULL, "
            "updated_at = datetime('now') WHERE id = ?",
            (doc_id,),
        )
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return _row_to_out(row, is_owner=True, can_edit=True)


# ---------- Collaborators (for @mention autocomplete) ----------

def _email_to_handle(email: str) -> str:
    return email.split("@", 1)[0].lower()


@router.get("/{doc_id}/collaborators", response_model=list[CollaboratorOut])
def list_collaborators(
    doc_id: int,
    user: Annotated[Optional[dict], Depends(optional_user)],
    share: Annotated[Optional[str], Query()] = None,
):
    with get_conn() as conn:
        row, _, _ = _resolve_access(conn, doc_id, user, share)
        # Owner first, then collaborators.
        owner = conn.execute(
            "SELECT id, email FROM users WHERE id = ?", (row["owner_id"],),
        ).fetchone()
        collabs = conn.execute(
            """SELECT u.id, u.email FROM users u
               JOIN document_collaborators c ON c.user_id = u.id
               WHERE c.document_id = ? AND u.id != ?""",
            (doc_id, row["owner_id"]),
        ).fetchall()
    out: list[CollaboratorOut] = []
    if owner:
        out.append(CollaboratorOut(
            user_id=owner["id"], email=owner["email"],
            handle=_email_to_handle(owner["email"]), is_owner=True,
        ))
    for c in collabs:
        out.append(CollaboratorOut(
            user_id=c["id"], email=c["email"],
            handle=_email_to_handle(c["email"]), is_owner=False,
        ))
    return out


# ---------- Tasks ----------

def _task_row_to_out(row, *, document_title: Optional[str] = None,
                    creator_email: Optional[str] = None) -> DocumentTaskOut:
    return DocumentTaskOut(
        id=row["id"],
        document_id=row["document_id"],
        document_title=document_title,
        creator_id=row["creator_id"],
        creator_email=creator_email,
        assignee_email=row["assignee_email"],
        assignee_label=row["assignee_label"],
        description=row["description"],
        deadline=datetime.fromisoformat(row["deadline"]) if row["deadline"] else None,
        completed=bool(row["completed"]),
        created_at=row["created_at"],
    )


@router.get("/{doc_id}/tasks", response_model=list[DocumentTaskOut])
def list_tasks(
    doc_id: int,
    user: Annotated[Optional[dict], Depends(optional_user)],
    share: Annotated[Optional[str], Query()] = None,
):
    with get_conn() as conn:
        _resolve_access(conn, doc_id, user, share)
        rows = conn.execute(
            """SELECT t.*, u.email AS creator_email
               FROM document_tasks t
               LEFT JOIN users u ON u.id = t.creator_id
               WHERE t.document_id = ?
               ORDER BY t.completed, COALESCE(t.deadline, '9999'), t.id""",
            (doc_id,),
        ).fetchall()
    return [_task_row_to_out(r, creator_email=r["creator_email"]) for r in rows]


@router.post("/{doc_id}/tasks", response_model=DocumentTaskOut,
             status_code=status.HTTP_201_CREATED)
def create_task(
    doc_id: int,
    payload: DocumentTaskCreate,
    user: Annotated[dict, Depends(current_user)],
    share: Annotated[Optional[str], Query()] = None,
):
    with get_conn() as conn:
        _, _, can_edit = _resolve_access(conn, doc_id, user, share)
        if not can_edit:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Read-only access")
        cur = conn.execute(
            """INSERT INTO document_tasks
                 (document_id, creator_id, assignee_email, assignee_label,
                  description, deadline)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                doc_id, user["id"],
                payload.assignee_email.lower() if payload.assignee_email else None,
                payload.assignee_label,
                payload.description,
                payload.deadline.isoformat() if payload.deadline else None,
            ),
        )
        row = conn.execute(
            """SELECT t.*, u.email AS creator_email
               FROM document_tasks t LEFT JOIN users u ON u.id = t.creator_id
               WHERE t.id = ?""",
            (cur.lastrowid,),
        ).fetchone()
    return _task_row_to_out(row, creator_email=row["creator_email"])


@router.patch("/{doc_id}/tasks/{task_id}", response_model=DocumentTaskOut)
def update_task(
    doc_id: int,
    task_id: int,
    payload: DocumentTaskUpdate,
    user: Annotated[dict, Depends(current_user)],
    share: Annotated[Optional[str], Query()] = None,
):
    fields = payload.model_dump(exclude_unset=True)
    if "deadline" in fields and fields["deadline"] is not None:
        fields["deadline"] = fields["deadline"].isoformat()
    if "assignee_email" in fields and fields["assignee_email"]:
        fields["assignee_email"] = fields["assignee_email"].lower()
    if "completed" in fields:
        fields["completed"] = 1 if fields["completed"] else 0
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No fields to update")
    sets = ", ".join(f"{k} = ?" for k in fields)
    params = list(fields.values()) + [task_id, doc_id]
    with get_conn() as conn:
        _, _, can_edit = _resolve_access(conn, doc_id, user, share)
        if not can_edit:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Read-only access")
        cur = conn.execute(
            f"UPDATE document_tasks SET {sets} WHERE id = ? AND document_id = ?",
            params,
        )
        if cur.rowcount == 0:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        row = conn.execute(
            """SELECT t.*, u.email AS creator_email
               FROM document_tasks t LEFT JOIN users u ON u.id = t.creator_id
               WHERE t.id = ?""",
            (task_id,),
        ).fetchone()
    return _task_row_to_out(row, creator_email=row["creator_email"])


@router.delete("/{doc_id}/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    doc_id: int,
    task_id: int,
    user: Annotated[dict, Depends(current_user)],
    share: Annotated[Optional[str], Query()] = None,
):
    with get_conn() as conn:
        _, _, can_edit = _resolve_access(conn, doc_id, user, share)
        if not can_edit:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Read-only access")
        cur = conn.execute(
            "DELETE FROM document_tasks WHERE id = ? AND document_id = ?",
            (task_id, doc_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")


# ---------- WebSocket co-edit ----------
# Last-write-wins. Each connected client receives every other client's edits in
# real time; the latest edit becomes canonical in the DB. Not OT/CRDT — but for
# a school project with two collaborators it's plenty.

class _Room:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.lock = asyncio.Lock()


_rooms: dict[int, _Room] = defaultdict(_Room)


async def _broadcast(doc_id: int, message: dict, exclude: WebSocket | None = None) -> None:
    room = _rooms[doc_id]
    dead: list[WebSocket] = []
    for c in room.clients:
        if c is exclude:
            continue
        try:
            await c.send_json(message)
        except Exception:
            dead.append(c)
    for d in dead:
        room.clients.discard(d)


def _ws_resolve_user(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    try:
        payload = decode_token(token)
        return {"id": int(payload["sub"]), "email": payload.get("email", "")}
    except HTTPException:
        return None


@router.websocket("/{doc_id}/ws")
async def collaborate(
    ws: WebSocket,
    doc_id: int,
    token: Optional[str] = Query(default=None),
    share: Optional[str] = Query(default=None),
):
    """Live co-edit channel. Auth via ?token=<jwt> or ?share=<share_token>."""
    user = _ws_resolve_user(token)
    # Resolve access using the same rules as REST.
    try:
        with get_conn() as conn:
            row, is_owner, can_edit = _resolve_access(conn, doc_id, user, share)
    except HTTPException as e:
        await ws.close(code=4403, reason=e.detail)
        return

    await ws.accept()
    room = _rooms[doc_id]
    room.clients.add(ws)
    await ws.send_json({
        "type": "init",
        "doc": {
            "id": row["id"], "title": row["title"], "content": row["content"],
            "version": row["version"], "can_edit": can_edit, "is_owner": is_owner,
            "authorship": authorship.to_wire(authorship.loads(row["authorship_json"])),
        },
        "peers": len(room.clients),
    })
    await _broadcast(doc_id, {"type": "presence", "peers": len(room.clients)}, exclude=ws)

    try:
        while True:
            msg = await ws.receive_json()
            mtype = msg.get("type")
            if mtype == "edit" and can_edit:
                title = msg.get("title")
                content = msg.get("content")
                new_authorship_wire = None
                async with room.lock:
                    with get_conn() as conn:
                        sets, params = [], []
                        if title is not None:
                            sets.append("title = ?"); params.append(str(title)[:200])
                        if content is not None:
                            cur_row = conn.execute(
                                "SELECT content, authorship_json FROM documents "
                                "WHERE id = ?",
                                (doc_id,),
                            ).fetchone()
                            new_runs = authorship.update(
                                authorship.loads(cur_row["authorship_json"]),
                                cur_row["content"],
                                str(content),
                                (user.get("email") if user else "") or "anon",
                            )
                            sets.append("content = ?"); params.append(str(content))
                            sets.append("authorship_json = ?")
                            params.append(authorship.dumps(new_runs))
                            new_authorship_wire = authorship.to_wire(new_runs)
                        if sets:
                            sets.append("updated_at = datetime('now')")
                            sets.append("version = version + 1")
                            params.append(doc_id)
                            conn.execute(
                                f"UPDATE documents SET {', '.join(sets)} WHERE id = ?",
                                params,
                            )
                            new_row = conn.execute(
                                "SELECT version, updated_at FROM documents WHERE id = ?",
                                (doc_id,),
                            ).fetchone()
                version = new_row["version"] if sets else row["version"]
                # Echo the recomputed authorship to the sender without resending
                # their own content (which would clobber their caret); send the
                # full update to everyone else.
                if content is not None:
                    await ws.send_json({
                        "type": "authorship",
                        "version": version,
                        "authorship": new_authorship_wire,
                    })
                await _broadcast(
                    doc_id,
                    {
                        "type": "update",
                        "title": title,
                        "content": content,
                        "version": version,
                        "authorship": new_authorship_wire,
                    },
                    exclude=ws,
                )
            elif mtype == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        room.clients.discard(ws)
        await _broadcast(doc_id, {"type": "presence", "peers": len(room.clients)})
