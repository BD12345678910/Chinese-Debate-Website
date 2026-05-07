"""Extract speaker mapping from each debate's transcript.

The auto-transcription tool labels speakers arbitrarily as 说话人1, 说话人2, ...
This script asks DeepSeek to map each label to its actual role in the debate
(主席 / 正方一辩 / 反方二辩 / 评委 / 计时员 / ...). The mapping is stored in
`debate_speakers` and the frontend uses it to render multi-speaker sections
(质询 / 自由辩论 / 盘问 / ...) as labelled, side-coloured utterance bubbles.

This is an INDEPENDENT step from extract_sections — it only needs the raw
transcript, not the section breakdown.

Usage:
    python -m ingest.extract_speakers              # extracted debates only (default)
    python -m ingest.extract_speakers --all         # every debate
    python -m ingest.extract_speakers --redo        # overwrite existing mappings
    python -m ingest.extract_speakers --limit 20
    python -m ingest.extract_speakers --concurrency 5

Idempotent: skips debates that already have a row in debate_speakers, unless
--redo is passed.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import re
import sys

from app.db import bootstrap, get_conn
from app.deepseek import chat_json, DeepSeekError


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("extract_speakers")


SYSTEM_PROMPT = """你是中文辩论文本分析专家。下面给出一段辩论赛开头的转写文本（含自我介绍、主席引介），以及该转写中出现的所有「说话人编号」。

请为每个编号判断其在辩论中的角色和姓名。

可能的角色：主席、正方一辩、正方二辩、正方三辩、正方四辩、反方一辩、反方二辩、反方三辩、反方四辩、评委、计时员

注意：
- 编号是转写软件随机分配的，不一定按顺序对应一辩二辩；要根据自我介绍判断。
- 若某编号无法识别，role 留空字符串。
- speaker_name 是个人姓名（如有），否则空字符串。

仅输出 JSON，不要任何其它文字：
{
  "speakers": [
    {"raw_label": "说话人1", "role": "主席",     "side": null,   "speaker_name": "邵子旭"},
    {"raw_label": "说话人2", "role": "正方一辩", "side": "正方", "speaker_name": "李恩可"},
    ...
  ]
}"""


# Only the introduction portion is needed — every speaker self-identifies in
# the opening 1-2 minutes of the debate.
INTRO_CHARS = 3000

_LABEL_RE = re.compile(r"说话人\d+")
_VALID_SIDE = {"正方", "反方"}


def _unique_labels(transcript_head: str) -> list[str]:
    """Return labels in order of first appearance, deduped."""
    seen = []
    seen_set = set()
    for m in _LABEL_RE.finditer(transcript_head):
        lab = m.group(0)
        if lab not in seen_set:
            seen.append(lab)
            seen_set.add(lab)
    return seen


async def _extract_one(transcript: str) -> dict:
    head = transcript[:INTRO_CHARS]
    labels = _unique_labels(head)
    if not labels:
        return {"speakers": []}
    user_msg = (
        f"出现的说话人编号：{', '.join(labels)}\n\n"
        f"开场转写文本：\n{head}"
    )
    return await chat_json(
        [{"role": "system", "content": SYSTEM_PROMPT},
         {"role": "user", "content": user_msg}],
        temperature=0.1,
        max_tokens=2000,
    )


def _has_speakers(conn, debate_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM debate_speakers WHERE debate_id = ? LIMIT 1", (debate_id,)
    ).fetchone()
    return row is not None


def _store(conn, debate_id: int, data: dict) -> int:
    speakers = data.get("speakers", []) or []
    if not speakers:
        return 0
    conn.execute("DELETE FROM debate_speakers WHERE debate_id = ?", (debate_id,))
    stored = 0
    for s in speakers:
        raw_label = (s.get("raw_label") or "").strip()
        if not raw_label or not _LABEL_RE.fullmatch(raw_label):
            continue
        role = (s.get("role") or "").strip() or None
        side = s.get("side")
        if side not in _VALID_SIDE:
            side = None
        speaker_name = (s.get("speaker_name") or "").strip() or None
        conn.execute(
            """INSERT INTO debate_speakers
                 (debate_id, raw_label, role, side, speaker_name)
               VALUES (?, ?, ?, ?, ?)""",
            (debate_id, raw_label, role, side, speaker_name),
        )
        stored += 1
    return stored


async def _process_debate(d: dict, redo: bool, failures: list[tuple[int, str]]) -> str:
    if not redo:
        with get_conn() as conn:
            if _has_speakers(conn, d["id"]):
                return "skipped"
    try:
        data = await _extract_one(d["transcript"])
    except DeepSeekError as e:
        log.error("debate #%d failed: %s", d["id"], str(e)[:200])
        failures.append((d["id"], f"DeepSeek: {str(e)[:200]}"))
        return "failed"
    except Exception as e:
        log.exception("debate #%d unexpected error", d["id"])
        failures.append((d["id"], f"{type(e).__name__}: {str(e)[:200]}"))
        return "failed"

    with get_conn() as conn:
        n = _store(conn, d["id"], data)
    if n == 0:
        log.warning("debate #%d returned 0 speakers", d["id"])
        return "empty"
    return "stored"


async def run(scope_all: bool, limit: int | None, redo: bool, concurrency: int) -> dict[str, int]:
    bootstrap()
    counts = {"stored": 0, "skipped": 0, "empty": 0, "failed": 0}

    with get_conn() as conn:
        if scope_all:
            sql = "SELECT id, transcript FROM debates ORDER BY id"
        else:
            sql = (
                "SELECT id, transcript FROM debates "
                "WHERE EXISTS (SELECT 1 FROM debate_sections WHERE debate_id = debates.id) "
                "ORDER BY id"
            )
        if limit:
            sql += f" LIMIT {int(limit)}"
        debates = [dict(r) for r in conn.execute(sql).fetchall()]

    log.info("considering %d debates, concurrency=%d, scope=%s",
             len(debates), concurrency, "all" if scope_all else "extracted-only")
    sem = asyncio.Semaphore(concurrency)
    failures: list[tuple[int, str]] = []

    async def task(d):
        async with sem:
            return await _process_debate(d, redo, failures)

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
    parser.add_argument("--all", action="store_true",
                        help="Process every debate, not just those with extracted sections.")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--redo", action="store_true",
                        help="Re-extract speakers for debates already mapped.")
    parser.add_argument("--concurrency", type=int, default=3)
    args = parser.parse_args()
    try:
        asyncio.run(run(args.all, args.limit, args.redo, args.concurrency))
    except KeyboardInterrupt:
        log.warning("interrupted")
        sys.exit(130)


if __name__ == "__main__":
    main()
