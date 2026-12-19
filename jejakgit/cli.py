"""CLI: `jejakgit index|stats|regrets`."""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from .agent.reasoning import answer_question
from .core.access import invite_member as access_invite
from .core.access import setup_workspace as access_setup
from .core.db import connect
from .ingestion.enricher import DEFAULT_MODEL, enrich_pending, enrich_pending_batch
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

    pe = sub.add_parser("enrich", help="perkaya commit pending dengan ringkasan LLM")
    pe.add_argument("--db", default="jejakgit.db")
    pe.add_argument("--limit", type=int, default=None, help="batasi N commit per jalan")
    pe.add_argument("--model", default=DEFAULT_MODEL)
    pe.add_argument("--provider", choices=["gemini", "pollinations"], default="gemini",
                    help="pollinations = gratis tanpa key, ~45 detik per batch")
    pe.add_argument("--batch", type=int, default=3, help="commit per request (pollinations)")

    pa = sub.add_parser("ask", help="tanya riwayat repo, jawaban bersitasi hash")
    pa.add_argument("question")
    pa.add_argument("--db", default="jejakgit.db")
    pa.add_argument("-k", type=int, default=6, help="jumlah commit konteks")

    pp = sub.add_parser("push", help="kirim DB ke penyimpanan lain")
    pp.add_argument("target", help="file:PATH | drive:REL | catbox | litterbox | "
                                   "s3://bucket/key | gs://bucket/key | hf://repo/path")
    pp.add_argument("--db", default="jejakgit.db")
    pp.add_argument("--public", action="store_true",
                    help="izinkan host publik (catbox/litterbox) yang membuka isi commit")

    pl = sub.add_parser("pull", help="ambil DB dari URL/berkas lalu verifikasi")
    pl.add_argument("uri", help="https://... atau file:PATH")
    pl.add_argument("--db", default="jejakgit.db")

    pacc = sub.add_parser("access", help="kelola workspace, anggota, API key (multi-user)")
    sacc = pacc.add_subparsers(dest="access_cmd", required=True)
    psetup = sacc.add_parser("setup", help="buat owner + workspace + repo + API key")
    psetup.add_argument("--db", default="jejakgit.db")
    psetup.add_argument("--workspace", required=True)
    psetup.add_argument("--owner-email", required=True)
    psetup.add_argument("--repo-name", required=True)
    psetup.add_argument("--repo-url", default="")
    psetup.add_argument("--ref", default="main")
    psetup.add_argument("--keep-orphans", action="store_true",
                        help="jangan tautkan commit tanpa repository_id ke repo baru")
    pinv = sacc.add_parser("invite", help="tambah anggota + akses repo + API key")
    pinv.add_argument("--db", default="jejakgit.db")
    pinv.add_argument("--workspace-id", required=True)
    pinv.add_argument("--email", required=True)
    pinv.add_argument("--role", default="developer")
    pinv.add_argument("--repo", action="append", default=[],
                      help="repository_id yang boleh diakses (boleh berulang)")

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

    if args.command == "enrich":
        if not Path(args.db).exists():
            print(f"database not found: {args.db} (run `jejakgit index <repo>` first)",
                  file=sys.stderr)
            return 2
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if args.provider == "pollinations":
            s = enrich_pending_batch(args.db, batch_size=args.batch, limit=args.limit)
        else:
            if not key:
                print("error: set GEMINI_API_KEY (atau GOOGLE_API_KEY) dulu", file=sys.stderr)
                return 2
            s = enrich_pending(args.db, api_key=key, model=args.model, limit=args.limit)
        print(f"model           : {s['model']}")
        print(f"dipilih         : {s['selected']}")
        print(f"enriched        : {s['enriched']}")
        print(f"failed          : {s['failed']}")
        print(f"pending sisa    : {s['remaining_pending']}")
        for e in s["errors"][:3]:
            print(f"  {e}", file=sys.stderr)
        return 0 if s["failed"] == 0 else 1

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

    if args.command == "access":
        conn = _open(args.db)
        try:
            if args.access_cmd == "setup":
                s = access_setup(
                    conn, workspace_name=args.workspace, owner_email=args.owner_email,
                    repo_name=args.repo_name, repo_url=args.repo_url, ref_name=args.ref,
                    assign_orphan_commits=not args.keep_orphans)
                print(f"workspace : {s['workspace_id']}")
                print(f"repository: {s['repository_id']} ({args.repo_name} @ {args.ref})")
                print(f"owner     : {s['user_id']}")
                print(f"commit    : {s['commits_assigned']} ditautkan ke repository")
                print(f"API key   : {s['api_key']}  (tampil sekali)")
            else:
                s = access_invite(conn, workspace_id=args.workspace_id, email=args.email,
                                  role=args.role, repo_ids=args.repo)
                print(f"user      : {s['user_id']} ({args.email}, {s['role']})")
                print(f"repo akses: {', '.join(s['repo_ids']) or '-'}")
                print(f"API key   : {s['api_key']}  (tampil sekali)")
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        finally:
            conn.close()
        return 0

    if args.command == "ask":
        conn = _open(args.db)
        try:
            repos = [r["id"] for r in conn.execute("SELECT id FROM repositories")]
            s = answer_question(conn, args.question, k=args.k, repository_ids=None,
                                repository_id=repos[0] if len(repos) == 1 else None)
        finally:
            conn.close()
        print(s["answer"])
        print()
        print("sitasi :", ", ".join(f"[{c}]" for c in s["citations"]) or "-")
        if s["sources"]:
            print("sumber :")
            for h in s["sources"]:
                print(f"  [{h['hash'][:7]}] {h['timestamp'][:10]}  {h['subject'][:80]}")
        if s["invalid"]:
            print(f"ditolak: {len(s['invalid'])} hash tidak ada di hasil retrieval", file=sys.stderr)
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
