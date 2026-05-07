"""A10: ingesting the same corpus twice must not produce duplicate rows.

We mock the BGE-M3 embed call and python-docx parse so the test runs without
~2GB of model weights.
"""
import os
from pathlib import Path
from unittest import mock

import numpy as np
import pytest


@pytest.fixture
def fixture_dir(tmp_path):
    """Create 5 .docx-named files (we mock extract_text so contents don't matter)."""
    d = tmp_path / "corpus"
    d.mkdir()
    names = [
        "1-决赛 中山大学 VS 天津师范大学 人像机器一样-480P 标清-AVC.aac-文稿-转写结果.docx",
        "1-小组赛 复旦大学vs北京师范大学-480P 标清-AVC.aac-文稿-转写结果.docx",
        "1-初赛 香港大学-莫纳什大学-360P 流畅-AVC.aac-文稿-转写结果.docx",
        "1-总决赛西南政法大学VS清华大学 幸福是主观的-480P 标清-AVC.aac-文稿-转写结果.docx",
        "1-决赛 北京邮电大学 VS 国防科技大学 当个麻瓜更痛苦-480P 标清-AVC.aac-文稿-转写结果.docx",
    ]
    for i, n in enumerate(names):
        (d / n).write_bytes(f"fake-content-{i}".encode())
    return d


def test_ingest_idempotent(tmp_path, fixture_dir):
    os.environ["DB_PATH"] = str(tmp_path / "test.db")
    os.environ["DATA_DIR"] = str(tmp_path)
    os.environ["AUDIO_DIR"] = str(tmp_path / "audio")

    import importlib
    import app.config as config
    importlib.reload(config)
    import app.db as db
    importlib.reload(db)
    from ingest import ingest as ing
    importlib.reload(ing)

    fake_emb = np.zeros(config.settings.embedding_dim, dtype=np.float32)

    with mock.patch.object(ing, "embed_one", return_value=fake_emb), \
         mock.patch.object(ing, "extract_text", side_effect=lambda p: f"text for {p.name}"):
        first = ing.ingest_dir(fixture_dir)
        second = ing.ingest_dir(fixture_dir)

    assert first["inserted"] == 5
    assert first["skipped"] == 0
    # Second run: every file should be skipped (idempotency).
    assert second["inserted"] == 0
    assert second["skipped"] == 5

    # And there should still be exactly 5 rows.
    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM debates").fetchone()["c"]
    assert n == 5
