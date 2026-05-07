"""Heuristic parser for filenames in the Chinese_Debate_Documents corpus.

Filenames are highly variable Chinese debate titles. They typically contain:
  - a leading "<round-num>-" prefix (e.g. "1-", "1-01 ", "1-01-")
  - an optional round keyword (决赛|半决赛|小组赛|场次N|...)
  - two team names separated by "vs"/"VS"
  - sometimes a trailing motion phrase
  - a long suffix like "-480P 标清-AVC.aac-文稿-转写结果.docx"

We do best-effort extraction and store NULL for fields we cannot parse,
keeping the original filename so re-processing is possible later.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


# Trailing technical suffix appended by the transcription tool.
_SUFFIX_RE = re.compile(
    r"""
    (?:\.mp4)?           # sometimes nested .mp4
    [-\s]*
    (?:\d+P\s*\S+)?      # 480P 标清 / 360P 流畅 / 1080P 高清
    [-\s]*AVC\.aac
    [-\s]*文稿
    [-\s]*转写结果
    \.docx?$
    """,
    re.VERBOSE,
)

# Numeric prefix like "1-", "12-01", "1-01 ", "1-01-"
_PREFIX_RE = re.compile(r"^\s*\d+[-\s]+(?:\d+[-\s]+)?")

# Round keywords, ordered longest-first so multi-char matches win.
_ROUND_KEYWORDS = [
    "决赛+颁奖",
    "总决赛",
    "半决赛一",
    "半决赛二",
    "半决赛",
    "四分之一决赛",
    "八强赛",
    "十六强",
    "八强",
    "初赛",
    "复赛",
    "预选赛",
    "资格赛",
    "团体赛",
    "小组赛",
    "决赛",
]
_ROUND_RE = re.compile(
    r"(?:" + "|".join(re.escape(k) for k in _ROUND_KEYWORDS) + r"|场次\s*\d+|场次|【[A-Za-z0-9]+组】|[A-H]组)"
)

_VS_RE = re.compile(r"\s*(?:VS|vs|Vs|vS|对阵|对)\s*", re.IGNORECASE)

# Common team-name suffixes — used to find where a team name ends and a motion
# begins. Greedy `.*` so the regex prefers the LAST suffix occurrence (e.g.
# "中国人民大学附属中学" matches as a whole, not just "中国人民大学").
# Bare 队/社 deliberately excluded — those characters appear inside motions
# (e.g. "队员", "社会") and would mis-split the team name.
_TEAM_TAIL_RE = re.compile(
    r"^(.*(?:大学|附属中学|附属小学|中学|小学|学院|学校|联队|联合辩论俱乐部|辩论俱乐部|辩论队|辩论社))"
)


@dataclass
class ParsedName:
    competition: Optional[str]
    round: Optional[str]
    team_a: Optional[str]
    team_b: Optional[str]
    motion: Optional[str]


def _strip_suffix(name: str) -> str:
    return _SUFFIX_RE.sub("", name).strip()


def _strip_prefix(name: str) -> str:
    return _PREFIX_RE.sub("", name).strip()


def _extract_round(name: str) -> tuple[Optional[str], str]:
    matches = [m.group(0).strip() for m in _ROUND_RE.finditer(name)]
    if not matches:
        return None, name
    rnd = " ".join(matches)
    cleaned = _ROUND_RE.sub(" ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -—,，")
    return rnd, cleaned


def _split_teams(rest: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    parts = _VS_RE.split(rest, maxsplit=1)
    if len(parts) != 2:
        return rest.strip() or None, None, None
    left = parts[0].strip(" -")
    right = parts[1].strip()

    team_a = left or None

    # Try to peel a recognisable team name off the front of `right`.
    m = _TEAM_TAIL_RE.match(right)
    if m:
        team_b = m.group(1).strip()
        motion = right[m.end():].strip(" -—,，。.")
        motion = motion or None
    else:
        # No recognised team suffix — assume right side is just the team name.
        team_b = right or None
        motion = None
    return team_a, team_b, motion


def parse(filename: str) -> ParsedName:
    """Best-effort parse. Always returns a ParsedName; fields may be None."""
    s = _strip_suffix(filename)
    s = _strip_prefix(s)
    rnd, s = _extract_round(s)
    team_a, team_b, motion = _split_teams(s)
    return ParsedName(
        competition=None,  # corpus filenames rarely identify the competition explicitly
        round=rnd,
        team_a=team_a,
        team_b=team_b,
        motion=motion,
    )
