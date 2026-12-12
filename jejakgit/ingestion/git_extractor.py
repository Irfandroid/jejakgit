"""Git ingestion via the git CLI (PRD F-01).

One batch call for metadata + one `git show -M` per new commit.
Idempotent: commits already in the DB are skipped, so a killed Colab
run resumes by simply re-running `index`. Per-commit transactions.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..core.db import connect, set_meta
from .noise import is_docs_path, is_noise_path
from .regret_engine import detect_regrets

DIFF_CHAR_LIMIT = 3000
_NUMSTAT_RE = re.compile(r"^(-|\d+)\t(-|\d+)\t(.+)$")
_BRACE_RENAME_RE = re.compile(r"^(.*)\{(.+) => (.+)\}(.*)$")
_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.*) b/(.*)$")


def _git(repo: Path, *args: str) -> str:
    # shortcut: full diff read into memory; fine for demo-scale repos (<2k commits)
    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return out.stdout


def _expand_numstat_path(raw: str) -> tuple[str | None, str]:
    """'src/{old => new}/x.py' or 'old.py => new.py' -> (old, new)."""
    if " => " not in raw:
        return None, raw
    m = _BRACE_RENAME_RE.match(raw)
    if m:
        prefix, old, new, suffix = m.groups()
        return prefix + old + suffix, prefix + new + suffix
    old, new = raw.split(" => ", 1)
    return old, new


def _parse_show(text: str) -> tuple[list[dict], list[dict], str]:
    """Split `git show --numstat -p` output into numstat rows, diff headers, diff text."""
    numstats: list[dict] = []
    diffs: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        m = _NUMSTAT_RE.match(line)
        if m and current is None:
            numstats.append({"ins": m.group(1), "del": m.group(2), "raw": m.group(3)})
            continue
        h = _DIFF_HEADER_RE.match(line)
        if h:
            current = {"a_path": h.group(1), "b_path": h.group(2), "type": "M",
                       "rename_from": None, "rename_to": None, "binary": False}
            diffs.append(current)
            continue
        if current is not None:
            if line.startswith("new file mode"):
                current["type"] = "A"
            elif line.startswith("deleted file mode"):
                current["type"] = "D"
            elif line.startswith("rename from "):
                current["type"] = "R"
                current["rename_from"] = line[len("rename from "):]
            elif line.startswith("rename to "):
                current["rename_to"] = line[len("rename to "):]
            elif line.startswith("Binary files"):
                current["binary"] = True
    idx = text.find("diff --git")
    return numstats, diffs, text[idx:] if idx >= 0 else ""


def _load_canonical_map(conn) -> dict[str, str]:
    rows = conn.execute(
        "SELECT fc.old_path, fc.path, fc.canonical_path FROM file_changes fc "
        "JOIN commits c ON c.hash = fc.commit_hash "
        "WHERE fc.old_path IS NOT NULL ORDER BY c.epoch, fc.id"
    ).fetchall()
    mapping: dict[str, str] = {}
    for r in rows:
        mapping[r["old_path"]] = r["canonical_path"]
        mapping[r["path"]] = r["canonical_path"]
    return mapping


def _first_parent_chain(parents: dict[str, list[str]], head: str | None) -> set[str]:
    chain: set[str] = set()
    cur = head
    while cur and cur in parents and cur not in chain:
        chain.add(cur)
        ps = parents[cur]
        cur = ps[0] if ps else None
    return chain


def _enrichment_status(is_merge: bool, changed_lines: int, rows: list[dict]) -> str:
    """PRD prefilter: merge / tiny / noise-docs-only commits never reach the LLM."""
    if is_merge or changed_lines < 5:
        return "skipped"
    if rows and all(r["is_noise"] or r["is_docs"] for r in rows):
        return "skipped"
    return "pending"


def index_repo(repo_path: str | Path, db_path: str | Path,
               max_commits: int | None = None) -> dict:
    repo = Path(repo_path).resolve()
    try:
        _git(repo, "rev-parse", "--git-dir")
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        raise ValueError(f"not a git repository: {repo}") from e

    fmt = "%H%x1f%P%x1f%an%x1f%aI%x1f%at%x1f%s%x1f%b%x1e"
    args = ["log", "--topo-order", "--reverse", f"--format={fmt}"]
    if max_commits:
        args.append(f"-n{max_commits}")
    args.append("HEAD")
    records = []
    for chunk in _git(repo, *args).split("\x1e"):
        chunk = chunk.strip("\n")
        if not chunk.strip():
            continue
        parts = chunk.split("\x1f", 6)
        if len(parts) < 7:
            continue
        h, parents_s, author, ts, epoch, subject, body = parts
        records.append({
            "hash": h, "parents": parents_s.split() if parents_s else [],
            "author": author, "timestamp": ts, "epoch": int(epoch),
            "subject": subject.strip(), "body": body.strip(),
        })
    if not records:
        raise ValueError(f"no commits found in {repo}")

    parents_map = {r["hash"]: r["parents"] for r in records}
    chain = _first_parent_chain(parents_map, records[-1]["hash"])

    conn = connect(db_path)
    existing = {r["hash"] for r in conn.execute("SELECT hash FROM commits")}
    canonical = _load_canonical_map(conn)
    inserted = skipped = 0

    for rec in records:
        h = rec["hash"]
        if h in existing:
            skipped += 1
            continue
        is_merge = len(rec["parents"]) > 1
        numstats, diffs, diff_text = _parse_show(
            _git(repo, "show", "-M", "--pretty=format:", "--numstat", "-p", h)
        )

        rows: list[dict] = []
        for idx, ns in enumerate(numstats):
            d = diffs[idx] if idx < len(diffs) else {}
            num_old, num_new = _expand_numstat_path(ns["raw"])
            binary = ns["ins"] == "-" or bool(d.get("binary"))
            ins = 0 if ns["ins"] == "-" else int(ns["ins"])
            dele = 0 if ns["del"] == "-" else int(ns["del"])

            old_path = d.get("rename_from") or num_old
            if d.get("type") == "R":
                path = d.get("rename_to") or num_new
                canon = canonical.get(old_path, old_path) if old_path else path
                canonical[path] = canon
                if old_path:
                    canonical[old_path] = canon
            elif d.get("type") == "D":
                path = old_path or d.get("a_path") or num_new
                canon = canonical.get(path, path)
            else:
                path = d.get("b_path") or num_new
                canon = canonical.get(path, path)
                canonical[path] = canon

            rows.append({
                "path": path, "old_path": old_path if d.get("type") == "R" else None,
                "canonical_path": canon, "change_type": d.get("type", "M"),
                "insertions": ins, "deletions": dele,
                "is_noise": int(binary or is_noise_path(path) or (is_noise_path(old_path) if old_path else False)),
                "is_docs": int(is_docs_path(path)),
                "is_binary": int(binary),
            })

        total_ins = sum(r["insertions"] for r in rows)
        total_del = sum(r["deletions"] for r in rows)
        status = _enrichment_status(is_merge, total_ins + total_del, rows)

        conn.execute(
            "INSERT INTO commits(hash, author, timestamp, epoch, subject, body, is_merge, "
            "on_first_parent, insertions, deletions, files_changed, diff_truncated, enrichment_status) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (h, rec["author"], rec["timestamp"], rec["epoch"], rec["subject"], rec["body"],
             int(is_merge), int(h in chain), total_ins, total_del, len(rows),
             "" if is_merge else diff_text[:DIFF_CHAR_LIMIT], status),
        )
        for pos, p in enumerate(rec["parents"]):
            conn.execute(
                "INSERT OR IGNORE INTO commit_parents(commit_hash, parent_hash, position) VALUES(?,?,?)",
                (h, p, pos),
            )
        conn.executemany(
            "INSERT INTO file_changes(commit_hash, path, old_path, canonical_path, change_type, "
            "insertions, deletions, is_noise, is_docs, is_binary) VALUES(?,?,?,?,?,?,?,?,?,?)",
            [(h, r["path"], r["old_path"], r["canonical_path"], r["change_type"],
              r["insertions"], r["deletions"], r["is_noise"], r["is_docs"], r["is_binary"]) for r in rows],
        )
        set_meta(conn, "last_indexed_hash", h)
        set_meta(conn, "last_indexed_at", rec["timestamp"])
        set_meta(conn, "head_hash", records[-1]["hash"])
        set_meta(conn, "repo_path", str(repo))
        conn.commit()
        inserted += 1

    # Chain membership can change when HEAD moves (new commits indexed later).
    conn.execute("UPDATE commits SET on_first_parent = 0")
    conn.executemany("UPDATE commits SET on_first_parent = 1 WHERE hash = ?", [(h,) for h in chain])
    conn.commit()

    regret_count = detect_regrets(conn)
    conn.commit()

    total = conn.execute("SELECT COUNT(*) AS n FROM commits").fetchone()["n"]
    conn.close()
    return {
        "repo": str(repo), "db": str(db_path), "total_commits": total,
        "inserted": inserted, "skipped_existing": skipped,
        "regrets": regret_count,
        "watermark_hash": records[-1]["hash"],
    }
