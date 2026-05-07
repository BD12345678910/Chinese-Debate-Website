"""A3 evidence mode anti-hallucination — verify that excerpts not present in
the source transcript are filtered out before being returned to the user.

We don't need to call DeepSeek or load embeddings — we test the filter logic
directly on a fabricated LLM response.
"""
import pytest


@pytest.mark.asyncio
async def test_evidence_filters_unverified(monkeypatch, tmp_path):
    import os
    os.environ["DB_PATH"] = str(tmp_path / "test.db")
    os.environ["DATA_DIR"] = str(tmp_path)

    import importlib
    import app.config as config
    importlib.reload(config)
    import app.db as db
    importlib.reload(db)
    from app.routers import scripts as scripts_mod
    importlib.reload(scripts_mod)

    db.bootstrap()
    with db.connect() as conn:
        for did, transcript in [
            (1, "事实A：人工智能在某些任务上效率更高。这是一句存在的真话。"),
            (2, "事实B：但在创造力领域，人类至今仍占优势。"),
        ]:
            conn.execute(
                "INSERT INTO debates (id, topic, transcript) VALUES (?, ?, ?)",
                (did, f"topic-{did}", transcript),
            )

    monkeypatch.setattr(scripts_mod, "_retrieve_similar", lambda motion, k=8: [
        {"id": 1, "topic": "topic-1", "competition": None,
         "transcript": "事实A：人工智能在某些任务上效率更高。这是一句存在的真话。"},
        {"id": 2, "topic": "topic-2", "competition": None,
         "transcript": "事实B：但在创造力领域，人类至今仍占优势。"},
    ])

    fake_llm = {
        "evidence": [
            {"debate_id": 1, "excerpt": "人工智能在某些任务上效率更高"},  # real
            {"debate_id": 1, "excerpt": "AI 已经超越人类整体智力"},      # hallucinated
            {"debate_id": 2, "excerpt": "人类至今仍占优势"},              # real
            {"debate_id": 99, "excerpt": "anything"},                     # bogus id
        ]
    }
    async def fake_chat_json(*a, **kw):
        return fake_llm
    monkeypatch.setattr(scripts_mod, "chat_json", fake_chat_json)

    from app.models import ScriptRequest
    resp = await scripts_mod._evidence(ScriptRequest(mode="evidence", motion="AI 利大于弊"))

    assert resp.evidence is not None
    excerpts = [e.excerpt for e in resp.evidence]
    assert "人工智能在某些任务上效率更高" in excerpts
    assert "人类至今仍占优势" in excerpts
    assert "AI 已经超越人类整体智力" not in excerpts
    assert all(e.debate_id in {1, 2} for e in resp.evidence)
    assert len(resp.evidence) == 2
