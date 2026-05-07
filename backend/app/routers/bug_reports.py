"""Free-form bug / feedback reports submitted from the bottom-left widget.

The widget is deliberately available even to unauthenticated visitors, so this
endpoint is open. Authenticated submissions get linked to the user via JWT."""
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth import optional_user
from app.db import get_conn


router = APIRouter(prefix="/bug-reports", tags=["bug-reports"])


class BugReportIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    page: Optional[str] = Field(default=None, max_length=500)
    email: Optional[str] = Field(default=None, max_length=200)


@router.post("", status_code=status.HTTP_201_CREATED)
def submit(
    payload: BugReportIn,
    request: Request,
    user: Annotated[Optional[dict], Depends(optional_user)],
):
    if not payload.message.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty report")
    user_agent = request.headers.get("user-agent", "")[:500]
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO bug_reports (user_id, email, page, message, user_agent)
               VALUES (?, ?, ?, ?, ?)""",
            (
                user["id"] if user else None,
                payload.email or (user["email"] if user else None),
                payload.page,
                payload.message.strip(),
                user_agent,
            ),
        )
    return {"id": cur.lastrowid, "ok": True}
