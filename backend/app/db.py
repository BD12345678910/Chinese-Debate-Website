import sqlite3
from contextlib import contextmanager

import sqlite_vec

from app.config import settings


SCHEMA = """
CREATE TABLE IF NOT EXISTS debates (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  topic         TEXT NOT NULL CHECK(length(topic) > 0),
  side          TEXT,
  team_a        TEXT,
  team_b        TEXT,
  competition   TEXT,
  round         TEXT,
  date          TEXT,  -- future-date check enforced at API layer (Pydantic)
  transcript    TEXT NOT NULL,
  source_file   TEXT UNIQUE,
  file_hash     TEXT,
  created_at    TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_debates_competition ON debates(competition);
CREATE INDEX IF NOT EXISTS idx_debates_date ON debates(date);

CREATE TABLE IF NOT EXISTS keywords (
  id   INTEGER PRIMARY KEY AUTOINCREMENT,
  word TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS debate_keywords (
  debate_id  INTEGER NOT NULL REFERENCES debates(id) ON DELETE CASCADE,
  keyword_id INTEGER NOT NULL REFERENCES keywords(id) ON DELETE CASCADE,
  PRIMARY KEY(debate_id, keyword_id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS debates_fts USING fts5(
  topic, transcript, competition, content='debates', content_rowid='id',
  tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS debates_ai AFTER INSERT ON debates BEGIN
  INSERT INTO debates_fts(rowid, topic, transcript, competition)
  VALUES (new.id, new.topic, new.transcript, COALESCE(new.competition,''));
END;
CREATE TRIGGER IF NOT EXISTS debates_ad AFTER DELETE ON debates BEGIN
  INSERT INTO debates_fts(debates_fts, rowid, topic, transcript, competition)
  VALUES ('delete', old.id, old.topic, old.transcript, COALESCE(old.competition,''));
END;
CREATE TRIGGER IF NOT EXISTS debates_au AFTER UPDATE ON debates BEGIN
  INSERT INTO debates_fts(debates_fts, rowid, topic, transcript, competition)
  VALUES ('delete', old.id, old.topic, old.transcript, COALESCE(old.competition,''));
  INSERT INTO debates_fts(rowid, topic, transcript, competition)
  VALUES (new.id, new.topic, new.transcript, COALESCE(new.competition,''));
END;

CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  email         TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  created_at    TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS competitions (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name       TEXT NOT NULL,
  motion     TEXT,
  side       TEXT,
  starts_at  TEXT NOT NULL,
  ends_at    TEXT,
  location   TEXT,
  notes      TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_competitions_user ON competitions(user_id);

CREATE TABLE IF NOT EXISTS prep_blocks (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  competition_id INTEGER NOT NULL REFERENCES competitions(id) ON DELETE CASCADE,
  starts_at      TEXT NOT NULL,
  ends_at        TEXT NOT NULL,
  label          TEXT
);
CREATE INDEX IF NOT EXISTS idx_prep_competition ON prep_blocks(competition_id);

CREATE TABLE IF NOT EXISTS practice_sessions (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  motion          TEXT,
  side            TEXT,
  audio_path      TEXT,
  transcript      TEXT,
  clarity_score   INTEGER,
  argument_score  INTEGER,
  structure_score INTEGER,
  feedback_json   TEXT,
  created_at      TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_practice_user ON practice_sessions(user_id);

CREATE TABLE IF NOT EXISTS script_sessions (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER REFERENCES users(id) ON DELETE CASCADE,
  motion      TEXT,
  side        TEXT,
  state_json  TEXT NOT NULL,
  created_at  TEXT DEFAULT (datetime('now')),
  updated_at  TEXT DEFAULT (datetime('now'))
);

-- Structured debate sections: 一辩立论 / 二辩驳论 / 质询 / 质询小结 /
-- 盘问 / 盘问小结 / 自由辩论 / 四辩结辩 / etc. One row per section per debate.
CREATE TABLE IF NOT EXISTS debate_sections (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  debate_id   INTEGER NOT NULL REFERENCES debates(id) ON DELETE CASCADE,
  side        TEXT,           -- '正方' / '反方' / NULL (joint sections like 自由辩论)
  section     TEXT NOT NULL,  -- canonical section name
  speaker     TEXT,           -- '一辩' / '二辩' / '三辩' / '四辩' / '主席' / NULL
  text        TEXT NOT NULL CHECK(length(text) > 0),
  position    INTEGER NOT NULL,  -- ordering within debate
  created_at  TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_sections_debate ON debate_sections(debate_id, position);
CREATE INDEX IF NOT EXISTS idx_sections_section ON debate_sections(section);

-- Term definitions made by each side during 立论.
CREATE TABLE IF NOT EXISTS debate_definitions (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  debate_id   INTEGER NOT NULL REFERENCES debates(id) ON DELETE CASCADE,
  side        TEXT NOT NULL CHECK(side IN ('正方','反方')),
  term        TEXT NOT NULL,
  definition  TEXT NOT NULL,
  created_at  TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_definitions_debate ON debate_definitions(debate_id);

-- Map each 说话人N label (assigned arbitrarily by the auto-transcription tool)
-- to its role within the debate. Used by the frontend to replace 说话人2 with
-- "正方一辩" inside multi-speaker sections (质询 / 自由辩论 / 盘问 etc.).
CREATE TABLE IF NOT EXISTS debate_speakers (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  debate_id     INTEGER NOT NULL REFERENCES debates(id) ON DELETE CASCADE,
  raw_label     TEXT NOT NULL,           -- "说话人2"
  role          TEXT,                    -- "正方一辩" / "反方二辩" / "主席" / ...
  side          TEXT,                    -- "正方" / "反方" / null
  speaker_name  TEXT,                    -- person's name if known
  created_at    TEXT DEFAULT (datetime('now')),
  UNIQUE(debate_id, raw_label)
);
CREATE INDEX IF NOT EXISTS idx_speakers_debate ON debate_speakers(debate_id);

-- Collaborative documents (写稿). One row per document. A non-null share_token
-- grants access to anyone holding the token; share_permission decides whether
-- those guests can edit. Owner always has full access via JWT.
CREATE TABLE IF NOT EXISTS documents (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title            TEXT NOT NULL DEFAULT '未命名',
  content          TEXT NOT NULL DEFAULT '',
  -- JSON list of {a: email, n: char-count} runs that together cover `content`.
  -- NULL means authorship is not tracked (imported docs / pre-feature rows).
  authorship_json  TEXT,
  share_token      TEXT UNIQUE,
  share_permission TEXT CHECK(share_permission IN ('view','edit')),
  version          INTEGER NOT NULL DEFAULT 0,
  is_demo          INTEGER NOT NULL DEFAULT 0,
  created_at       TEXT DEFAULT (datetime('now')),
  updated_at       TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_id);
CREATE INDEX IF NOT EXISTS idx_documents_share ON documents(share_token);

-- Membership table populated implicitly the first time a non-owner authenticated
-- user opens a doc via its share link. Lets the sidebar list shared docs.
CREATE TABLE IF NOT EXISTS document_collaborators (
  document_id   INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  joined_at     TEXT DEFAULT (datetime('now')),
  last_seen_at  TEXT DEFAULT (datetime('now')),
  PRIMARY KEY (document_id, user_id)
);

-- Tasks attached to a document. assignee_email is the collaborator's email
-- (case-insensitive match) or NULL if assigned to @all (assignee_label='all').
CREATE TABLE IF NOT EXISTS document_tasks (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  document_id     INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  creator_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  assignee_email  TEXT,
  assignee_label  TEXT,             -- 'all' / 'unknown' / NULL
  description     TEXT NOT NULL,
  deadline        TEXT,             -- ISO datetime
  completed       INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_tasks_doc ON document_tasks(document_id);
CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON document_tasks(assignee_email);

-- Free-form bug / feedback reports submitted from the bottom-left widget.
-- user_id may be NULL (the widget works for unauthenticated visitors too).
CREATE TABLE IF NOT EXISTS bug_reports (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
  email       TEXT,
  page        TEXT,
  message     TEXT NOT NULL CHECK(length(message) > 0),
  user_agent  TEXT,
  created_at  TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_bug_reports_user ON bug_reports(user_id);

-- Rebuttal practice — references debate_sections (a 一辩立论 row).
CREATE TABLE IF NOT EXISTS rebuttal_sessions (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id           INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  section_id        INTEGER NOT NULL REFERENCES debate_sections(id),
  audio_path        TEXT,
  transcript        TEXT,
  relevance_score   INTEGER,
  argument_score    INTEGER,
  structure_score   INTEGER,
  feedback_json     TEXT,
  duration_seconds  INTEGER,
  created_at        TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_rebuttal_user ON rebuttal_sessions(user_id);
"""


def _migrate(conn) -> None:
    """One-shot best-effort schema migrations. Safe to run repeatedly.

    Handles the rename of `rebuttal_sessions.argument_id` (which used to point
    at the old `arguments` table) to `section_id` (now points at debate_sections).
    Existing rows are cleared because the FK target changed.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(rebuttal_sessions)").fetchall()}
    if cols and "argument_id" in cols and "section_id" not in cols:
        conn.execute("DELETE FROM rebuttal_sessions")
        conn.execute("ALTER TABLE rebuttal_sessions RENAME COLUMN argument_id TO section_id")
    # The old standalone arguments table has been replaced by debate_sections.
    conn.execute("DROP TABLE IF EXISTS arguments")

    # `documents.is_demo` was added later; backfill on existing DBs.
    doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
    if doc_cols and "is_demo" not in doc_cols:
        conn.execute("ALTER TABLE documents ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")
    # Per-word authorship tracking (NULL = untracked, e.g. imported docs).
    if doc_cols and "authorship_json" not in doc_cols:
        conn.execute("ALTER TABLE documents ADD COLUMN authorship_json TEXT")


def _vec_table_sql(dim: int) -> str:
    return f"CREATE VIRTUAL TABLE IF NOT EXISTS debates_vec USING vec0(debate_id INTEGER PRIMARY KEY, embedding FLOAT[{dim}]);"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    return conn


def bootstrap() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.execute(_vec_table_sql(settings.embedding_dim))
        _migrate(conn)
        conn.commit()


@contextmanager
def get_conn():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
