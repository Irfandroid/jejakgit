"""Enricher tests: parse/validate + DB transitions, no network (fake transport)."""
import json
import tempfile
import unittest
from pathlib import Path

from jejakgit.core.db import connect
from jejakgit.ingestion.enricher import (DEFAULT_MODEL, enrich_pending,
                                          enrich_pending_batch, parse_record,
                                          _parse_batch)


def batch_answer(*prefixes):
    return "```json\n" + json.dumps([
        {"commit": p, "intent_category": "feature",
         "architectural_summary": "Menambah modul.", "impacted_components": ["auth"],
         "potential_tradeoffs": "-", "risk_score": 2} for p in prefixes]) + "\n```"


def seed(db: Path, hash_: str, status: str = "pending") -> None:
    conn = connect(db)
    conn.execute(
        "INSERT INTO commits(hash, author, timestamp, epoch, subject, body, "
        "diff_truncated, enrichment_status) VALUES(?,?,?,?,?,?,?,?)",
        (hash_, "Test", "2026-01-01T10:00:00+07:00", 1767236400,
         "feat: add auth", "", "+def login(): ...", status))
    conn.execute(
        "INSERT INTO file_changes(commit_hash, path, canonical_path, insertions, deletions) "
        "VALUES(?,?,?,?,?)", (hash_, "auth.py", "auth.py", 40, 2))
    conn.commit()
    conn.close()


VALID = json.dumps({
    "intent_category": "feature",
    "architectural_summary": "Menambah modul login.",
    "impacted_components": ["auth", "api"],
    "potential_tradeoffs": "Belum ada rate limit.",
    "risk_score": 3,
})


class TestEnricher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "jejakgit.db"
        seed(self.db, "a" * 40)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_rejects_bad_risk(self):
        with self.assertRaises(ValueError):
            parse_record(VALID.replace('"risk_score": 3', '"risk_score": 9'))

    def test_enrich_updates_row_and_is_idempotent(self):
        s = enrich_pending(self.db, transport=lambda prompt: VALID)
        self.assertEqual((s["enriched"], s["failed"], s["remaining_pending"]), (1, 0, 0))
        conn = connect(self.db)
        row = conn.execute("SELECT * FROM commits WHERE hash = ?", ("a" * 40,)).fetchone()
        self.assertEqual(row["intent_category"], "feature")
        self.assertEqual(row["risk_score"], 3)
        self.assertEqual(json.loads(row["impacted_components"]), ["auth", "api"])
        self.assertEqual(row["enrichment_status"], "enriched")
        self.assertEqual(row["enrich_model"], DEFAULT_MODEL)
        self.assertEqual(row["enrich_prompt_version"], "1")
        conn.close()
        again = enrich_pending(self.db, transport=lambda prompt: VALID)
        self.assertEqual(again["selected"], 0)

    def test_failure_marks_failed_and_continues(self):
        seed(self.db, "b" * 40)
        s = enrich_pending(self.db, transport=lambda prompt: "not json")
        self.assertEqual((s["enriched"], s["failed"], s["remaining_pending"]), (0, 2, 0))
        self.assertTrue(all("bukan JSON" in e for e in s["errors"]))
        conn = connect(self.db)
        statuses = {r["enrichment_status"] for r in conn.execute("SELECT enrichment_status FROM commits")}
        self.assertEqual(statuses, {"failed"})
        conn.close()

    def test_batch_enrich_and_missing_prefix(self):
        seed(self.db, "b" * 40)
        s = enrich_pending_batch(self.db, batch_size=2,
                                 transport=lambda prompt: batch_answer("a" * 7, "b" * 7))
        self.assertEqual((s["enriched"], s["failed"], s["remaining_pending"]), (2, 0, 0))
        conn = connect(self.db)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) n FROM commits WHERE enrichment_status = 'enriched'").fetchone()["n"], 2)
        conn.close()

        seed(self.db, "c" * 40)
        seed(self.db, "d" * 40)
        s = enrich_pending_batch(self.db, batch_size=2,
                                 transport=lambda prompt: batch_answer("c" * 7))
        self.assertEqual((s["enriched"], s["failed"]), (1, 1))
        self.assertIn("tidak ada di jawaban", s["errors"][0])

    def test_parse_batch_strips_fence(self):
        rows = _parse_batch(batch_answer("a" * 7))
        self.assertEqual(rows[0]["commit"], "a" * 7)


if __name__ == "__main__":
    unittest.main()
