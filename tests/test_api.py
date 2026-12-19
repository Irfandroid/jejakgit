"""API tests with a temp DB and fake LLM transport (no network)."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from jejakgit.api.app import create_app
from jejakgit.core.db import connect

AUTH = "a" * 40


def seed(db: Path) -> None:
    conn = connect(db)
    conn.execute(
        "INSERT INTO commits(hash, author, timestamp, epoch, subject, body, "
        "architectural_summary, intent_category, enrichment_status) "
        "VALUES(?,?,?,?,?,?,?,?, 'enriched')",
        (AUTH, "Test", "2026-01-01T10:00:00+07:00", 1767236400,
         "feat: add auth token refresh", "", "Menambah refresh token.", "feature"))
    conn.execute(
        "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
        "VALUES(?,?,?,?,?)", (AUTH, "auth.py", "auth.py", 30, 2))
    conn.commit()
    conn.close()


class TestApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "jejakgit.db"
        seed(self.db)
        app = create_app(self.db, transport=lambda prompt: "Auth ditambah [aaaaaaa].")
        self.client = TestClient(app)

    def tearDown(self):
        self.tmp.cleanup()

    def test_health_and_stats(self):
        self.assertEqual(self.client.get("/health").json()["commits"], 1)
        s = self.client.get("/stats").json()
        self.assertEqual((s["commits"], s["files"], s["regrets"]), (1, 1, 0))
        self.assertEqual(s["enrichment"]["enriched"], 1)

    def test_ask_grounded(self):
        r = self.client.post("/ask", json={"question": "kenapa auth ditambah", "k": 3})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["citations"], ["aaaaaaa"])
        self.assertEqual(len(body["sources"]), 1)

    def test_ask_rejects_bad_payload(self):
        self.assertEqual(self.client.post("/ask", json={"question": "x"}).status_code, 422)

    def test_timeline(self):
        body = self.client.get("/timeline").json()
        self.assertEqual(body["months"][0]["month"], "2026-01")
        self.assertEqual(body["months"][0]["commits"], 1)

    def test_cochange_lists_partner_files(self):
        conn = connect(self.db)
        conn.execute(
            "INSERT INTO commits(hash, author, timestamp, epoch, subject, body, "
            "intent_category, enrichment_status) VALUES(?,?,?,?,?,?, 'bugfix', 'enriched')",
            ("b" * 40, "Test", "2026-01-02T10:00:00+07:00", 1767322800,
             "fix: token race", ""))
        for h in (AUTH, "b" * 40):
            conn.execute(
                "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
                "VALUES(?,?,?,?,?)", (h, "token.py", "token.py", 10, 1))
        conn.execute(
            "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
            "VALUES(?,?,?,?,?)", ("b" * 40, "auth.py", "auth.py", 3, 1))
        conn.commit()
        conn.close()
        rows = self.client.get("/cochange", params={"path": "auth.py"}).json()["cochanged"]
        self.assertEqual([(r["path"], r["together"]) for r in rows], [("token.py", 2)])

    def test_missing_db_is_503(self):
        app = create_app(Path(self.tmp.name) / "nope.db")
        client = TestClient(app)
        self.assertEqual(client.get("/stats").status_code, 503)


if __name__ == "__main__":
    unittest.main()
