"""M1 acceptance tests against a synthetic repo (no network, stdlib only)."""
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from jejakgit.core.db import connect
from jejakgit.ingestion.git_extractor import _expand_numstat_path, index_repo


def git(repo: Path, *args: str, date: str | None = None) -> str:
    env = dict(os.environ)
    env.update(GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="t@example.com")
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                         text=True, env=env, check=True)
    return out.stdout.strip()


def commit(repo: Path, msg: str, date: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg, date=date)
    return git(repo, "rev-parse", "HEAD")


def write(repo: Path, name: str, lines: list[str]) -> None:
    p = repo / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestM1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = Path(cls.tmp.name) / "repo"
        cls.repo.mkdir()
        git(cls.repo, "init", "-q", "-b", "main")
        d = "2026-01-01T10:00:00+07:00"
        write(cls.repo, "app.py", [f"line {i}" for i in range(60)])
        cls.c1 = commit(cls.repo, "feat: add app", d)

        write(cls.repo, "README.md", [f"docs {i}" for i in range(10)])
        write(cls.repo, "package-lock.json", [f"lock {i}" for i in range(20)])
        cls.c2 = commit(cls.repo, "docs: readme and lock", "2026-01-01T11:00:00+07:00")

        git(cls.repo, "mv", "app.py", "core.py")
        cls.c3 = commit(cls.repo, "refactor: rename app to core", "2026-01-01T12:00:00+07:00")

        write(cls.repo, "core.py", [f"line {i}" if i else "FIXED line 0" for i in range(60)])
        cls.c4 = commit(cls.repo, "fix bug in core", "2026-01-01T13:00:00+07:00")

        write(cls.repo, "core.py", [f"line {i}" if i else "FIXED line 0 # tweak" for i in range(60)])
        cls.c5 = commit(cls.repo, "tweak comment", "2026-01-01T14:00:00+07:00")

        git(cls.repo, "checkout", "-q", "-b", "feature")
        write(cls.repo, "util.py", [f"util {i}" for i in range(10)])
        cls.c_branch = commit(cls.repo, "feat: branch work", "2026-01-01T15:00:00+07:00")

        git(cls.repo, "checkout", "-q", "main")
        write(cls.repo, "main.py", [f"main {i}" for i in range(10)])
        cls.c_main = commit(cls.repo, "feat: main work", "2026-01-01T16:00:00+07:00")

        git(cls.repo, "merge", "-q", "--no-ff", "feature", "-m", "Merge branch 'feature'",
            date="2026-01-01T17:00:00+07:00")
        cls.c_merge = git(cls.repo, "rev-parse", "HEAD")

        cls.db = Path(cls.tmp.name) / "jejakgit.db"
        cls.summary = index_repo(cls.repo, cls.db)
        cls.conn = connect(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def test_counts_and_idempotency(self):
        self.assertEqual(self.summary["total_commits"], 8)
        again = index_repo(self.repo, self.db)
        self.assertEqual(again["inserted"], 0)
        self.assertEqual(again["total_commits"], 8)

    def test_rename_canonical_lineage(self):
        row = self.conn.execute(
            "SELECT path, old_path, canonical_path, change_type FROM file_changes "
            "WHERE commit_hash = ? AND change_type = 'R'", (self.c3,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual((row["old_path"], row["path"], row["canonical_path"]),
                         ("app.py", "core.py", "app.py"))
        hotfix = self.conn.execute(
            "SELECT canonical_path FROM file_changes WHERE commit_hash = ?",
            (self.c4,)).fetchone()
        self.assertEqual(hotfix["canonical_path"], "app.py")

    def test_noise_and_docs_flags(self):
        lock = self.conn.execute(
            "SELECT is_noise FROM file_changes WHERE commit_hash = ? AND path = 'package-lock.json'",
            (self.c2,)).fetchone()
        readme = self.conn.execute(
            "SELECT is_docs, is_noise FROM file_changes WHERE commit_hash = ? AND path = 'README.md'",
            (self.c2,)).fetchone()
        self.assertEqual(lock["is_noise"], 1)
        self.assertEqual((readme["is_docs"], readme["is_noise"]), (1, 0))

    def test_enrichment_prefilter(self):
        status = {r["hash"]: r["enrichment_status"] for r in
                  self.conn.execute("SELECT hash, enrichment_status FROM commits")}
        self.assertEqual(status[self.c1], "pending")     # substantial feature
        self.assertEqual(status[self.c2], "skipped")     # docs/lock only
        self.assertEqual(status[self.c5], "skipped")     # <5 lines changed
        self.assertEqual(status[self.c_merge], "skipped")

    def test_dag_and_first_parent(self):
        parents = self.conn.execute(
            "SELECT COUNT(*) n FROM commit_parents WHERE commit_hash = ?",
            (self.c_merge,)).fetchone()["n"]
        self.assertEqual(parents, 2)
        chain = {r["hash"]: r["on_first_parent"] for r in
                 self.conn.execute("SELECT hash, on_first_parent FROM commits")}
        self.assertEqual(chain[self.c_branch], 0)
        self.assertEqual(chain[self.c_main], 1)
        self.assertEqual(chain[self.c_merge], 1)

    def test_regret_detector(self):
        rows = self.conn.execute(
            "SELECT trigger_hash, fix_hash, canonical_path, hours_delta FROM regrets").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["trigger_hash"], self.c1)
        self.assertEqual(rows[0]["fix_hash"], self.c4)
        self.assertEqual(rows[0]["canonical_path"], "app.py")
        self.assertEqual(rows[0]["hours_delta"], 3.0)


class TestNumstatPath(unittest.TestCase):
    def test_expand(self):
        self.assertEqual(_expand_numstat_path("src/{old => new}/x.py"),
                         ("src/old/x.py", "src/new/x.py"))
        self.assertEqual(_expand_numstat_path("a.py => b.py"), ("a.py", "b.py"))
        self.assertEqual(_expand_numstat_path("plain.py"), (None, "plain.py"))


if __name__ == "__main__":
    unittest.main()
