"""Schema migration: a v1 DB gains provenance, repo scope, and access tables."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from jejakgit.core.db import connect


class TestMigration(unittest.TestCase):
    def test_v1_db_gains_columns_and_access_tables(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "old.db"
            raw = sqlite3.connect(db)
            raw.execute("CREATE TABLE commits (hash TEXT PRIMARY KEY, epoch INTEGER)")
            raw.commit()
            raw.close()

            conn = connect(db)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(commits)")}
            tables = {r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            conn.close()
            self.assertTrue({"enrich_model", "enrich_prompt_version", "repository_id"} <= cols)
            self.assertTrue({"users", "workspaces", "workspace_members", "repositories",
                             "repository_access", "api_keys"} <= tables)


if __name__ == "__main__":
    unittest.main()
