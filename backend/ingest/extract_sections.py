"""Full structured extraction from each debate transcript via DeepSeek.

For every debate, sends the full transcript and asks for:
  - the canonical 辩题 (motion)
  - 正方 / 反方 team names
  - every section / 环节 with its side and speaker
  - every term definition each side gave during 立论

Replaces the old `extract_arguments.py` (which only pulled 一辩立论 and
suffered from format variability).

Usage:
    python -m ingest.extract_sections                # all debates
    python -m ingest.extract_sections --limit 20     # first 20 only (validate first!)
    python -m ingest.extract_sections --redo         # re-extract even if already done
    python -m ingest.extract_sections --concurrency 3  # parallel API calls (default 1)

Idempotency: skips debates that already have at least one row in
`debate_sections`, unless --redo is passed.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from app.db import bootstrap, get_conn
from app.deepseek import chat_json, DeepSeekError
from ingest.parse_filename import parse as parse_name


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("extract_sections")


SYSTEM_PROMPT = """你是中文辩论文本分析专家。给定辩论赛转写文本（可能由语音自动转写得到，含口误、错字、说话人未标注），输出结构化 JSON。

输出说明：
1) metadata：
   - motion：本场辩题，必须是完整问句或论断（如"初中阶段实施教育分流是保障还是破坏了教育的公平效率"）。**不要**把队伍名后缀当作 motion。若没有明确辩题，输出空字符串。
   - team_affirmative：正方完整队伍名（如"蓝田圣保禄中学"、"上海中学联队"）。**不要**包含场次前缀。若无法识别，输出空字符串。
   - team_negative：反方完整队伍名，规则同上。

2) sections：辩论各环节按时间顺序列出。规范化环节名优先使用：
   一辩立论、二辩驳论、二辩质询、二辩质询小结、三辩盘问、三辩盘问小结、三辩攻辩、三辩攻辩小结、自由辩论、四辩结辩
   每条 section 包含：
   - section：环节名
   - side：'正方' / '反方' / null（自由辩论填 null）
   - speaker：'一辩' / '二辩' / '三辩' / '四辩' / '主席' / null
   - start_marker：该环节实际发言（**辩手发言，不是主席的引入语**）开头的连续 20-30 个字符，必须**逐字**复制自原文。

   **关键说明**：start_marker 必须是辩手讲话的开头几句，逐字复制，不要加任何修改、省略号或括号。我会用它在原文中定位该环节起点，所以必须能精确匹配。
   即使文本很长，也请尽量列出所有可识别的环节，不要因为篇幅而省略。

3) definitions：一辩立论中明确给出的术语定义（"我方将XX定义为..."、"开宗明义XX是指..."等）。每条 side / term / definition。无定义则空数组。

仅输出 JSON，不要任何其它文字。结构：
{
  "motion": "...",
  "team_affirmative": "...",
  "team_negative": "...",
  "sections": [
    {"section": "一辩立论", "side": "正方", "speaker": "一辩", "start_marker": "好的，谢谢主席，各位好"}
  ],
  "definitions": [
    {"side": "正方", "term": "幸福", "definition": "..."}
  ]
}"""


# Cap input length so the LLM has plenty of headroom to emit sections.
# DeepSeek-chat: 64k context, ~8k output cap. 30k input chars (~15k tokens)
# + 8k output tokens = comfortable margin for big JSON responses.
MAX_TRANSCRIPT_CHARS = 30_000


def _looks_like_real_motion(s: str) -> bool:
    """Reject obvious LLM hallucinations like '联队', '中学' — anything that's
    just a team-name fragment or too short to be a debate motion."""
    if not s or len(s.strip()) < 6:
        return False
    bad_endings = ("联队", "大学", "中学", "学院", "学校", "辩论队", "辩论社")
    if s.strip() in bad_endings:
        return False
    return True


async def _extract_one(transcript: str, current_topic: str | None, char_budget: int) -> dict:
    user_msg = (
        f"已知粗略辩题（来自文件名，可能错误）：{current_topic or '未知'}\n\n"
        f"完整转写文本：\n{transcript[:char_budget]}"
    )
    return await chat_json(
        [{"role": "system", "content": SYSTEM_PROMPT},
         {"role": "user", "content": user_msg}],
        temperature=0.2,
        max_tokens=4000,  # markers are tiny; no need for a big output budget
    )


async def _extract_with_retry(transcript: str, current_topic: str | None) -> dict:
    """First try with full budget; on transient failure, retry once."""
    budgets = [MAX_TRANSCRIPT_CHARS, MAX_TRANSCRIPT_CHARS // 2]
    last_err: Exception | None = None
    for i, budget in enumerate(budgets):
        try:
            return await _extract_one(transcript, current_topic, budget)
        except Exception as e:
            last_err = e
            log.warning("attempt %d/%d failed (budget=%d): %s",
                        i + 1, len(budgets), budget, str(e)[:200])
    assert last_err is not None
    raise last_err


def _slice_sections(transcript: str, sections: list[dict]) -> list[dict]:
    """Locate each section's start_marker in the transcript and slice out the
    section text as the substring from this marker to the next found marker.

    - Markers are searched in order, only forward from the previous match,
      so a phrase that appears twice (rare for ~30-char Chinese strings)
      can't trick us into slicing backwards.
    - If a marker is not found verbatim, the section is dropped.
    - Final section runs to end of transcript.
    """
    positions: list[int | None] = []
    cursor = 0
    for sec in sections:
        marker = (sec.get("start_marker") or "").strip()
        if len(marker) < 6:
            positions.append(None)
            continue
        idx = transcript.find(marker, cursor)
        if idx < 0:
            # Try a normalized fallback: collapse whitespace in both, retry.
            tnorm = " ".join(transcript.split())
            mnorm = " ".join(marker.split())
            i2 = tnorm.find(mnorm, cursor)
            idx = i2 if i2 >= 0 else -1
        if idx >= 0:
            positions.append(idx)
            cursor = idx + len(marker)
        else:
            positions.append(None)

    out: list[dict] = []
    for i, sec in enumerate(sections):
        start = positions[i]
        if start is None:
            continue
        # End at the next successfully-located marker, else end of transcript.
        end = len(transcript)
        for j in range(i + 1, len(positions)):
            if positions[j] is not None and positions[j] > start:
                end = positions[j]
                break
        text = transcript[start:end].strip()
        if text:
            out.append({**sec, "text": text})
    return out


def _has_sections(conn, debate_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM debate_sections WHERE debate_id = ? LIMIT 1", (debate_id,)
    ).fetchone()
    return row is not None


_VALID_SIDE = {"正方", "反方"}


def _store(conn, debate_id: int, transcript: str, data: dict, min_section_chars: int) -> int:
    """Replace this debate's sections + definitions + metadata with the LLM output.
    Returns number of sections stored."""
    raw_motion = (data.get("motion") or "").strip()
    motion = raw_motion if _looks_like_real_motion(raw_motion) else None
    team_a = (data.get("team_affirmative") or "").strip() or None
    team_b = (data.get("team_negative") or "").strip() or None

    # Reject team names that look like they might just be filename fragments.
    if team_a and len(team_a) < 3:
        team_a = None
    if team_b and len(team_b) < 3:
        team_b = None

    if motion or team_a or team_b:
        conn.execute(
            """UPDATE debates SET
                 topic  = COALESCE(?, topic),
                 team_a = COALESCE(?, team_a),
                 team_b = COALESCE(?, team_b)
               WHERE id = ?""",
            (motion, team_a, team_b, debate_id),
        )

    conn.execute("DELETE FROM debate_sections WHERE debate_id = ?", (debate_id,))
    conn.execute("DELETE FROM debate_definitions WHERE debate_id = ?", (debate_id,))

    sliced = _slice_sections(transcript, data.get("sections", []) or [])

    stored = 0
    for i, s in enumerate(sliced):
        section = (s.get("section") or "").strip()
        text = (s.get("text") or "").strip()
        if not section or len(text) < min_section_chars:
            continue
        side = s.get("side")
        if side not in _VALID_SIDE:
            side = None
        speaker = (s.get("speaker") or "").strip() or None
        conn.execute(
            """INSERT INTO debate_sections
                 (debate_id, side, section, speaker, text, position)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (debate_id, side, section, speaker, text, i),
        )
        stored += 1

    for d in data.get("definitions", []) or []:
        side = d.get("side")
        term = (d.get("term") or "").strip()
        definition = (d.get("definition") or "").strip()
        if side in _VALID_SIDE and term and definition:
            conn.execute(
                "INSERT INTO debate_definitions (debate_id, side, term, definition) VALUES (?, ?, ?, ?)",
                (debate_id, side, term, definition),
            )
    return stored


async def _process_debate(
    d: dict, redo: bool, min_section_chars: int, failures: list[tuple[int, str]],
) -> str:
    """Process a single debate. Returns 'stored' / 'skipped' / 'empty' / 'failed'."""
    if not redo:
        with get_conn() as conn:
            if _has_sections(conn, d["id"]):
                return "skipped"
    try:
        data = await _extract_with_retry(d["transcript"], d["topic"])
    except DeepSeekError as e:
        log.error("debate #%d extract failed (DeepSeekError): %s", d["id"], str(e)[:300])
        failures.append((d["id"], f"DeepSeek: {str(e)[:200]}"))
        return "failed"
    except Exception as e:
        log.exception("debate #%d unexpected error", d["id"])
        failures.append((d["id"], f"{type(e).__name__}: {str(e)[:200]}"))
        return "failed"

    with get_conn() as conn:
        n = _store(conn, d["id"], d["transcript"], data, min_section_chars)
    if n == 0:
        sec_count = len(data.get("sections", []) or [])
        log.warning(
            "debate #%d returned 0 sections after slicing "
            "(LLM listed %d sections; markers may not have matched the transcript). "
            "motion=%r teams=%r/%r",
            d["id"], sec_count, data.get("motion"),
            data.get("team_affirmative"), data.get("team_negative"),
        )
    return "stored" if n > 0 else "empty"


def _reset_all() -> None:
    """Wipe every extracted section + definition and restore topic/teams to
    the filename-derived values (so a subsequent run starts from a clean slate)."""
    bootstrap()
    with get_conn() as conn:
        conn.execute("DELETE FROM debate_sections")
        conn.execute("DELETE FROM debate_definitions")
        conn.execute("DELETE FROM rebuttal_sessions")  # FK target gone
        rows = conn.execute("SELECT id, source_file FROM debates").fetchall()
        for r in rows:
            parsed = parse_name(r["source_file"] or "")
            topic = parsed.motion or r["source_file"] or "未知辩题"
            conn.execute(
                "UPDATE debates SET topic = ?, team_a = ?, team_b = ?, round = ? WHERE id = ?",
                (topic, parsed.team_a, parsed.team_b, parsed.round, r["id"]),
            )
    log.info("reset complete: cleared sections + definitions, restored %d topics", len(rows))


async def run(limit: int | None, redo: bool, concurrency: int, min_section_chars: int) -> dict[str, int]:
    bootstrap()
    counts = {"stored": 0, "skipped": 0, "empty": 0, "failed": 0}

    with get_conn() as conn:
        sql = "SELECT id, topic, transcript FROM debates ORDER BY id"
        if limit:
            sql += f" LIMIT {int(limit)}"
        debates = [dict(r) for r in conn.execute(sql).fetchall()]

    log.info("considering %d debates, concurrency=%d", len(debates), concurrency)
    sem = asyncio.Semaphore(concurrency)
    failures: list[tuple[int, str]] = []

    async def task(d):
        async with sem:
            return await _process_debate(d, redo, min_section_chars, failures)

    coros = [task(d) for d in debates]
    for i, fut in enumerate(asyncio.as_completed(coros), 1):
        result = await fut
        counts[result] += 1
        if i % 20 == 0:
            log.info("progress %d/%d  %s", i, len(debates), counts)

    log.info("done %s", counts)
    if failures:
        log.error("--- %d failures ---", len(failures))
        for did, msg in failures[:10]:
            log.error("  debate #%d: %s", did, msg)
        if len(failures) > 10:
            log.error("  ... %d more (truncated)", len(failures) - 10)
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--redo", action="store_true",
                        help="Re-extract debates that already have sections.")
    parser.add_argument("--reset", action="store_true",
                        help="Wipe all sections + definitions and restore topic/teams "
                             "from the original filename, then exit. Use this if a previous "
                             "run produced garbage that you want to start over from.")
    parser.add_argument("--concurrency", type=int, default=3,
                        help="Parallel DeepSeek calls. Markers-only output is small "
                             "so 3 parallel is safe; bump to 5-10 if your account allows.")
    parser.add_argument("--min-section-chars", type=int, default=40,
                        help="Discard sections shorter than this (likely fragments).")
    args = parser.parse_args()

    if args.reset:
        _reset_all()
        return

    try:
        asyncio.run(run(args.limit, args.redo, args.concurrency, args.min_section_chars))
    except KeyboardInterrupt:
        log.warning("interrupted")
        sys.exit(130)


if __name__ == "__main__":
    main()
