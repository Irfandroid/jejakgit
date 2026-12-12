"""CLI: `jejakgit index|stats|regrets`."""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from .core.db import connect
from .ingestion.git_extractor import index_repo
from .storage import pull_db, push_db


def _open(db: str) -> sqlite3.Connection:
    if not Path(db).exists():
        print(f"database not found: {db} (run `jejakgit index <repo>` first)", file=sys.stderr)
        raise SystemExit(2)
    return connect(db)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jejakgit", description="Arkeolog kode dari riwayat Git.")
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("index", help="indeks repo Git ke jejakgit.db")
    pi.add_argument("repo")
    pi.add_argument("--db", default="jejakgit.db")
    pi.add_argument("--max-commits", type=int, default=None, help="batasi N commit terakhir")

    ps = sub.add_parser("stats", help="ringkasan isi database")
    ps.add_argument("--db", default="jejakgit.db")

    pr = sub.add_parser("regrets", help="daftar deteksi regret")
    pr.add_argument("--db", default="jejakgit.db")

    pp = sub.add_parser("push", help="kirim DB ke penyimpanan lain")
    pp.add_argument("target", help="file:PATH | drive:REL | catbox | litterbox | "
                                   "s3://bucket/key | gs://bucket/key | hf://repo/path")
    pp.add_argument("--db", default="jejakgit.db")
    pp.add_argument("--public", action="store_true",
                    help="izinkan host publik (catbox/litterbox) yang membuka isi commit")

    pl = sub.add_parser("pull", help="ambil DB dari URL/berkas lalu verifikasi")
    pl.add_argument("uri", help="https://... atau file:PATH")
    pl.add_argument("--db", default="jejakgit.db")

    args = p.parse_args(argv)

    if args.command == "index":
        try:
            s = index_repo(args.repo, args.db, max_commits=args.max_commits)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"repo            : {s['repo']}")
        print(f"database        : {s['db']}")
        print(f"commit terindeks: {s['total_commits']} (+{s['inserted']} baru, "
              f"{s['skipped_existing']} sudah ada)")
        print(f"regret terdeteksi: {s['regrets']}")
        print(f"watermark HEAD  : {s['watermark_hash'][:12]}")
        return 0

    if args.command == "push":
        try:
            where = push_db(args.db, args.target, allow_public=args.public)
        except (ValueError, RuntimeError, OSError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"tersimpan di: {where}")
        return 0

    if args.command == "pull":
        try:
            s = pull_db(args.uri, args.db)
        except (ValueError, RuntimeError, OSError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"database : {s['path']}")
        print(f"integrity: {s['integrity']}  commit: {s['commits']}  regret: {s['regrets']}")
        print(f"sha256   : {s['sha256']}")
        return 0

    conn = _open(args.db)
    if args.command == "stats":
        total = conn.execute("SELECT COUNT(*) n FROM commits").fetchone()["n"]
        files = conn.execute("SELECT COUNT(*) n FROM file_changes").fetchone()["n"]
        noise = conn.execute("SELECT COUNT(*) n FROM file_changes WHERE is_noise=1").fetchone()["n"]
        regrets = conn.execute("SELECT COUNT(*) n FROM regrets").fetchone()["n"]
        rng = conn.execute("SELECT MIN(timestamp) lo, MAX(timestamp) hi FROM commits").fetchone()
        print(f"commit       : {total}")
        print(f"file_changes : {files} (noise: {noise})")
        print(f"regret       : {regrets}")
        print(f"rentang      : {rng['lo']} .. {rng['hi']}")
        for r in conn.execute(
            "SELECT enrichment_status, COUNT(*) n FROM commits GROUP BY 1 ORDER BY 1"
        ):
            print(f"enrichment[{r['enrichment_status']}]: {r['n']}")
    elif args.command == "regrets":
        rows = conn.execute(
            "SELECT trigger_hash, fix_hash, canonical_path, hours_delta, trigger_size "
            "FROM regrets ORDER BY hours_delta"
        ).fetchall()
        if not rows:
            print("tidak ada regret terdeteksi")
        for r in rows:
            print(f"{r['trigger_hash'][:7]} -> {r['fix_hash'][:7]}  {r['canonical_path']}  "
                  f"{r['hours_delta']}h  ({r['trigger_size']} baris)")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
