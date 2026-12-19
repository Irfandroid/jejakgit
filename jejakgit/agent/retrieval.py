"""From-scratch retrieval over jejakgit.db: BM25, no dependencies, no embeddings.

Documents are commits; terms come from subject, body, LLM summary, impacted
components and changed file paths. Good enough for demo-scale repos, and the
ranking is deterministic and auditable.
"""
from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter

TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")
STOP = {"the", "and", "for", "with", "this", "that", "from", "into", "yang", "dan",
        "di", "ke", "dari", "untuk", "dengan", "pada", "ini", "itu", "adalah",
        "add", "update", "fix", "change", "changes"}


def tokens(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall((text or "").lower()) if t not in STOP]


def _scope(repository_ids, column: str = "c.repository_id") -> tuple[str, list[str]]:
    """SQL fragment for repository scope. None = local admin (unscoped); empty = deny all."""
    if repository_ids is None:
        return "", []
    ids = sorted(set(repository_ids))
    if not ids:
        return " AND 0", []
    return f" AND {column} IN ({','.join('?' * len(ids))})", ids


def _docs(conn: sqlite3.Connection, repository_ids) -> list[dict]:
    scope, params = _scope(repository_ids)
    rows = conn.execute(
        "SELECT c.hash, c.subject, c.body, c.timestamp, c.intent_category, "
        "c.architectural_summary, c.impacted_components, "
        "GROUP_CONCAT(DISTINCT f.canonical_path) AS paths "
        "FROM commits c LEFT JOIN file_changes f ON f.commit_hash = c.hash "
        f"WHERE 1=1{scope} "
        "GROUP BY c.hash ORDER BY c.epoch", params).fetchall()
    return [dict(r) for r in rows]


class BM25:
    def __init__(self, docs: list[dict], k1: float = 1.5, b: float = 0.75):
        self.docs = docs
        self.k1, self.b = k1, b
        self.terms = [tokens(" ".join(str(d.get(k) or "") for k in (
            "subject", "body", "architectural_summary", "impacted_components", "paths")))
            for d in docs]
        self.avgdl = sum(len(t) for t in self.terms) / max(len(self.terms), 1)
        df = Counter()
        for terms in self.terms:
            df.update(set(terms))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 6) -> list[tuple[dict, float]]:
        q = tokens(query)
        if not q:
            return []
        scored = []
        for doc, terms in zip(self.docs, self.terms):
            tf = Counter(terms)
            dl = len(terms) or 1
            score = 0.0
            for t in q:
                if t not in tf:
                    continue
                f = tf[t]
                score += self.idf.get(t, 0.0) * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            if score > 0:
                scored.append((doc, score))
        scored.sort(key=lambda x: (-x[1], -int(x[0].get("timestamp", "")[:4] or 0)))
        return scored[:k]


def search_commits(conn: sqlite3.Connection, query: str, k: int = 6,
                   repository_ids=()) -> list[dict]:
    """repository_ids defaults to empty = no access. None = unscoped local CLI."""
    docs = _docs(conn, repository_ids)
    hits = BM25(docs).search(query, k) if docs else []
    out = []
    for doc, score in hits:
        out.append({
            "hash": doc["hash"], "subject": doc["subject"], "timestamp": doc["timestamp"],
            "intent": doc["intent_category"], "summary": doc["architectural_summary"],
            "components": doc["impacted_components"], "paths": doc["paths"], "score": round(score, 3),
        })
    return out


def file_timeline(conn: sqlite3.Connection, path: str, limit: int = 10,
                  repository_ids=()) -> list[dict]:
    scope, params = _scope(repository_ids)
    rows = conn.execute(
        "SELECT c.hash, c.timestamp, c.subject, f.canonical_path, f.change_type "
        "FROM file_changes f JOIN commits c ON c.hash = f.commit_hash "
        f"WHERE (f.canonical_path = ? OR f.path = ?){scope} "
        "ORDER BY c.epoch LIMIT ?",
        [path, path, *params, limit]).fetchall()
    return [dict(r) for r in rows]


def cochange(conn: sqlite3.Connection, path: str, limit: int = 8,
             repository_ids=()) -> list[dict]:
    """Files that changed in the same commits as `path`: structural signal, no LLM."""
    scope, params = _scope(repository_ids)
    rows = conn.execute(
        "SELECT b.canonical_path AS path, COUNT(DISTINCT a.commit_hash) AS together, "
        "MAX(c.epoch) AS last_epoch "
        "FROM file_changes a "
        "JOIN file_changes b ON b.commit_hash = a.commit_hash "
        "  AND b.canonical_path != a.canonical_path "
        "JOIN commits c ON c.hash = a.commit_hash "
        "WHERE (a.canonical_path = ? OR a.path = ?) "
        f"  AND b.is_noise = 0 AND b.is_docs = 0{scope} "
        "GROUP BY b.canonical_path ORDER BY together DESC, last_epoch DESC LIMIT ?",
        [path, path, *params, limit]).fetchall()
    return [dict(r) for r in rows]


def commit_detail(conn: sqlite3.Connection, prefix: str, repository_ids=()) -> dict | None:
    scope, params = _scope(repository_ids)
    row = conn.execute(
        f"SELECT * FROM commits c WHERE c.hash LIKE ?{scope} LIMIT 1",
        [prefix + "%", *params]).fetchone()
    if row is None:
        return None
    doc = dict(row)
    doc["files"] = [dict(r) for r in conn.execute(
        "SELECT path, canonical_path, change_type, insertions, deletions "
        "FROM file_changes WHERE commit_hash = ?", (row["hash"],))]
    return doc


def repo_snapshot(conn: sqlite3.Connection, repository_id: str) -> dict | None:
    """Ref + immutable commit SHA of the newest indexed commit for this repo."""
    row = conn.execute(
        "SELECT r.id AS repository_id, r.ref_name AS ref, "
        "(SELECT hash FROM commits WHERE repository_id = r.id "
        " ORDER BY epoch DESC LIMIT 1) AS commit_sha "
        "FROM repositories r WHERE r.id = ?", (repository_id,)).fetchone()
    return dict(row) if row else None
