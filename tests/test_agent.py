"""RAG tests: BM25 ranking, citation guard, grounded answer, repo scope. No network."""
import tempfile
import unittest
from pathlib import Path

from jejakgit.agent.reasoning import answer_question
from jejakgit.agent.retrieval import (cochange, commit_detail, file_timeline,
                                      search_commits)
from jejakgit.agent.validator import validate
from jejakgit.core.access import setup_workspace
from jejakgit.core.db import connect

AUTH, DOCS, TIMEOUT = "a" * 40, "b" * 40, "c" * 40


def seed(db: Path) -> str:
    conn = connect(db)
    rows = [
        (AUTH, "feat: add auth token refresh", "Menambah refresh token di middleware auth.", 1),
        (DOCS, "docs: update readme", "Memperbarui dokumentasi instalasi.", 2),
        (TIMEOUT, "fix: timeout handling", "Memperbaiki timeout pada adapter HTTP.", 3),
    ]
    for h, subject, summary, n in rows:
        conn.execute(
            "INSERT INTO commits(hash, author, timestamp, epoch, subject, body, "
            "architectural_summary, intent_category, enrichment_status) "
            "VALUES(?,?,?,?,?,?,?,?, 'enriched')",
            (h, "Test", f"2026-01-0{n}T10:00:00+07:00", n * 86400, subject, "",
             summary, "feature" if n == 1 else "bugfix"))
    for h, path in [(AUTH, "auth.py"), (DOCS, "README.md"), (TIMEOUT, "http.py")]:
        conn.execute(
            "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
            "VALUES(?,?,?,?,?)", (h, path, path, 20, 2))
    conn.commit()
    info = setup_workspace(conn, workspace_name="Test", owner_email="t@test",
                           repo_name="repo", ref_name="main")
    conn.close()
    return info["repository_id"]


class TestAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "jejakgit.db"
        self.repo = seed(self.db)
        self.conn = connect(self.db)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_bm25_ranks_auth_first(self):
        hits = search_commits(self.conn, "refresh token auth", k=3,
                              repository_ids={self.repo})
        self.assertEqual(hits[0]["hash"], AUTH)
        self.assertGreater(hits[0]["score"], 0)

    def test_repo_scope_denies_unscoped_or_other_repo(self):
        self.assertEqual(search_commits(self.conn, "refresh token auth",
                                        repository_ids=set()), [])
        self.assertEqual(search_commits(self.conn, "refresh token auth",
                                        repository_ids={"repo_lain"}), [])
        self.assertIsNone(commit_detail(self.conn, AUTH[:7], repository_ids={"repo_lain"}))
        self.assertEqual(file_timeline(self.conn, "auth.py",
                                       repository_ids={"repo_lain"}), [])
        self.assertEqual(cochange(self.conn, "auth.py",
                                  repository_ids={"repo_lain"}), [])

    def test_validator_accepts_prefix_and_rejects_unknown(self):
        out = validate("Auth [aaaaaaa], docs [fffffff]", {AUTH, DOCS})
        self.assertEqual(out["citations"], ["aaaaaaa"])
        self.assertIn("[aaaaaaa]", out["answer"])
        self.assertIn("(sitasi tidak valid)", out["answer"])
        self.assertEqual(out["invalid"], ["fffffff"])

    def test_answer_is_grounded_and_strips_fake_hash(self):
        seen = {}

        def fake(prompt):
            seen["prompt"] = prompt
            return "Refresh token ditambahkan [aaaaaaa], bukan [deadbee]."

        out = answer_question(self.conn, "kenapa auth dirombak", transport=fake,
                              repository_ids={self.repo}, repository_id=self.repo)
        self.assertIn(AUTH[:7], seen["prompt"])
        self.assertEqual(out["citations"], ["aaaaaaa"])
        self.assertEqual(out["invalid"], ["deadbee"])
        self.assertNotIn("deadbee", out["answer"])
        self.assertEqual(out["snapshot"]["repository_id"], self.repo)
        self.assertEqual(out["snapshot"]["ref"], "main")
        self.assertEqual(out["snapshot"]["commit_sha"], TIMEOUT)

    def test_llm_failure_falls_back_to_extractive_citations(self):
        def down(prompt):
            raise RuntimeError("endpoint 400")

        out = answer_question(self.conn, "refresh token auth", transport=down,
                              repository_ids={self.repo}, repository_id=self.repo)
        self.assertIn("ekstraktif", out["answer"])
        self.assertEqual(out["invalid"], [])
        self.assertTrue(out["citations"])
        self.assertTrue(set(out["citations"]) <= {s["hash"][:7] for s in out["sources"]})
        self.assertIn("400", out["degraded"])

    def test_no_evidence_skips_llm(self):
        def boom(prompt):
            raise AssertionError("LLM should not be called")

        out = answer_question(self.conn, "kubernetes ingress mesh", transport=boom,
                              repository_ids={self.repo}, repository_id=self.repo)
        self.assertIn("Tidak ditemukan", out["answer"])
        self.assertEqual(out["sources"], [])
        self.assertEqual(out["snapshot"]["repository_id"], self.repo)

    def test_scope_blocks_llm_for_other_repo(self):
        def boom(prompt):
            raise AssertionError("LLM should not be called")

        out = answer_question(self.conn, "refresh token auth", transport=boom,
                              repository_ids={"repo_lain"}, repository_id="repo_lain")
        self.assertIn("Tidak ditemukan", out["answer"])
        self.assertEqual(out["sources"], [])

    def test_tools(self):
        timeline = file_timeline(self.conn, "auth.py", repository_ids={self.repo})
        self.assertEqual([r["hash"] for r in timeline], [AUTH])
        detail = commit_detail(self.conn, AUTH[:7], repository_ids={self.repo})
        self.assertEqual(detail["hash"], AUTH)


if __name__ == "__main__":
    unittest.main()
