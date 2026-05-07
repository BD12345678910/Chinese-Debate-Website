"""Script generation router (A3): outline / evidence / a2s / brainstorm."""
from __future__ import annotations

import json
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import optional_user
from app.db import get_conn
from app.deepseek import chat_json, DeepSeekError
from app.embeddings import embed_one, to_blob
from app.models import (
    Citation,
    OutlineArgument,
    ScriptRequest,
    ScriptResponse,
)


router = APIRouter(prefix="/scripts", tags=["scripts"])


def _retrieve_similar(motion: str, k: int = 5) -> list[dict]:
    """Top-k similar debates from the corpus by vector cosine."""
    emb = embed_one(motion)
    with get_conn() as conn:
        # sqlite-vec KNN: must use `k = ?`, not `LIMIT ?`.
        vec_rows = conn.execute(
            "SELECT debate_id, distance FROM debates_vec WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (to_blob(emb), k),
        ).fetchall()
        if not vec_rows:
            return []
        ids = tuple(v["debate_id"] for v in vec_rows)
        placeholders = ",".join("?" * len(ids))
        debates = conn.execute(
            f"SELECT id, topic, competition, transcript FROM debates WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    by_id = {d["id"]: d for d in debates}
    return [
        {
            "id": v["debate_id"],
            "topic": by_id[v["debate_id"]]["topic"],
            "competition": by_id[v["debate_id"]]["competition"],
            "transcript": by_id[v["debate_id"]]["transcript"],
            "distance": v["distance"],
        }
        for v in vec_rows
        if v["debate_id"] in by_id
    ]


def _context_block(similar: list[dict], excerpt_chars: int = 1500) -> str:
    parts = []
    for s in similar:
        excerpt = s["transcript"][:excerpt_chars]
        parts.append(f"[debate_id={s['id']}] 题目：{s['topic']}\n{excerpt}")
    return "\n\n---\n\n".join(parts)


# ---------- outline ----------
async def _outline(req: ScriptRequest) -> ScriptResponse:
    similar = _retrieve_similar(req.motion, k=5)
    sys_prompt = (
        "你是中文辩论教练。基于检索到的相似辩论资料，为用户的辩题与立场生成结构化论纲。"
        "必须输出 JSON，键为 arguments，每个论点包含 title 与 points 数组（至少 1 条），"
        "至少 3 个 arguments。可在 citations 中引用 debate_id 与原文片段。"
    )
    user_prompt = (
        f"辩题：{req.motion}\n立场：{req.side or '未指定'}\n\n"
        f"相似辩论资料：\n{_context_block(similar)}\n\n"
        '只输出 JSON： {"arguments": [{"title":"...","points":["..."],"citations":[{"debate_id":1,"excerpt":"..."}]}]}'
    )
    data = await chat_json(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.6,
    )
    args = []
    for a in data.get("arguments", []):
        cits = [Citation(**c) for c in a.get("citations", []) if "debate_id" in c]
        args.append(OutlineArgument(title=a.get("title", ""), points=a.get("points", []), citations=cits))
    if len(args) < 3:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "LLM produced fewer than 3 arguments")
    return ScriptResponse(mode="outline", arguments=args)


# ---------- evidence (anti-hallucination) ----------
async def _evidence(req: ScriptRequest) -> ScriptResponse:
    similar = _retrieve_similar(req.motion, k=8)
    sys_prompt = (
        "你是辩论资料检索助手。仅基于提供的辩论文本，找出可作为证据的客观陈述。"
        "每条证据必须 verbatim 引用文本片段（≥10 字），并附带 debate_id。"
        "不得编造、概括或改写片段——必须是原文中实际存在的连续字符。"
    )
    user_prompt = (
        f"用户需要为以下论点找证据：{req.motion}\n\n"
        f"可用资料：\n{_context_block(similar)}\n\n"
        '输出 JSON： {"evidence":[{"debate_id":1,"excerpt":"原文连续片段","topic":"..."}]}'
    )
    data = await chat_json(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.2,
    )
    transcripts = {s["id"]: s["transcript"] for s in similar}
    topics = {s["id"]: s["topic"] for s in similar}
    competitions = {s["id"]: s["competition"] for s in similar}
    verified: list[Citation] = []
    for e in data.get("evidence", []):
        did = e.get("debate_id")
        excerpt = (e.get("excerpt") or "").strip()
        if did in transcripts and excerpt and excerpt in transcripts[did]:
            verified.append(Citation(
                debate_id=did, excerpt=excerpt,
                topic=topics.get(did), competition=competitions.get(did),
            ))
    return ScriptResponse(mode="evidence", evidence=verified)


# ---------- argument2Script (multi-turn) ----------
async def _a2s(req: ScriptRequest) -> ScriptResponse:
    state: dict = {"bullets": req.bullets or [], "answers": req.answers or {}}
    session_id: Optional[int] = req.session_id

    with get_conn() as conn:
        if session_id:
            row = conn.execute("SELECT state_json FROM script_sessions WHERE id = ?",
                               (session_id,)).fetchone()
            if row:
                prior = json.loads(row["state_json"])
                prior.setdefault("answers", {}).update(state["answers"])
                if state["bullets"]:
                    prior["bullets"] = state["bullets"]
                state = prior

    sys_prompt = (
        "你是中文辩论稿撰写助手。用户给出论点要点；如果存在含糊、缺少论据或论证不严密之处，"
        "提出 1-3 个澄清问题；否则输出完整的辩论稿（约 800 字，包含开篇陈词、论点展开、结尾）。"
        "必须输出 JSON： 若需要澄清： {\"needs_clarification\":true,\"questions\":[\"...\"]} "
        "若可写稿： {\"needs_clarification\":false,\"script\":\"...\"}"
    )
    user_prompt = (
        f"辩题：{req.motion}\n立场：{req.side or '未指定'}\n"
        f"用户论点要点：\n- " + "\n- ".join(state["bullets"]) + "\n"
        f"已有用户回答：{json.dumps(state['answers'], ensure_ascii=False)}"
    )
    data = await chat_json(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.7, max_tokens=3000,
    )

    needs = bool(data.get("needs_clarification"))
    with get_conn() as conn:
        if session_id:
            conn.execute(
                "UPDATE script_sessions SET state_json=?, updated_at=datetime('now') WHERE id=?",
                (json.dumps(state, ensure_ascii=False), session_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO script_sessions (motion, side, state_json) VALUES (?, ?, ?)",
                (req.motion, req.side, json.dumps(state, ensure_ascii=False)),
            )
            session_id = cur.lastrowid

    if needs:
        return ScriptResponse(
            mode="a2s", needs_clarification=True,
            questions=data.get("questions", []), session_id=session_id,
        )
    return ScriptResponse(mode="a2s", script=data.get("script", ""), session_id=session_id)


# ---------- brainstorm ----------
async def _brainstorm(req: ScriptRequest) -> ScriptResponse:
    similar = _retrieve_similar(req.motion, k=3)
    sys_prompt = (
        "你是中文辩论思路生成器。给出多种角度的论证思路（5-10 条），按新颖度与可辩性排序。"
        '只输出 JSON： {"ideas":["...","..."]}'
    )
    user_prompt = (
        f"辩题：{req.motion}\n立场：{req.side or '未指定'}\n\n"
        f"参考资料：\n{_context_block(similar, excerpt_chars=600)}"
    )
    data = await chat_json(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.9,
    )
    return ScriptResponse(mode="brainstorm", ideas=data.get("ideas", []))


@router.post("", response_model=ScriptResponse)
async def generate_script(
    req: ScriptRequest,
    user: Annotated[Optional[dict], Depends(optional_user)],
):
    try:
        if req.mode == "outline":
            return await _outline(req)
        if req.mode == "evidence":
            return await _evidence(req)
        if req.mode == "a2s":
            return await _a2s(req)
        if req.mode == "brainstorm":
            return await _brainstorm(req)
    except DeepSeekError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e}")
    raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown mode: {req.mode}")
