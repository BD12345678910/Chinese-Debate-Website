"""Thin DeepSeek client wrapper using the OpenAI-compatible Chat Completions API."""
from __future__ import annotations

import json
from typing import Any

import httpx

from app.config import settings


class DeepSeekError(RuntimeError):
    pass


async def chat(
    messages: list[dict[str, str]],
    *,
    response_format: dict | None = None,
    temperature: float = 0.7,
    max_tokens: int = 2048,
) -> str:
    if not settings.deepseek_api_key:
        raise DeepSeekError("DEEPSEEK_API_KEY is not set")

    payload: dict[str, Any] = {
        "model": settings.deepseek_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if response_format:
        payload["response_format"] = response_format

    async with httpx.AsyncClient(timeout=300) as client:
        r = await client.post(
            f"{settings.deepseek_base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if r.status_code >= 400:
            raise DeepSeekError(f"DeepSeek {r.status_code}: {r.text}")
        data = r.json()

    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as e:
        raise DeepSeekError(f"Unexpected response shape: {data}") from e


def _repair_truncated_json(raw: str) -> dict | None:
    """Best-effort recovery for JSON that DeepSeek cut short when it hit
    `max_tokens`.

    Strategy: walk the source tracking bracket / string state. If the document
    closes cleanly we just parse it. Otherwise truncate at the last `,` that
    appeared at the top of the root array/object — which is always a safe
    splice point — strip any partial value after it, then close every still-open
    `{` / `[`. Returns the parsed dict on success, or None if we can't make a
    salvageable structure (in which case the caller should error normally).
    """
    s = raw.strip()
    if not s or s[0] not in "{[":
        return None

    stack: list[str] = []     # expected closers, e.g. '}' for '{'
    in_str = False
    escape = False
    last_safe = -1            # offset right BEFORE a top-level `,`

    for i, ch in enumerate(s):
        if escape:
            escape = False
            continue
        if in_str:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return None  # malformed beyond our help
            stack.pop()
            if not stack:
                # Root closed naturally — the rest is garbage.
                try:
                    return json.loads(s[: i + 1])
                except json.JSONDecodeError:
                    return None
        elif ch == "," and len(stack) == 1:
            last_safe = i  # comma at depth 1 is a safe splice spot

    # Reached end of source without closing root → truncated. Repair.
    if last_safe < 0:
        # Couldn't even produce one complete element. Give up.
        return None

    candidate = s[:last_safe].rstrip(" \n\r\t,")

    # Recompute open brackets remaining on the truncated prefix.
    open_brackets: list[str] = []
    in_str = False
    escape = False
    for ch in candidate:
        if escape:
            escape = False
            continue
        if in_str:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            open_brackets.append("}")
        elif ch == "[":
            open_brackets.append("]")
        elif ch in "}]" and open_brackets and open_brackets[-1] == ch:
            open_brackets.pop()

    while open_brackets:
        candidate += open_brackets.pop()

    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


async def chat_json(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.5,
    max_tokens: int = 2048,
) -> dict:
    """Force JSON-mode and parse. Caller is responsible for schema.

    If DeepSeek truncates the response at `max_tokens`, we try a best-effort
    repair (close open brackets at the last safe comma) before erroring. This
    salvages most "cut off mid-array" failures so callers don't have to babysit
    token budgets perfectly."""
    raw = await chat(
        messages,
        response_format={"type": "json_object"},
        temperature=temperature,
        max_tokens=max_tokens,
    )
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        repaired = _repair_truncated_json(raw)
        if repaired is not None:
            return repaired
        raise DeepSeekError(f"DeepSeek returned invalid JSON: {raw[:500]}")
