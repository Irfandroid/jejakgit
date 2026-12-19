"""Schema migration: a v1 DB gains enrichment provenance columns on connect."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from jejakgit.core.db import connect


class TestMigration(unittest.TestCase):
    def test_v1_db_gains_provenance_columns(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "old.db"
            raw = sqlite3.connect(db)
            raw.execute("CREATE TABLE commits (hash TEXT PRIMARY KEY, epoch INTEGER)")
            raw.commit()
            raw.close()

            conn = connect(db)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(commits)")}
            conn.close()
            self.assertTrue({"enrich_model", "enrich_prompt_version"} <= cols)


if __name__ == "__main__":
    unittest.main()
