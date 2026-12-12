"""Storage transport tests: offline roundtrip + live anonymous host (opt-in)."""
import os
import tempfile
import unittest
from pathlib import Path

from jejakgit.core.db import connect
from jejakgit.storage import pull_db, push_db, sha256, verify_db


def make_db(path: Path) -> Path:
    conn = connect(path)
    conn.execute(
        "INSERT INTO commits(hash, author, timestamp, epoch, subject, is_merge, on_first_parent) "
        "VALUES('abc1234', 'T', '2026-01-01T00:00:00+07:00', 1767200000, 'feat: x', 0, 1)"
    )
    conn.execute(
        "INSERT INTO regrets(trigger_hash, fix_hash, canonical_path, hours_delta, trigger_size, reason) "
        "VALUES('abc1234', 'def5678', 'a.py', 2.0, 60, 'test')"
    )
    conn.commit()
    conn.close()
    return path


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db = make_db(root / "jejakgit.db")
        self.copy = root / "out" / "copy.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_file_roundtrip_and_verify(self):
        where = push_db(self.db, f"file:{self.copy}")
        self.assertTrue(where.startswith("file:"))
        pulled = pull_db(where, Path(self.tmp.name) / "back.db")
        self.assertEqual(pulled["commits"], 1)
        self.assertEqual(pulled["regrets"], 1)
        self.assertEqual(pulled["integrity"], "ok")
        self.assertEqual(pulled["sha256"], sha256(self.db))

    def test_public_host_needs_optin(self):
        with self.assertRaises(ValueError) as ctx:
            push_db(self.db, "catbox")
        self.assertIn("public", str(ctx.exception))

    def test_unknown_target(self):
        with self.assertRaises(ValueError):
            push_db(self.db, "ftp://nope")

    def test_verify_rejects_garbage(self):
        bad = Path(self.tmp.name) / "bad.db"
        bad.write_bytes(b"not a database")
        with self.assertRaises(Exception):
            verify_db(bad)


@unittest.skipUnless(os.environ.get("JEJAKGIT_TEST_ANON") == "1",
                     "set JEJAKGIT_TEST_ANON=1 to hit the live anonymous host")
class TestLiveAnon(unittest.TestCase):
    def test_catbox_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = make_db(root / "jejakgit.db")
            url = push_db(db, "catbox", allow_public=True)
            self.assertTrue(url.startswith("https://"))
            pulled = pull_db(url, root / "back.db")
            self.assertEqual(pulled["sha256"], sha256(db))


if __name__ == "__main__":
    unittest.main()
