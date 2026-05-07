"""Pytest configuration: point the app at a temporary database for each test session."""
import os
import sys
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def _setup_tmp_db():
    tmp = Path(tempfile.mkdtemp(prefix="debate-test-"))
    os.environ["DB_PATH"] = str(tmp / "test.db")
    os.environ["DATA_DIR"] = str(tmp)
    os.environ["AUDIO_DIR"] = str(tmp / "audio")
    os.environ["JWT_SECRET"] = "test-secret"

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    yield tmp
