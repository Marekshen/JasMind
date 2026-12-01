import hashlib
import json
import sqlite3
import time
import uuid
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS devices(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), name TEXT NOT NULL,
  token_hash TEXT UNIQUE NOT NULL, created_at REAL NOT NULL, last_seen_at REAL, revoked_at REAL);
CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS notes(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), text TEXT NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, deleted_at REAL,
  source TEXT NOT NULL, content_hash TEXT NOT NULL, server_seq INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS notes_user_seq ON notes(user_id, server_seq);
CREATE TABLE IF NOT EXISTS note_analysis(
  note_id TEXT NOT NULL REFERENCES notes(id), content_hash TEXT NOT NULL, model TEXT NOT NULL,
  prompt_version TEXT NOT NULL, kind TEXT NOT NULL, gist TEXT NOT NULL, entities TEXT NOT NULL,
  mood TEXT, created_at REAL NOT NULL, PRIMARY KEY(note_id, prompt_version));
CREATE TABLE IF NOT EXISTS note_vectors(
  note_id TEXT PRIMARY KEY REFERENCES notes(id), content_hash TEXT NOT NULL, model TEXT NOT NULL,
  dim INTEGER NOT NULL, embedding BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS note_related(
  note_id TEXT NOT NULL, related_id TEXT NOT NULL, score REAL NOT NULL,
  PRIMARY KEY(note_id, related_id));
CREATE TABLE IF NOT EXISTS themes(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), title TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, title_locked INTEGER NOT NULL DEFAULT 0,
  model TEXT, prompt_version TEXT, member_hash TEXT NOT NULL DEFAULT '',
  written_hash TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS theme_members(
  theme_id TEXT NOT NULL REFERENCES themes(id), note_id TEXT NOT NULL REFERENCES notes(id),
  score REAL NOT NULL, assigned_by TEXT NOT NULL, PRIMARY KEY(theme_id, note_id));
CREATE TABLE IF NOT EXISTS theme_links(
  user_id TEXT NOT NULL, from_theme TEXT NOT NULL, to_theme TEXT NOT NULL, relation TEXT NOT NULL,
  note_ids TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(from_theme, to_theme));
CREATE TABLE IF NOT EXISTS insights(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, theme_id TEXT, kind TEXT NOT NULL, text TEXT NOT NULL,
  note_ids TEXT NOT NULL, model TEXT NOT NULL, prompt_version TEXT NOT NULL,
  created_at REAL NOT NULL, dismissed_at REAL);
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, step TEXT,
  started_at REAL NOT NULL, finished_at REAL, notes_processed INTEGER NOT NULL DEFAULT 0,
  themes_changed INTEGER NOT NULL DEFAULT 0, error TEXT, log TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.execute("INSERT OR IGNORE INTO counters(name, value) VALUES('server_seq', 0)")
    conn.commit()


def now() -> float:
    return time.time()


def new_id() -> str:
    return str(uuid.uuid4())


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def next_seq(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "UPDATE counters SET value = value + 1 WHERE name = 'server_seq' RETURNING value"
    ).fetchone()[0]


def get_settings(conn: sqlite3.Connection) -> dict:
    merged = json.loads(json.dumps(config.DEFAULT_SETTINGS))
    for row in conn.execute("SELECT key, value FROM settings"):
        value = json.loads(row["value"])
        if isinstance(merged.get(row["key"]), dict) and isinstance(value, dict):
            merged[row["key"]].update(value)
        else:
            merged[row["key"]] = value
    return merged


def set_setting(conn: sqlite3.Connection, key: str, value) -> None:
    with conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )


def get_or_create_user(conn: sqlite3.Connection, name: str) -> str:
    row = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    user_id = new_id()
    with conn:
        conn.execute("INSERT INTO users(id, name, created_at) VALUES(?, ?, ?)", (user_id, name, now()))
    return user_id
