"""FastAPI surface for JejakGit: read-only stats, regrets, timeline, and /ask."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from ..agent.reasoning import answer_question
from ..agent.retrieval import cochange as cochange_files
from ..core.db import connect_readonly


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    k: int = Field(default=6, ge=1, le=20)


def create_app(db_path: str | None = None, transport=None) -> FastAPI:
    db = str(db_path or os.environ.get("JEJAKGIT_DB", "jejakgit.db"))

    app = FastAPI(title="JejakGit API", version="0.2.0",
                  description="Arkeolog kode: riwayat Git dengan sitasi hash terverifikasi.")
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                       allow_headers=["*"])

    def open_db() -> sqlite3.Connection:
        if not Path(db).exists():
            raise HTTPException(503, f"database belum ada: {db}")
        return connect_readonly(db)

    @app.get("/health")
    def health():
        if not Path(db).exists():
            return {"status": "no-db", "db": db, "commits": 0}
        conn = open_db()
        try:
            n = conn.execute("SELECT COUNT(*) n FROM commits").fetchone()["n"]
        finally:
            conn.close()
        return {"status": "ok", "db": db, "commits": n}

    @app.get("/stats")
    def stats():
        conn = open_db()
        try:
            row = conn.execute(
                "SELECT COUNT(*) commits, SUM(insertions) insertions, "
                "SUM(deletions) deletions, COUNT(DISTINCT author) authors, "
                "MIN(timestamp) first, MAX(timestamp) last FROM commits").fetchone()
            files = conn.execute("SELECT COUNT(*) n FROM file_changes").fetchone()["n"]
            regrets = conn.execute("SELECT COUNT(*) n FROM regrets").fetchone()["n"]
            enrich = {r["enrichment_status"]: r["n"] for r in conn.execute(
                "SELECT enrichment_status, COUNT(*) n FROM commits GROUP BY 1")}
        finally:
            conn.close()
        return {**dict(row), "files": files, "regrets": regrets, "enrichment": enrich}

    @app.get("/regrets")
    def regrets():
        conn = open_db()
        try:
            rows = conn.execute(
                "SELECT r.trigger_hash, r.fix_hash, r.canonical_path, r.hours_delta, "
                "r.trigger_size, r.reason, t.timestamp AS trigger_at, t.subject AS trigger_subject, "
                "f.timestamp AS fix_at, f.subject AS fix_subject "
                "FROM regrets r "
                "LEFT JOIN commits t ON t.hash = r.trigger_hash "
                "LEFT JOIN commits f ON f.hash = r.fix_hash "
                "ORDER BY r.hours_delta").fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    @app.get("/timeline")
    def timeline():
        conn = open_db()
        try:
            months = [dict(r) for r in conn.execute(
                "SELECT substr(timestamp,1,7) AS month, COUNT(*) AS commits "
                "FROM commits GROUP BY 1 ORDER BY 1")]
            hot = [dict(r) for r in conn.execute(
                "SELECT substr(t.timestamp,1,7) AS month, COUNT(*) AS regrets "
                "FROM regrets r JOIN commits t ON t.hash = r.trigger_hash "
                "GROUP BY 1 ORDER BY 1")]
        finally:
            conn.close()
        return {"months": months, "regrets": hot}

    @app.get("/cochange")
    def cochange(path: str, limit: int = 8):
        conn = open_db()
        try:
            rows = cochange_files(conn, path, max(1, min(limit, 50)))
        finally:
            conn.close()
        return {"path": path, "cochanged": rows}

    @app.post("/ask")
    def ask(req: AskRequest):
        conn = open_db()
        try:
            result = answer_question(conn, req.question, k=req.k, transport=transport)
        finally:
            conn.close()
        return result

    return app


app = create_app()
