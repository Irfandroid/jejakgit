"""Regret Detector (PRD F-04): deterministic, zero LLM tokens.

A substantial commit on the first-parent chain followed within 48h by a
fix-keyword commit touching the same canonical file. Per (fix, file) only
the nearest preceding trigger counts — avoids tagging every big commit
before a hotfix.
"""
from __future__ import annotations

import re
import sqlite3

from .noise import is_docs_path, is_test_path

FIX_RE = re.compile(r"\b(fix|hotfix|revert|patch|bug)\b", re.I)
TRIVIAL_FIX_RE = re.compile(r"fix\s+(typo|lint|format)|\b(lint|format)\b", re.I)
WINDOW_SECONDS = 48 * 3600
MIN_TRIGGER_LINES = 50
MIN_TRIGGER_FILES = 3


def detect_regrets(conn: sqlite3.Connection) -> int:
    """Recompute the regrets table from current DB contents. Returns row count."""
    conn.execute("DELETE FROM regrets")

    commits = conn.execute(
        "SELECT hash, epoch, subject, is_merge FROM commits "
        "WHERE on_first_parent = 1 ORDER BY epoch, hash"
    ).fetchall()
    by_hash = {c["hash"]: c for c in commits}

    files_of: dict[str, list[sqlite3.Row]] = {}
    for r in conn.execute(
        "SELECT fc.commit_hash, fc.path, fc.canonical_path, fc.insertions, fc.deletions, "
        "fc.is_noise, fc.is_docs FROM file_changes fc "
        "JOIN commits c ON c.hash = fc.commit_hash WHERE c.on_first_parent = 1"
    ):
        files_of.setdefault(r["commit_hash"], []).append(r)

    def trigger_stats(h: str) -> tuple[int, int, set[str]]:
        rows = files_of.get(h, [])
        live = [r for r in rows if not r["is_noise"] and not r["is_docs"]]
        return (sum(r["insertions"] + r["deletions"] for r in live),
                len(live), {r["canonical_path"] for r in live})

    triggers: list[tuple[int, str, int, set[str]]] = []  # epoch, hash, size, files
    for c in commits:
        if c["is_merge"]:
            continue
        size, nfiles, canons = trigger_stats(c["hash"])
        if (size >= MIN_TRIGGER_LINES or nfiles >= MIN_TRIGGER_FILES) and canons:
            triggers.append((c["epoch"], c["hash"], size, canons))

    inserted = 0
    for c in commits:
        msg = c["subject"]
        if c["is_merge"] or not FIX_RE.search(msg):
            continue
        rows = files_of.get(c["hash"], [])
        if TRIVIAL_FIX_RE.search(msg) and rows and all(
            is_docs_path(r["path"]) or is_test_path(r["path"]) for r in rows
        ):
            continue
        for canon in {r["canonical_path"] for r in rows if not r["is_noise"]}:
            best: tuple[int, str, int] | None = None
            for t_epoch, t_hash, t_size, t_files in triggers:
                if t_hash == c["hash"] or canon not in t_files:
                    continue
                delta = c["epoch"] - t_epoch
                if 0 < delta <= WINDOW_SECONDS and (best is None or t_epoch > best[0]):
                    best = (t_epoch, t_hash, t_size)
            if best is None:
                continue
            hours = round((c["epoch"] - best[0]) / 3600, 2)
            reason = (f"fix '{c['hash'][:7]}' touched {canon} {hours}h after "
                      f"substantial commit '{best[1][:7]}' ({best[2]} lines)")
            conn.execute(
                "INSERT OR IGNORE INTO regrets(trigger_hash, fix_hash, canonical_path, "
                "hours_delta, trigger_size, reason) VALUES(?,?,?,?,?,?)",
                (best[1], c["hash"], canon, hours, best[2], reason),
            )
            inserted += 1
    return inserted
