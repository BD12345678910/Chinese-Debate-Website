"""Practice recording, transcription, and evaluation (A6, A7).

Two modes:
  * Free practice (POST /practice) — user picks the motion, gets clarity /
    argument / structure scores plus highlighted annotations on the transcript.
  * Rebuttal practice (POST /practice/rebuttal) — server hands the user a
    random 立论 from the corpus, user has 2 minutes to rebut it, gets
    relevance / argument / structure scores against the original 立论 plus
    annotations on the transcript.
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Annotated, Optional

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from app.auth import current_user
from app.config import settings
from app.db import get_conn
from app.deepseek import chat_json, DeepSeekError
from app.models import (
    ArgumentOut,
    PracticeFeedback,
    PracticeOut,
    RebuttalFeedback,
    RebuttalOut,
    TranscriptAnnotation,
)
from app.whisper import transcribe, WhisperError


router = APIRouter(prefix="/practice", tags=["practice"])


# Categories of problem annotations the LLM is allowed to flag. We keep the
# rebuttal-only ones in a separate set so the free-practice prompt doesn't
# even mention them — the LLM is less likely to hallucinate "mitigation"
# feedback when there's no opposing argument to mitigate.
_FREE_CATEGORIES: tuple[str, ...] = ("redundant", "contradiction", "vague", "fallacy")
_REBUTTAL_CATEGORIES: tuple[str, ...] = _FREE_CATEGORIES + ("irrelevant", "mitigation")

_CATEGORY_DEFS = {
    "redundant":     "内容重复 / 冗余：同一论点或解释被重复表达，没有新增信息；需指出哪两处重复。",
    "contradiction": "自相矛盾：前后两处陈述互相冲突，或同一句话内部前后矛盾；需指出冲突的两处。",
    "vague":         "表达模糊：论点本身含糊、缺少限定条件或不可证伪。注意：必须是论点本身就是空话；"
                     "如果只是某个词被识别成了别的词，绝对不能算 vague。",
    "fallacy":       "逻辑谬误：稻草人 / 滑坡 / 人身攻击 / 循环论证 / 偷换概念 / 诉诸权威 等可以明确归类的谬误；reason 中需写出谬误名称。",
    "irrelevant":    "偏题：反驳没有针对原立论的核心论点；reason 中需指出应当针对的核心论点。",
    "mitigation":    "削弱替代反驳：发言只是『虽然 ... 但 ...』式让步 / 加注，而不是真正反驳对方论点；"
                     "reason 中需引用具体的让步语句。",
}


def _annotation_prompt(allowed: tuple[str, ...]) -> str:
    """Build the annotation rules prompt for a given allowed-category set."""
    bullets = "\n".join(f"  · {k} —— {_CATEGORY_DEFS[k]}" for k in allowed)
    enum_list = " / ".join(allowed)
    return (
        "另外给出 0-6 条「逐字注释」(annotations)。\n"
        "\n"
        "【关键前提】发言文本来自 Whisper 语音识别，可能含有错别字、同音字、断词错误、漏字、"
        "标点错位。这些都不是辩手本人的过错。\n"
        "因此请【绝对不要】把以下任何一类内容标为问题 (kind=bad)：\n"
        "  × 错别字、别字、用词错误、用词不当、措辞、用语不规范；\n"
        "  × 语法不通、病句、句子不完整；\n"
        "  × 读音、发音、咬字、口齿、重读、停顿；\n"
        "  × 转写 / 听写 / 字幕本身的差异。\n"
        "如果一段问题只有靠「修改个别词」才能解释清楚，那它很可能是 Whisper 识别错误，请直接放弃这条注释。\n"
        "\n"
        f"你只能从以下 {len(allowed)} 个类别挑出问题 (kind=\"bad\")：\n"
        f"{bullets}\n"
        "\n"
        "每条 annotation 字段：\n"
        "  - quote: 发言文本中真实存在的连续字符 (≥6 字 ≤80 字)，可直接字符串匹配，"
        "不省略号、不拼接、不改写；\n"
        "  - kind: \"bad\" 或 \"good\"；\n"
        f"  - category: kind=\"bad\" 时，必须严格使用 {enum_list} 中的英文枚举值之一；"
        "kind=\"good\" 时置 null；\n"
        "  - reason: ≥10 字，必须落到该 category 对应的具体表现 (照该类别说明里的要求来写)；"
        "禁止「需要加强 / 不够清晰 / 表述不规范」等空泛话；\n"
        "  - suggestion: bad 时给出 ≥10 字的具体改写或反例 (推荐句式「应改为：『……』，而不是『……』」)；"
        "good 时置 null。good 用「这里好在……，因为……」格式。\n"
        "\n"
        "如果发言整体没有上述六类问题，宁可少给或不给 bad 注释，也不要硬找。"
        "good 注释 0-3 条即可。"
    )


# Phrases that mark a "bad" annotation as a transcription / wording complaint
# we want to suppress. The user explicitly said: most wording feedback comes
# from Whisper mishearing, not from real debate problems — so any callout that
# blames word choice / typos / pronunciation is almost certainly an artifact.
_TRANSCRIPTION_BLACKLIST = (
    "错别字", "别字", "错字", "拼写",
    "用词", "用语", "措辞", "字眼",
    "语法", "病句", "句子不完整", "搭配不当",
    "读音", "发音", "重读", "口齿", "咬字", "停顿", "语速",
    "转写", "听写", "字幕",
)


# Boilerplate phrases that signal generic filler instead of a concrete fix.
# Narrower than before — "表述模糊" / "表达模糊" used to be in here but those
# are now legitimate descriptions for the new `vague` category.
_BOILERPLATE_PHRASES = (
    "需要加强", "应加强", "应该加强", "可以更",
    "更清晰", "更具体", "更有力", "更明确",
    "建议加强", "建议改进", "建议提升", "建议优化",
    "需要改进", "有待提高", "有待加强",
)


def _too_boilerplate(s: str) -> bool:
    if not s:
        return True
    if len(s) < 6:
        return True
    return any(p in s for p in _BOILERPLATE_PHRASES) and "因为" not in s and "改为" not in s


def _is_transcription_complaint(*texts: Optional[str]) -> bool:
    for t in texts:
        if not t:
            continue
        if any(w in t for w in _TRANSCRIPTION_BLACKLIST):
            return True
    return False


def _filter_annotations(
    raw_items,
    transcript: str,
    allowed_categories: tuple[str, ...],
) -> list[TranscriptAnnotation]:
    """Drop hallucinated quotes, overlapping spans, vague feedback, and
    callouts that fall outside the allowed problem categories.

    We try a verbatim quote match first; if that fails, fall back to a
    whitespace-flexible regex so single line-breaks the model dropped from its
    quote don't kill an otherwise-real annotation.
    """
    out: list[TranscriptAnnotation] = []
    used_spans: list[tuple[int, int]] = []
    allowed = set(allowed_categories)

    def overlaps(a: int, b: int) -> bool:
        return any(not (b <= s or a >= e) for s, e in used_spans)

    def find_span(quote: str) -> tuple[int, int] | None:
        idx = transcript.find(quote)
        if idx >= 0:
            return idx, idx + len(quote)
        compact = re.sub(r"\s+", "", quote)
        if not compact:
            return None
        pattern = r"\s*".join(re.escape(c) for c in compact)
        m = re.search(pattern, transcript)
        if m:
            return m.start(), m.end()
        return None

    for it in raw_items or []:
        if not isinstance(it, dict):
            continue
        quote = (it.get("quote") or "").strip()
        kind = it.get("kind")
        reason = (it.get("reason") or "").strip()
        if not quote or kind not in ("good", "bad") or not reason:
            continue
        if _too_boilerplate(reason):
            continue
        span = find_span(quote)
        if not span:
            continue
        a, b = span
        if overlaps(a, b):
            continue

        suggestion = it.get("suggestion")
        if suggestion is not None:
            suggestion = str(suggestion).strip() or None

        category: Optional[str] = None
        if kind == "good":
            suggestion = None  # not meaningful for strengths
        else:
            cat_raw = (it.get("category") or "").strip().lower()
            if cat_raw not in allowed:
                # Either missing or one of the disallowed categories
                # (typically the wording / typo feedback we forbade) — drop.
                continue
            category = cat_raw
            # Wording / typo / pronunciation feedback is almost always a
            # Whisper artifact, never the user's actual debate weakness.
            if _is_transcription_complaint(reason, suggestion):
                continue
            if not suggestion or _too_boilerplate(suggestion):
                continue

        used_spans.append((a, b))
        out.append(TranscriptAnnotation(
            quote=transcript[a:b],
            kind=kind,
            reason=reason,
            suggestion=suggestion,
            category=category,
        ))
    out.sort(key=lambda a: transcript.find(a.quote))
    return out


async def _evaluate(transcript: str, motion: Optional[str], side: Optional[str]) -> dict:
    sys_prompt = (
        "你是中文辩论教练。根据辩手的发言文本，请同时完成两件事：\n"
        "1) 从三个维度打分（1-5）并给出书面理由（理由本身也不要纠结用词 / 错别字，"
        "因为发言文本来自 Whisper 语音识别）：\n"
        "   (a) clarity 表达清晰度，\n"
        "   (b) argument_strength 论证强度，\n"
        "   (c) structure 逻辑结构。\n"
        "2) " + _annotation_prompt(_FREE_CATEGORIES) + "\n"
        '只输出 JSON： {"clarity":{"score":1-5,"reason":"..."},'
        '"argument_strength":{"score":1-5,"reason":"..."},'
        '"structure":{"score":1-5,"reason":"..."},'
        '"annotations":[{"quote":"...","kind":"bad","category":"redundant","reason":"...","suggestion":"..."}]}'
    )
    user_prompt = (
        f"辩题：{motion or '未指定'}\n立场：{side or '未指定'}\n\n发言文本：\n{transcript}"
    )
    return await chat_json(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.3, max_tokens=3000,
    )


@router.post("", response_model=PracticeOut)
async def practice(
    user: Annotated[dict, Depends(current_user)],
    audio: UploadFile = File(...),
    motion: Optional[str] = Form(default=None),
    side: Optional[str] = Form(default=None),
):
    suffix = "." + (audio.filename or "audio.webm").rsplit(".", 1)[-1]
    audio_path = settings.audio_dir / f"{uuid.uuid4().hex}{suffix}"
    content = await audio.read()
    audio_path.write_bytes(content)

    try:
        transcript = await transcribe(audio_path, language="zh")
    except WhisperError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"STT error: {e}")

    # Whisper sometimes returns "" on near-silent or too-short clips. Don't
    # silently send empty text to the evaluator — that produces feedback that
    # can't possibly match what the user said.
    if not transcript.strip():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Whisper 没有识别出任何文字。请确认麦克风正常、录音不要太短，然后重试。",
        )

    try:
        feedback = await _evaluate(transcript, motion, side)
    except DeepSeekError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e}")

    # Anti-hallucination: replace whatever the LLM emitted with the validated,
    # span-anchored list before pydantic validation.
    feedback["annotations"] = [
        a.model_dump()
        for a in _filter_annotations(
            feedback.get("annotations"), transcript, _FREE_CATEGORIES
        )
    ]

    try:
        parsed = PracticeFeedback.model_validate(feedback)
    except Exception as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Bad feedback shape: {e}")

    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO practice_sessions
               (user_id, motion, side, audio_path, transcript,
                clarity_score, argument_score, structure_score, feedback_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user["id"], motion, side, str(audio_path), transcript,
                parsed.clarity.score, parsed.argument_strength.score, parsed.structure.score,
                json.dumps(parsed.model_dump(), ensure_ascii=False),
            ),
        )
        sid = cur.lastrowid

    return PracticeOut(
        id=sid, motion=motion, side=side, transcript=transcript, feedback=parsed,
        audio_url=f"/practice/{sid}/audio",
    )


@router.get("", response_model=list[PracticeOut])
def list_practice(user: Annotated[dict, Depends(current_user)]):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM practice_sessions WHERE user_id = ? ORDER BY id DESC LIMIT 50",
            (user["id"],),
        ).fetchall()
    out = []
    for r in rows:
        feedback = None
        if r["feedback_json"]:
            try:
                feedback = PracticeFeedback.model_validate_json(r["feedback_json"])
            except Exception:
                feedback = None
        # Only advertise the audio URL when the file is still on disk; older
        # rows whose audio was cleaned up shouldn't get a broken player.
        audio_url = (
            f"/practice/{r['id']}/audio"
            if r["audio_path"] and Path(r["audio_path"]).is_file()
            else None
        )
        out.append(PracticeOut(
            id=r["id"], motion=r["motion"], side=r["side"],
            transcript=r["transcript"], feedback=feedback, created_at=r["created_at"],
            audio_url=audio_url,
        ))
    return out


def _safe_audio_path(stored: str) -> Path:
    """Resolve a stored audio path and refuse anything that escaped the
    configured audio directory. Defends against historical bad rows."""
    p = Path(stored).resolve()
    base = settings.audio_dir.resolve()
    try:
        p.relative_to(base)
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audio file not found")
    if not p.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audio file not found")
    return p


@router.get("/{session_id}/audio")
def get_practice_audio(
    session_id: int,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, audio_path FROM practice_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if not row or row["user_id"] != user["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audio not found")
    if not row["audio_path"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No audio recorded")
    p = _safe_audio_path(row["audio_path"])
    return FileResponse(p, media_type=_audio_media_type(p))


def _audio_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".webm": "audio/webm",
        ".ogg": "audio/ogg",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
    }.get(ext, "application/octet-stream")


# =============== Rebuttal practice ===============

def _section_row_to_argument(row) -> ArgumentOut:
    """A 一辩立论 row from debate_sections, exposed via the ArgumentOut shape
    that the frontend already understands."""
    return ArgumentOut(
        id=row["id"], debate_id=row["debate_id"], side=row["side"], text=row["text"],
        topic=row["topic"], competition=row["competition"],
    )


@router.get("/random-argument", response_model=ArgumentOut)
def random_argument(user: Annotated[dict, Depends(current_user)]):
    with get_conn() as conn:
        row = conn.execute(
            """SELECT s.id, s.debate_id, s.side, s.text, d.topic, d.competition
               FROM debate_sections s JOIN debates d ON d.id = s.debate_id
               WHERE s.section = '一辩立论'
                 AND s.side IN ('正方','反方')
                 AND length(s.text) >= 200
               ORDER BY RANDOM() LIMIT 1"""
        ).fetchone()
    if not row:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No 一辩立论 stored yet. Run `python -m ingest.extract_sections` first.",
        )
    return _section_row_to_argument(row)


async def _evaluate_rebuttal(original: str, side: str, rebuttal: str) -> dict:
    rebuttal_side = "反方" if side == "正方" else "正方"
    sys_prompt = (
        "你是中文辩论评委。下面给出原方一辩立论与反方的反驳发言，请同时完成两件事：\n"
        "1) 从三个维度打分（1-5）并给出书面理由（理由本身也不要纠结用词 / 错别字，"
        "因为反驳发言文本来自 Whisper 语音识别）：\n"
        "   (a) relevance 针对性：反驳是否准确针对立论的核心论点；\n"
        "   (b) argument_strength 论证强度：反驳的论证、举证、推理是否有力；\n"
        "   (c) structure 结构：反驳是否结构清晰、层次分明。\n"
        "   并给出 1-2 句整体 summary。\n"
        "2) 注释只针对【反驳方】的发言文本（不要注释原立论）。"
        + _annotation_prompt(_REBUTTAL_CATEGORIES) + "\n"
        '只输出 JSON： {"relevance":{"score":1-5,"reason":"..."},'
        '"argument_strength":{"score":1-5,"reason":"..."},'
        '"structure":{"score":1-5,"reason":"..."},'
        '"summary":"整体评价（1-2 句）",'
        '"annotations":[{"quote":"...","kind":"bad","category":"irrelevant","reason":"...","suggestion":"..."}]}'
    )
    user_prompt = (
        f"原方（{side}）一辩立论：\n{original}\n\n"
        f"反驳方（{rebuttal_side}）发言：\n{rebuttal}"
    )
    return await chat_json(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.3, max_tokens=2500,
    )


@router.post("/rebuttal", response_model=RebuttalOut)
async def submit_rebuttal(
    user: Annotated[dict, Depends(current_user)],
    audio: UploadFile = File(...),
    section_id: int = Form(...),
    duration_seconds: Optional[int] = Form(default=None),
):
    with get_conn() as conn:
        row = conn.execute(
            """SELECT s.id, s.debate_id, s.side, s.text, d.topic, d.competition
               FROM debate_sections s JOIN debates d ON d.id = s.debate_id
               WHERE s.id = ? AND s.section = '一辩立论'""",
            (section_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Section not found or not 一辩立论")
    arg_out = _section_row_to_argument(row)

    suffix = "." + (audio.filename or "audio.webm").rsplit(".", 1)[-1]
    audio_path = settings.audio_dir / f"{uuid.uuid4().hex}{suffix}"
    audio_path.write_bytes(await audio.read())

    try:
        transcript = await transcribe(audio_path, language="zh")
    except WhisperError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"STT error: {e}")

    if not transcript:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty transcript — recording too short or silent.")

    try:
        feedback = await _evaluate_rebuttal(row["text"], row["side"], transcript)
    except DeepSeekError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e}")

    feedback["annotations"] = [
        a.model_dump()
        for a in _filter_annotations(
            feedback.get("annotations"), transcript, _REBUTTAL_CATEGORIES
        )
    ]

    try:
        parsed = RebuttalFeedback.model_validate(feedback)
    except Exception as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Bad feedback shape: {e}")

    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO rebuttal_sessions
               (user_id, section_id, audio_path, transcript,
                relevance_score, argument_score, structure_score,
                feedback_json, duration_seconds)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user["id"], section_id, str(audio_path), transcript,
                parsed.relevance.score, parsed.argument_strength.score, parsed.structure.score,
                json.dumps(parsed.model_dump(), ensure_ascii=False),
                duration_seconds,
            ),
        )
        sid = cur.lastrowid

    return RebuttalOut(
        id=sid, argument=arg_out, transcript=transcript,
        feedback=parsed, duration_seconds=duration_seconds,
        audio_url=f"/practice/rebuttals/{sid}/audio",
    )


@router.get("/rebuttals", response_model=list[RebuttalOut])
def list_rebuttals(user: Annotated[dict, Depends(current_user)]):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT r.*, s.debate_id, s.side, s.text AS arg_text,
                      d.topic, d.competition
               FROM rebuttal_sessions r
               JOIN debate_sections s ON s.id = r.section_id
               JOIN debates d         ON d.id = s.debate_id
               WHERE r.user_id = ? ORDER BY r.id DESC LIMIT 50""",
            (user["id"],),
        ).fetchall()
    out: list[RebuttalOut] = []
    for r in rows:
        feedback = None
        if r["feedback_json"]:
            try:
                feedback = RebuttalFeedback.model_validate_json(r["feedback_json"])
            except Exception:
                feedback = None
        arg = ArgumentOut(
            id=r["section_id"], debate_id=r["debate_id"], side=r["side"],
            text=r["arg_text"], topic=r["topic"], competition=r["competition"],
        )
        audio_url = (
            f"/practice/rebuttals/{r['id']}/audio"
            if r["audio_path"] and Path(r["audio_path"]).is_file()
            else None
        )
        out.append(RebuttalOut(
            id=r["id"], argument=arg, transcript=r["transcript"],
            feedback=feedback, duration_seconds=r["duration_seconds"],
            created_at=r["created_at"], audio_url=audio_url,
        ))
    return out


@router.get("/rebuttals/{rebuttal_id}/audio")
def get_rebuttal_audio(
    rebuttal_id: int,
    user: Annotated[dict, Depends(current_user)],
):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, audio_path FROM rebuttal_sessions WHERE id = ?",
            (rebuttal_id,),
        ).fetchone()
    if not row or row["user_id"] != user["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audio not found")
    if not row["audio_path"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No audio recorded")
    p = _safe_audio_path(row["audio_path"])
    return FileResponse(p, media_type=_audio_media_type(p))
