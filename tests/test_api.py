"""API tests: scoped retrieval, auth, snapshot, co-change. Temp DB, fake LLM."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from jejakgit.api.app import create_app
from jejakgit.core.access import invite_member, setup_workspace
from jejakgit.core.db import connect

AUTH = "a" * 40
OTHER = "d" * 40


def _commit(conn, h, subject, summary, epoch):
    conn.execute(
        "INSERT INTO commits(hash, author, timestamp, epoch, subject, body, "
        "architectural_summary, intent_category, enrichment_status) "
        "VALUES(?,?,?,?,?,?,?,?, 'enriched')",
        (h, "Test", "2026-01-01T10:00:00+07:00", epoch, subject, "", summary, "feature"))


def seed(db: Path) -> dict:
    conn = connect(db)
    _commit(conn, AUTH, "feat: add auth token refresh", "Menambah refresh token.", 1767236400)
    conn.execute(
        "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
        "VALUES(?,?,?,?,?)", (AUTH, "auth.py", "auth.py", 30, 2))
    conn.commit()
    info = setup_workspace(conn, workspace_name="Demo", owner_email="owner@test",
                           repo_name="repo-a", ref_name="main")
    conn.close()
    return info


class TestApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "jejakgit.db"
        self.info = seed(self.db)
        self.repo = self.info["repository_id"]
        self.headers = {"X-API-Key": self.info["api_key"]}
        app = create_app(self.db, transport=lambda prompt: "Auth ditambah [aaaaaaa].")
        self.client = TestClient(app)

    def tearDown(self):
        self.tmp.cleanup()

    def test_health_and_stats(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        s = self.client.get("/stats", headers=self.headers).json()
        self.assertEqual((s["commits"], s["files"], s["regrets"]), (1, 1, 0))
        self.assertEqual(s["enrichment"]["enriched"], 1)

    def test_data_endpoints_require_valid_key(self):
        for path in ("/stats", "/regrets", "/timeline", "/cochange?path=auth.py"):
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(
                self.client.get(path, headers={"X-API-Key": "salah"}).status_code, 401)
        self.assertEqual(
            self.client.post("/ask", json={"question": "auth token"}).status_code, 401)

    def test_ask_grounded_with_snapshot(self):
        r = self.client.post("/ask", json={"question": "kenapa auth ditambah", "k": 3},
                             headers=self.headers)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["citations"], ["aaaaaaa"])
        self.assertEqual(len(body["sources"]), 1)
        self.assertEqual(body["snapshot"], {"repository_id": self.repo, "ref": "main",
                                            "commit_sha": AUTH})

    def test_ask_rejects_bad_payload(self):
        r = self.client.post("/ask", json={"question": "x"}, headers=self.headers)
        self.assertEqual(r.status_code, 422)

    def test_timeline(self):
        body = self.client.get("/timeline", headers=self.headers).json()
        self.assertEqual(body["months"][0]["month"], "2026-01")
        self.assertEqual(body["months"][0]["commits"], 1)

    def test_cochange_lists_partner_files(self):
        conn = connect(self.db)
        _commit(conn, "b" * 40, "fix: token race", "Memperbaiki race token.", 1767322800)
        conn.execute("UPDATE commits SET repository_id = ? WHERE hash = ?",
                     (self.repo, "b" * 40))
        for h in (AUTH, "b" * 40):
            conn.execute(
                "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
                "VALUES(?,?,?,?,?)", (h, "token.py", "token.py", 10, 1))
        conn.execute(
            "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
            "VALUES(?,?,?,?,?)", ("b" * 40, "auth.py", "auth.py", 3, 1))
        conn.commit()
        conn.close()
        rows = self.client.get("/cochange", params={"path": "auth.py"},
                               headers=self.headers).json()["cochanged"]
        self.assertEqual([(r["path"], r["together"]) for r in rows], [("token.py", 2)])

    def test_other_workspace_cannot_read_evidence(self):
        conn = connect(self.db)
        _commit(conn, OTHER, "feat: add auth token refresh (rahasia B)",
                "Refresh token rahasia workspace B.", 1767410000)
        conn.execute("UPDATE commits SET repository_id = ? WHERE hash = ?",
                     ("repo_b_placeholder", OTHER))
        conn.execute(
            "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
            "VALUES(?,?,?,?,?)", (OTHER, "auth.py", "auth.py", 5, 1))
        conn.commit()
        b = setup_workspace(conn, workspace_name="B", owner_email="b@test",
                            repo_name="repo-b", assign_orphan_commits=False)
        conn.execute("UPDATE commits SET repository_id = ? WHERE hash = ?",
                     (b["repository_id"], OTHER))
        conn.commit()
        conn.close()
        hb = {"X-API-Key": b["api_key"]}

        ra = self.client.post("/ask", json={"question": "auth token refresh", "k": 5},
                              headers=self.headers).json()
        self.assertEqual([s["hash"] for s in ra["sources"]], [AUTH])
        self.assertEqual(ra["snapshot"]["repository_id"], self.repo)

        rb = self.client.post("/ask", json={"question": "auth token refresh", "k": 5},
                              headers=hb).json()
        self.assertEqual([s["hash"] for s in rb["sources"]], [OTHER])
        self.assertEqual(rb["snapshot"]["repository_id"], b["repository_id"])

        denied = self.client.post(
            "/ask", json={"question": "auth token refresh", "repository_id": self.repo},
            headers=hb)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.get("/stats", headers=hb).json()["commits"], 1)
        self.assertEqual(self.client.get("/stats", headers=self.headers).json()["commits"], 1)
        self.assertEqual(self.client.get("/regrets", headers=hb).json(), [])
        self.assertEqual(
            self.client.get("/cochange", params={"path": "auth.py"}, headers=hb).json()
            ["cochanged"], [])

    def test_member_needs_repo_grant(self):
        conn = connect(self.db)
        nogrant = invite_member(conn, workspace_id=self.info["workspace_id"],
                                email="nogrant@test", repo_ids=())
        granted = invite_member(conn, workspace_id=self.info["workspace_id"],
                                email="dev@test", repo_ids=[self.repo])
        conn.close()
        h = {"X-API-Key": nogrant["api_key"]}
        self.assertEqual(self.client.get("/stats", headers=h).json()["commits"], 0)
        self.assertEqual(self.client.post("/ask", json={"question": "auth token"},
                                          headers=h).status_code, 403)
        h = {"X-API-Key": granted["api_key"]}
        r = self.client.post("/ask", json={"question": "auth token"}, headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["snapshot"]["repository_id"], self.repo)

    def test_missing_db_is_503(self):
        app = create_app(Path(self.tmp.name) / "nope.db")
        client = TestClient(app)
        self.assertEqual(client.get("/stats").status_code, 503)


if __name__ == "__main__":
    unittest.main()
