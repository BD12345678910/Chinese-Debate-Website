"""Per-character authorship tracking for collaborative documents.

Authorship is stored as a list of ``{a: email, n: char_count}`` runs whose
total length equals ``len(content)``. ``None`` means the document is not
tracked (e.g. imported from a .md file) — server never updates those, and
the frontend hides the authorship overlay.

Updates are computed by diffing old and new content with longest-common
prefix / suffix bracketing: the middle slice that differs is attributed
to the user who emitted the edit. This is intentionally simple — we run on
top of last-write-wins WS semantics, so a CRDT-grade per-keystroke author
trace would be wasted complexity.
"""
from __future__ import annotations

import json
from typing import Optional


Run = tuple[str, int]  # (author_email, char_count)


def loads(raw: Optional[str]) -> Optional[list[Run]]:
    """Decode a stored authorship_json blob. NULL / invalid → None (untracked)."""
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    out: list[Run] = []
    for item in data:
        if not isinstance(item, dict):
            return None
        a = item.get("a")
        n = item.get("n")
        if not isinstance(a, str) or not isinstance(n, int) or n < 0:
            return None
        if n > 0:
            out.append((a, n))
    return out


def dumps(runs: Optional[list[Run]]) -> Optional[str]:
    if runs is None:
        return None
    return json.dumps([{"a": a, "n": n} for a, n in runs], ensure_ascii=False)


def to_wire(runs: Optional[list[Run]]) -> Optional[list[dict]]:
    """Shape the runs for transport to the frontend."""
    if runs is None:
        return None
    return [{"a": a, "n": n} for a, n in runs]


def _coalesce(runs: list[Run]) -> list[Run]:
    """Merge adjacent runs by the same author. Drops zero-length entries."""
    out: list[Run] = []
    for a, n in runs:
        if n <= 0:
            continue
        if out and out[-1][0] == a:
            out[-1] = (a, out[-1][1] + n)
        else:
            out.append((a, n))
    return out


def _split(runs: list[Run], k: int) -> tuple[list[Run], list[Run]]:
    """Cut ``runs`` so the left side covers exactly ``k`` characters."""
    if k <= 0:
        return [], list(runs)
    left: list[Run] = []
    consumed = 0
    for i, (a, n) in enumerate(runs):
        if consumed + n <= k:
            left.append((a, n))
            consumed += n
            if consumed == k:
                return left, list(runs[i + 1:])
        else:
            take = k - consumed
            left.append((a, take))
            right = [(a, n - take)] + list(runs[i + 1:])
            return left, right
    # k > total length — pad the missing tail with empty runs (caller's bug
    # but we'd rather not crash). Pad with last author or empty string.
    pad = k - consumed
    if pad > 0:
        last = runs[-1][0] if runs else ""
        left.append((last, pad))
    return left, []


def _total(runs: list[Run]) -> int:
    return sum(n for _, n in runs)


def init_runs(content: str, author: str) -> list[Run]:
    """Build the run list for a freshly-typed document."""
    if not content:
        return []
    return [(author, len(content))]


def update(
    runs: Optional[list[Run]],
    old_content: str,
    new_content: str,
    author: str,
) -> Optional[list[Run]]:
    """Apply a content change to an authorship run list.

    Returns the new run list, or ``None`` if tracking is disabled (``runs is
    None``). Robustly handles the case where ``runs`` is out of sync with
    ``old_content`` (e.g. legacy data) by re-anchoring to the new content
    and crediting any leftover length to ``author``.
    """
    if runs is None:
        return None
    if old_content == new_content:
        # Title-only edit etc. — keep authorship aligned to current content.
        if _total(runs) == len(new_content):
            return runs
        return _resync(runs, new_content, author)

    if _total(runs) != len(old_content):
        # Drift between stored runs and stored content (unexpected, but guard
        # against it). Resync against the *new* content directly.
        return _resync(runs, new_content, author)

    n_old, n_new = len(old_content), len(new_content)

    # Longest common prefix.
    lp = 0
    cap = min(n_old, n_new)
    while lp < cap and old_content[lp] == new_content[lp]:
        lp += 1

    # Longest common suffix (bounded so it doesn't overlap the prefix).
    ls = 0
    cap_s = min(n_old - lp, n_new - lp)
    while ls < cap_s and old_content[n_old - 1 - ls] == new_content[n_new - 1 - ls]:
        ls += 1

    deleted_mid = n_old - lp - ls
    inserted_mid = n_new - lp - ls

    prefix_runs, rest = _split(runs, lp)
    _del_runs, suffix_runs = _split(rest, deleted_mid)

    middle_runs: list[Run] = [(author, inserted_mid)] if inserted_mid > 0 else []
    return _coalesce(prefix_runs + middle_runs + suffix_runs)


def _resync(runs: list[Run], content: str, fallback_author: str) -> list[Run]:
    """When the stored runs don't match ``content`` length, truncate or pad
    them so the total equals ``len(content)``. Padding is attributed to
    ``fallback_author`` so it doesn't silently inherit someone else's name."""
    target = len(content)
    total = _total(runs)
    if total == target:
        return _coalesce(runs)
    if total > target:
        cut, _ = _split(runs, target)
        return _coalesce(cut)
    # total < target → pad the difference.
    return _coalesce(runs + [(fallback_author, target - total)])
