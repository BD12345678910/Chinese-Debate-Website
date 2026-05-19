"""AI features for the 写稿 editor: summarize / organize / evaluate / evidence /
rebut / counter-arguments. All endpoints require authentication."""
from __future__ import annotations

import logging
import re
from typing import Annotated
from urllib.parse import quote_plus

import httpx
from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import current_user
from app.config import settings
from app.db import get_conn
from app.deepseek import DeepSeekError, chat, chat_json
from app.embeddings import embed_one, to_blob
from app.models import (
    CounterArgument,
    CounterArgumentsRequest,
    CounterArgumentsResponse,
    EvaluateIssue,
    EvaluateRequest,
    EvaluateResponse,
    EvidenceResult,
    EvidenceSearchRequest,
    EvidenceSearchResponse,
    OrganizeResponse,
    RebutIssue,
    RebutRequest,
    RebutResponse,
    SummaryResponse,
    TextRequest,
)


log = logging.getLogger(__name__)

router = APIRouter(prefix="/writing", tags=["writing"])

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

OPPOSITE_SIDE = {"正方": "反方", "反方": "正方", "BOTH": "BOTH"}


# ---------- summarize ----------

@router.post("/summarize", response_model=SummaryResponse)
async def summarize(
    req: TextRequest,
    user: Annotated[dict, Depends(current_user)],
):
    sys_prompt = (
        "你是中文辩论稿写作助手。用 1-3 句话精炼地概括给定文段的核心意思，"
        "保持原意，输出纯文本，不要列点或前缀。"
    )
    try:
        out = await chat(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": req.text}],
            temperature=0.3, max_tokens=500,
        )
    except DeepSeekError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e}")
    return SummaryResponse(summary=out.strip())


# ---------- organize ----------

@router.post("/organize", response_model=OrganizeResponse)
async def organize(
    req: TextRequest,
    user: Annotated[dict, Depends(current_user)],
):
    sys_prompt = (
        "你是中文辩论稿写作助手。把用户给出的杂乱文段整理为清晰的 Markdown 结构："
        "用合适的二级 / 三级标题分组，必要时使用编号或项目符号。保留原文论据与措辞，"
        "不得增减观点；只调整结构。直接输出整理后的 Markdown 正文，不要任何解释。"
    )
    try:
        out = await chat(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": req.text}],
            temperature=0.4, max_tokens=4000,
        )
    except DeepSeekError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e}")
    return OrganizeResponse(organized=out.strip())


# ---------- evaluate ----------

@router.post("/evaluate", response_model=EvaluateResponse)
async def evaluate(
    req: EvaluateRequest,
    user: Annotated[dict, Depends(current_user)],
):
    sys_prompt = (
        "你是中文辩论稿严苛的审稿编辑。逐句审视用户的稿件，找出存在以下任一问题的"
        "具体片段："
        "（1）冗余/啰嗦——可以更短表达同一意思；"
        "（2）模糊——表述不清、含混、缺少具体性；"
        "（3）过长——一个句子嵌套太多分句；"
        "（4）逻辑断裂或论证薄弱；"
        "（5）口语化/不正式词；"
        "（6）其它明显写作问题。\n"
        "对每个问题输出：original（原文中实际存在的连续片段，必须能被字符串完全匹配，"
        "≤ 150 字）、issue（用一句中文说明问题）、suggestion（改写后的版本，保留原意）、"
        "category（冗余/模糊/过长/逻辑/口语/其它 之一）。\n"
        "若稿件没问题就输出 issues=[]。最多 8 条；优先选择最严重的。\n"
        '只输出 JSON： {"issues":[{"original":"...","issue":"...","suggestion":"...","category":"..."}]}'
    )
    try:
        data = await chat_json(
            [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": req.content},
            ],
            temperature=0.3, max_tokens=3000,
        )
    except DeepSeekError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e}")

    def _norm(s: str) -> str:
        return re.sub(r"\s+", "", s)

    content_norm = _norm(req.content)

    issues: list[EvaluateIssue] = []
    for it in data.get("issues", []):
        original = (it.get("original") or "").strip()
        suggestion = (it.get("suggestion") or "").strip()
        issue = (it.get("issue") or "").strip()
        if not (original and suggestion and issue):
            continue
        # Anti-hallucination: keep issues whose `original` appears in the doc.
        # We compare both verbatim and with whitespace collapsed, because the
        # LLM frequently strips line breaks / trailing spaces from its quote
        # even when the underlying text is real.
        if original in req.content or _norm(original) in content_norm:
            issues.append(EvaluateIssue(
                original=original, issue=issue, suggestion=suggestion,
                category=it.get("category"),
            ))
    return EvaluateResponse(issues=issues)


# ---------- search evidence ----------

async def _ddg_keyword_search(keywords: str, max_results: int = 8) -> list[EvidenceResult]:
    """Scrape DuckDuckGo's HTML endpoint. Returns up to `max_results` hits.

    html.duckduckgo.com is blocked from mainland China without a proxy. If the
    SEARCH_PROXY setting is configured (e.g. socks5://127.0.0.1:33211), every
    request from this helper is tunneled through it. SOCKS5 support comes from
    the httpx[socks] extra in pyproject.toml."""
    url = "https://html.duckduckgo.com/html/"
    client_kwargs: dict = {
        "timeout": 15,
        "headers": {"User-Agent": _USER_AGENT},
        "follow_redirects": True,
    }
    proxy = settings.search_proxy.strip()
    if proxy:
        client_kwargs["proxy"] = proxy
        log.info("DDG keyword search routing through proxy=%s", proxy)
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            r = await client.post(url, data={"q": keywords})
            html = r.text
    except httpx.HTTPError as e:
        log.exception("DuckDuckGo keyword search failed for q=%r", keywords)
        hint = (
            "请在 backend/.env 设置 SEARCH_PROXY（例如 socks5://127.0.0.1:33211）后重启后端。"
            if not proxy
            else f"已配置代理 {proxy}，但仍然失败 — 检查代理服务是否在线。"
        )
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"网络关键词搜索失败（{type(e).__name__}: {e}）。html.duckduckgo.com 在中国大陆"
            f"通常被屏蔽。{hint} 也可改用「语料库 · 自然语言」/「语料库 · 智能证据」模式。",
        )

    # Lightweight regex parsing: each hit lives in a result__body block.
    block_re = re.compile(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
        r'.*?<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
        re.DOTALL,
    )
    tag_re = re.compile(r"<[^>]+>")

    out: list[EvidenceResult] = []
    for m in block_re.finditer(html):
        href, title_html, snippet_html = m.groups()
        title = tag_re.sub("", title_html).strip()
        snippet = tag_re.sub("", snippet_html).strip()
        # DDG HTML uses redirect URLs like /l/?uddg=<encoded>; pull the real URL.
        real = href
        rd = re.search(r"uddg=([^&]+)", href)
        if rd:
            from urllib.parse import unquote
            real = unquote(rd.group(1))
        if title and snippet:
            out.append(EvidenceResult(title=title, snippet=snippet, url=real))
        if len(out) >= max_results:
            break
    return out


def _retrieve_similar(query: str, k: int = 6) -> list[dict]:
    emb = embed_one(query)
    with get_conn() as conn:
        vec_rows = conn.execute(
            "SELECT debate_id, distance FROM debates_vec WHERE embedding MATCH ? AND k = ? "
            "ORDER BY distance",
            (to_blob(emb), k),
        ).fetchall()
        if not vec_rows:
            return []
        ids = tuple(v["debate_id"] for v in vec_rows)
        ph = ",".join("?" * len(ids))
        debates = conn.execute(
            f"SELECT id, topic, competition, transcript FROM debates WHERE id IN ({ph})",
            ids,
        ).fetchall()
    by_id = {d["id"]: d for d in debates}
    return [
        {
            "id": v["debate_id"],
            "topic": by_id[v["debate_id"]]["topic"],
            "competition": by_id[v["debate_id"]]["competition"],
            "transcript": by_id[v["debate_id"]]["transcript"],
        }
        for v in vec_rows
        if v["debate_id"] in by_id
    ]


async def _llm_evidence_search(description: str) -> list[EvidenceResult]:
    """Find evidence for the user's natural-language ask, but only return
    excerpts that appear verbatim in the corpus (anti-hallucination)."""
    try:
        similar = _retrieve_similar(description, k=8)
    except Exception as e:
        log.exception("Embedding lookup failed for q=%r", description)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"语义检索失败（{type(e).__name__}: {e}）。多半是 BGE-M3 嵌入模型加载失败 — 若"
            f"无法访问 huggingface.co，请确认本地缓存存在，并把 backend/.env 里的 HF_OFFLINE "
            f"设为 true 后重启后端。",
        )
    if not similar:
        return []
    context = "\n\n---\n\n".join(
        f"[debate_id={s['id']}] 题目：{s['topic']}\n{s['transcript'][:1500]}"
        for s in similar
    )
    sys_prompt = (
        "你是辩论资料检索助手。仅基于提供的辩论文本，找出与用户描述相关的事实/数据/"
        "论据。每条证据必须 verbatim 引用文本片段（≥10 字），并附带 debate_id。"
        "不得编造或改写——必须是原文中实际存在的连续字符。"
    )
    user_prompt = (
        f"用户的描述/问题：{description}\n\n可用资料：\n{context}\n\n"
        '只输出 JSON： {"evidence":[{"debate_id":1,"excerpt":"原文连续片段","topic":"..."}]}'
    )
    try:
        data = await chat_json(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
            temperature=0.2, max_tokens=2500,
        )
    except DeepSeekError as e:
        log.exception("DeepSeek call failed in _llm_evidence_search")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"DeepSeek 调用失败：{e}")

    transcripts = {s["id"]: s["transcript"] for s in similar}
    topics = {s["id"]: s["topic"] for s in similar}
    out: list[EvidenceResult] = []
    for e in data.get("evidence", []):
        did = e.get("debate_id")
        excerpt = (e.get("excerpt") or "").strip()
        if did in transcripts and excerpt and excerpt in transcripts[did]:
            out.append(EvidenceResult(
                title=topics.get(did, f"#{did}"),
                snippet=excerpt,
                debate_id=did,
            ))
    return out


# Heuristic markers of "real evidence" in Chinese debate text. We use them as
# a server-side filter to discard LLM-returned excerpts that are still just
# generic claims even after the strict prompt.
_DIGIT_RE = re.compile(r"\d")
_PERCENT_RE = re.compile(r"(?:百分之[一二三四五六七八九十百千万零\d]+|\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*个百分点)")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}\s*年")
_QUOTE_RE = re.compile(r"[「『\"“][^」』\"”]{4,}[」』\"”]")
_SOURCE_HINTS = (
    "据", "根据", "调查显示", "数据显示", "报告指出", "报告显示", "研究表明",
    "研究发现", "统计", "白皮书", "蓝皮书", "年报", "教授", "院士", "博士",
    "专家指出", "学者指出", "联合国", "世界卫生组织", "卫健委", "教育部",
    "国家统计局", "央视", "新华社", "人民日报", "BBC", "CNN", "Nature",
    "Science", "Lancet", "麻省理工", "斯坦福", "哈佛",
)


def _looks_like_evidence(s: str) -> bool:
    """True if the excerpt contains concrete signals of being factual evidence:
    a number, a dated year, a percentage, a sourced attribution phrase, or a
    quoted statement. Pure rhetorical claims fail all of these."""
    if not s or len(s) < 12:
        return False
    if _PERCENT_RE.search(s):
        return True
    if _YEAR_RE.search(s):
        return True
    if any(h in s for h in _SOURCE_HINTS):
        return True
    if _QUOTE_RE.search(s):
        return True
    # Fallback: at least 3 digits somewhere (counts of people, dates, costs…).
    digits = _DIGIT_RE.findall(s)
    return len(digits) >= 3


async def _llm_strict_evidence_search(description: str) -> list[EvidenceResult]:
    """Stricter corpus search that only surfaces excerpts which read as actual
    evidence — data, dated studies, named sources, expert quotes — and rejects
    bare opinions/claims/value judgements."""
    try:
        similar = _retrieve_similar(description, k=10)
    except Exception as e:
        log.exception("Embedding lookup failed for q=%r", description)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"语义检索失败（{type(e).__name__}: {e}）。多半是 BGE-M3 嵌入模型加载失败 — 若"
            f"无法访问 huggingface.co，请确认本地缓存存在，并把 backend/.env 里的 HF_OFFLINE "
            f"设为 true 后重启后端。",
        )
    if not similar:
        return []
    context = "\n\n---\n\n".join(
        f"[debate_id={s['id']}] 题目：{s['topic']}\n{s['transcript'][:2000]}"
        for s in similar
    )
    sys_prompt = (
        "你是辩论证据筛选助手。从提供的辩论原文中，挑出可作为「硬证据」使用的片段——"
        "必须满足以下任一条件：\n"
        "  (a) 含具体数字 / 百分比 / 金额 / 时间 / 年份；\n"
        "  (b) 引用了具名机构、报告、研究或权威媒体（如：根据 XX 报告、XX 调查显示）；\n"
        "  (c) 直接引用了具名专家 / 学者 / 官员的发言；\n"
        "  (d) 描述了具体的事件、案例或可核查的事实。\n"
        "严禁选取以下内容：纯立场陈述、价值判断、修辞性论断、以「我认为/我们应当/由此可见」"
        "开头的概括，或仅含抽象概念的句子。\n"
        "每条证据必须 verbatim 引用文本中连续字符（≥15 字 ≤120 字），并附带 debate_id 与"
        "一句简短的 reason 说明它符合上述哪条标准。\n"
        "若资料中没有合格证据，输出空数组。"
    )
    user_prompt = (
        f"用户问题：{description}\n\n可用资料：\n{context}\n\n"
        '只输出 JSON： {"evidence":[{"debate_id":1,"excerpt":"原文连续片段","reason":"含百分比与年份"}]}'
    )
    try:
        data = await chat_json(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
            temperature=0.1, max_tokens=2500,
        )
    except DeepSeekError as e:
        log.exception("DeepSeek call failed in _llm_strict_evidence_search")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"DeepSeek 调用失败：{e}")

    transcripts = {s["id"]: s["transcript"] for s in similar}
    topics = {s["id"]: s["topic"] for s in similar}
    out: list[EvidenceResult] = []
    seen: set[tuple[int, str]] = set()
    for e in data.get("evidence", []):
        did = e.get("debate_id")
        excerpt = (e.get("excerpt") or "").strip()
        if did not in transcripts or not excerpt:
            continue
        if excerpt not in transcripts[did]:
            continue  # anti-hallucination
        if not _looks_like_evidence(excerpt):
            continue  # belt-and-suspenders heuristic filter
        key = (did, excerpt)
        if key in seen:
            continue
        seen.add(key)
        out.append(EvidenceResult(
            title=topics.get(did, f"#{did}"),
            snippet=excerpt,
            debate_id=did,
        ))
    return out


@router.post("/search-evidence", response_model=EvidenceSearchResponse)
async def search_evidence(
    req: EvidenceSearchRequest,
    user: Annotated[dict, Depends(current_user)],
):
    log.info("search-evidence mode=%s q=%r", req.mode, req.query)
    try:
        if req.mode == "keyword":
            results = await _ddg_keyword_search(req.query)
        elif req.mode == "evidence":
            results = await _llm_strict_evidence_search(req.query)
        else:
            results = await _llm_evidence_search(req.query)
    except HTTPException:
        # Helpers already logged + crafted a useful detail message; let it pass.
        raise
    except Exception as e:
        # Catch-all so the user gets a 502 with a real reason instead of a bare
        # 500 from FastAPI's default exception handler. The full traceback is
        # in the backend log.
        log.exception("search-evidence unexpected failure mode=%s", req.mode)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"证据搜索失败（{type(e).__name__}: {e}）。详细堆栈见后端日志。",
        )
    return EvidenceSearchResponse(mode=req.mode, results=results)


# ---------- rebut ----------

@router.post("/rebut", response_model=RebutResponse)
async def rebut(
    req: RebutRequest,
    user: Annotated[dict, Depends(current_user)],
):
    sys_prompt = (
        "你是经验丰富的中文辩论评委。仔细分析用户给出的论点，找出其中的逻辑漏洞、"
        "事实错误、概念混淆、以偏概全、滑坡谬误、循环论证、稻草人等问题。"
        "对每个问题输出：point（用户论点中存在问题的部分，简短引述）、"
        "problem（用一段话指出具体逻辑/事实问题，并给出反驳思路）。"
        "至多 6 条，优先重要的。\n"
        '只输出 JSON： {"issues":[{"point":"...","problem":"..."}]}'
    )
    try:
        data = await chat_json(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": req.argument}],
            temperature=0.5, max_tokens=2500,
        )
    except DeepSeekError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e}")
    issues = [
        RebutIssue(point=str(i.get("point", "")).strip(), problem=str(i.get("problem", "")).strip())
        for i in data.get("issues", [])
        if i.get("point") and i.get("problem")
    ]
    return RebutResponse(issues=issues)


# ---------- counter-arguments ----------

@router.post("/counter-arguments", response_model=CounterArgumentsResponse)
async def counter_arguments(
    req: CounterArgumentsRequest,
    user: Annotated[dict, Depends(current_user)],
):
    opposing = OPPOSITE_SIDE.get(req.side, "反方")
    # Tight length caps in the prompt so the JSON stays under budget; the
    # generic chat_json repair handles the rare cases where it doesn't.
    sys_prompt = (
        "你是中文辩论教练。给定辩题和用户的立场，生成对方立场（即用户对手方）"
        "可能提出的强有力论点，帮助用户做对抗性准备。要求："
        "（1）共生成 3-4 条论点，不要更多；"
        "（2）每条 title 不超过 25 字；"
        "（3）每条 points 数组给 2-3 条具体论据/论证路径，每条不超过 80 字；"
        "（4）整体输出尽量精炼，避免冗长解释。\n"
        '只输出 JSON： {"arguments":[{"title":"...","points":["...","..."]}]}'
    )
    user_prompt = f"辩题：{req.motion}\n用户立场：{req.side}\n请为「{opposing}」生成强论点。"
    messages = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ]

    # First attempt with a comfortable budget. If DeepSeek still truncates AND
    # repair can't save it, retry once with the maximum budget the model
    # supports (~8K). chat_json already attempts JSON repair on truncation.
    try:
        data = await chat_json(messages, temperature=0.7, max_tokens=6000)
    except DeepSeekError:
        try:
            data = await chat_json(messages, temperature=0.4, max_tokens=8000)
        except DeepSeekError as e2:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"LLM error: {e2}")

    args = [
        CounterArgument(title=str(a.get("title", "")).strip(), points=list(a.get("points", [])))
        for a in data.get("arguments", [])
        if a.get("title") and a.get("points")
    ]
    if not args:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "LLM 未返回任何有效论点，请重试")
    return CounterArgumentsResponse(opposing_side=opposing, arguments=args)
