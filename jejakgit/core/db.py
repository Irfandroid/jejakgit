"""SQLite schema for jejakgit.db — one portable file, no C extensions."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = "3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS commits (
    hash                  TEXT PRIMARY KEY,
    author                TEXT,
    timestamp             TEXT,
    epoch                 INTEGER,
    subject               TEXT,
    body                  TEXT,
    is_merge              INTEGER NOT NULL DEFAULT 0,
    on_first_parent       INTEGER NOT NULL DEFAULT 0,
    insertions            INTEGER NOT NULL DEFAULT 0,
    deletions             INTEGER NOT NULL DEFAULT 0,
    files_changed         INTEGER NOT NULL DEFAULT 0,
    diff_truncated        TEXT,
    enrichment_status     TEXT NOT NULL DEFAULT 'pending',
    intent_category       TEXT,
    architectural_summary TEXT,
    impacted_components   TEXT,
    potential_tradeoffs   TEXT,
    risk_score            INTEGER,
    enrich_model          TEXT,
    enrich_prompt_version TEXT,
    repository_id         TEXT
);
CREATE INDEX IF NOT EXISTS idx_commits_epoch ON commits(epoch);

-- Multi-user access (Tahap A): authorization boundary before retrieval.
CREATE TABLE IF NOT EXISTS users (
    id           TEXT PRIMARY KEY,
    email        TEXT NOT NULL UNIQUE,
    display_name TEXT
);

CREATE TABLE IF NOT EXISTS workspaces (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    owner_user_id TEXT NOT NULL REFERENCES users(id),
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    user_id      TEXT NOT NULL REFERENCES users(id),
    role         TEXT NOT NULL DEFAULT 'developer',
    PRIMARY KEY (workspace_id, user_id)
);

CREATE TABLE IF NOT EXISTS repositories (
    id           TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    provider     TEXT NOT NULL DEFAULT 'github',
    name         TEXT NOT NULL,
    url          TEXT,
    ref_name     TEXT NOT NULL DEFAULT 'main',
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repository_access (
    repository_id TEXT NOT NULL REFERENCES repositories(id),
    user_id       TEXT NOT NULL REFERENCES users(id),
    permission    TEXT NOT NULL DEFAULT 'read',
    PRIMARY KEY (repository_id, user_id)
);

CREATE TABLE IF NOT EXISTS api_keys (
    key_hash   TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commit_parents (
    commit_hash TEXT NOT NULL,
    parent_hash TEXT NOT NULL,
    position    INTEGER NOT NULL,
    PRIMARY KEY (commit_hash, parent_hash)
);

CREATE TABLE IF NOT EXISTS file_changes (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    commit_hash    TEXT NOT NULL REFERENCES commits(hash),
    path           TEXT NOT NULL,
    old_path       TEXT,
    canonical_path TEXT NOT NULL,
    change_type    TEXT NOT NULL DEFAULT 'M',
    insertions     INTEGER NOT NULL DEFAULT 0,
    deletions      INTEGER NOT NULL DEFAULT 0,
    is_noise       INTEGER NOT NULL DEFAULT 0,
    is_docs        INTEGER NOT NULL DEFAULT 0,
    is_binary      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_fc_commit ON file_changes(commit_hash);
CREATE INDEX IF NOT EXISTS idx_fc_canonical ON file_changes(canonical_path);

CREATE TABLE IF NOT EXISTS regrets (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_hash   TEXT NOT NULL,
    fix_hash       TEXT NOT NULL,
    canonical_path TEXT NOT NULL,
    hours_delta    REAL NOT NULL,
    trigger_size   INTEGER NOT NULL,
    reason         TEXT NOT NULL,
    UNIQUE (trigger_hash, fix_hash, canonical_path)
);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after a DB was created (schema v1/v2 -> v3)."""
    have = {r["name"] for r in conn.execute("PRAGMA table_info(commits)")}
    for col in ("enrich_model", "enrich_prompt_version", "repository_id"):
        if col not in have:
            conn.execute(f"ALTER TABLE commits ADD COLUMN {col} TEXT")
    # after ALTER: old DBs had no repository_id when SCHEMA ran
    conn.execute("CREATE INDEX IF NOT EXISTS idx_commits_repo ON commits(repository_id)")


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SCHEMA_VERSION,),
    )
    conn.commit()
    return conn


def connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    """Open an existing DB without creating or writing anything (containers mount it ro)."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default
