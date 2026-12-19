"""Workspace & repository access: API keys, membership, repo grants.

Authorization happens before retrieval: an API key resolves to the set of
repository ids a caller may query, and retrieval filters on that set.
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone

MEMBER_ROLES = {"admin", "maintainer", "developer", "viewer"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def auth_user(conn: sqlite3.Connection, api_key: str) -> dict | None:
    if not api_key:
        return None
    row = conn.execute(
        "SELECT u.id, u.email, u.display_name FROM api_keys k "
        "JOIN users u ON u.id = k.user_id WHERE k.key_hash = ?",
        (hash_key(api_key),)).fetchone()
    return dict(row) if row else None


def allowed_repos(conn: sqlite3.Connection, user_id: str) -> set[str]:
    """Workspace owner sees every repo in their workspace; others need a grant."""
    rows = conn.execute(
        "SELECT r.id FROM repositories r "
        "JOIN workspace_members m ON m.workspace_id = r.workspace_id AND m.user_id = ? "
        "WHERE m.role = 'owner' OR EXISTS ("
        "  SELECT 1 FROM repository_access a "
        "  WHERE a.repository_id = r.id AND a.user_id = ?)",
        (user_id, user_id)).fetchall()
    return {r["id"] for r in rows}


def issue_key(conn: sqlite3.Connection, user_id: str) -> str:
    """Return the only copy of a new API key; only its SHA-256 is stored."""
    key = "jg_" + secrets.token_urlsafe(24)
    conn.execute("INSERT INTO api_keys(key_hash, user_id, created_at) VALUES(?,?,?)",
                 (hash_key(key), user_id, _now()))
    return key


def _get_or_create_user(conn: sqlite3.Connection, email: str,
                        display_name: str | None = None) -> str:
    row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if row:
        return row["id"]
    uid = _new_id("usr")
    conn.execute("INSERT INTO users(id, email, display_name) VALUES(?,?,?)",
                 (uid, email, display_name or email.split("@")[0]))
    return uid


def setup_workspace(conn: sqlite3.Connection, *, workspace_name: str, owner_email: str,
                    repo_name: str, repo_url: str = "", ref_name: str = "main",
                    assign_orphan_commits: bool = True) -> dict:
    """Create owner, workspace, repository and first API key in one transaction."""
    owner_id = _get_or_create_user(conn, owner_email)
    ws_id = _new_id("ws")
    repo_id = _new_id("repo")
    conn.execute("INSERT INTO workspaces(id, name, owner_user_id, created_at) VALUES(?,?,?,?)",
                 (ws_id, workspace_name, owner_id, _now()))
    conn.execute("INSERT INTO workspace_members(workspace_id, user_id, role) "
                 "VALUES(?,?, 'owner')", (ws_id, owner_id))
    conn.execute(
        "INSERT INTO repositories(id, workspace_id, provider, name, url, ref_name, created_at) "
        "VALUES(?,?, 'github', ?,?,?,?)",
        (repo_id, ws_id, repo_name, repo_url, ref_name, _now()))
    assigned = 0
    if assign_orphan_commits:
        cur = conn.execute(
            "UPDATE commits SET repository_id = ? WHERE repository_id IS NULL", (repo_id,))
        assigned = cur.rowcount
    api_key = issue_key(conn, owner_id)
    conn.commit()
    return {"workspace_id": ws_id, "repository_id": repo_id, "user_id": owner_id,
            "api_key": api_key, "commits_assigned": assigned}


def invite_member(conn: sqlite3.Connection, *, workspace_id: str, email: str,
                  role: str = "developer", repo_ids: list[str] | tuple[str, ...] = (),
                  display_name: str | None = None) -> dict:
    if role not in MEMBER_ROLES:
        raise ValueError(f"role tidak dikenal: {role} (pilih {sorted(MEMBER_ROLES)})")
    ws = conn.execute("SELECT id FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
    if ws is None:
        raise ValueError(f"workspace tidak ditemukan: {workspace_id}")
    user_id = _get_or_create_user(conn, email, display_name)
    conn.execute(
        "INSERT INTO workspace_members(workspace_id, user_id, role) VALUES(?,?,?) "
        "ON CONFLICT(workspace_id, user_id) DO UPDATE SET role = excluded.role",
        (workspace_id, user_id, role))
    for repo_id in repo_ids:
        row = conn.execute("SELECT workspace_id FROM repositories WHERE id = ?",
                           (repo_id,)).fetchone()
        if row is None or row["workspace_id"] != workspace_id:
            raise ValueError(f"repository {repo_id} bukan milik workspace {workspace_id}")
        conn.execute(
            "INSERT OR IGNORE INTO repository_access(repository_id, user_id, permission) "
            "VALUES(?,?, 'read')", (repo_id, user_id))
    api_key = issue_key(conn, user_id)
    conn.commit()
    return {"user_id": user_id, "workspace_id": workspace_id, "role": role,
            "repo_ids": list(repo_ids), "api_key": api_key}
