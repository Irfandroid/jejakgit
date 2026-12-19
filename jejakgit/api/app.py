"""FastAPI surface for JejakGit: scoped stats, regrets, timeline, co-change, and /ask.

Every data endpoint requires header `X-API-Key`; the key resolves to a user and
the repository ids they may read, and all queries filter on that set.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from ..agent.reasoning import answer_question
from ..agent.retrieval import cochange as cochange_files
from ..core.access import allowed_repos, auth_user
from ..core.db import connect_readonly


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    k: int = Field(default=6, ge=1, le=20)
    repository_id: str | None = None


def _marks(ids: list[str]) -> str:
    return ",".join("?" * len(ids))


def create_app(db_path: str | None = None, transport=None) -> FastAPI:
    db = str(db_path or os.environ.get("JEJAKGIT_DB", "jejakgit.db"))

    app = FastAPI(title="JejakGit API", version="0.3.0",
                  description="Arkeolog kode: riwayat Git dengan sitasi hash terverifikasi.")
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                       allow_headers=["*"])

    def open_db() -> sqlite3.Connection:
        if not Path(db).exists():
            raise HTTPException(503, f"database belum ada: {db}")
        return connect_readonly(db)

    def caller(x_api_key: str | None = Header(default=None)) -> dict:
        conn = open_db()
        try:
            user = auth_user(conn, x_api_key or "")
            if user is None:
                raise HTTPException(401, "API key tidak valid (header X-API-Key)")
            return {"user": user, "repos": allowed_repos(conn, user["id"])}
        finally:
            conn.close()

    @app.get("/health")
    def health():
        if not Path(db).exists():
            return {"status": "no-db", "db": db}
        return {"status": "ok"}

    @app.get("/stats")
    def stats(c: dict = Depends(caller)):
        repos = sorted(c["repos"])
        if not repos:
            return {"commits": 0, "insertions": None, "deletions": None, "authors": 0,
                    "first": None, "last": None, "files": 0, "regrets": 0, "enrichment": {}}
        marks = _marks(repos)
        conn = open_db()
        try:
            row = conn.execute(
                "SELECT COUNT(*) commits, SUM(insertions) insertions, "
                "SUM(deletions) deletions, COUNT(DISTINCT author) authors, "
                "MIN(timestamp) first, MAX(timestamp) last FROM commits "
                f"WHERE repository_id IN ({marks})", repos).fetchone()
            files = conn.execute(
                "SELECT COUNT(*) n FROM file_changes f "
                "JOIN commits c ON c.hash = f.commit_hash "
                f"WHERE c.repository_id IN ({marks})", repos).fetchone()["n"]
            regrets = conn.execute(
                "SELECT COUNT(*) n FROM regrets r JOIN commits t ON t.hash = r.trigger_hash "
                f"WHERE t.repository_id IN ({marks})", repos).fetchone()["n"]
            enrich = {r["enrichment_status"]: r["n"] for r in conn.execute(
                "SELECT enrichment_status, COUNT(*) n FROM commits "
                f"WHERE repository_id IN ({marks}) GROUP BY 1", repos)}
        finally:
            conn.close()
        return {**dict(row), "files": files, "regrets": regrets, "enrichment": enrich}

    @app.get("/regrets")
    def regrets(c: dict = Depends(caller)):
        repos = sorted(c["repos"])
        if not repos:
            return []
        marks = _marks(repos)
        conn = open_db()
        try:
            rows = conn.execute(
                "SELECT r.trigger_hash, r.fix_hash, r.canonical_path, r.hours_delta, "
                "r.trigger_size, r.reason, t.timestamp AS trigger_at, t.subject AS trigger_subject, "
                "f.timestamp AS fix_at, f.subject AS fix_subject "
                "FROM regrets r "
                "LEFT JOIN commits t ON t.hash = r.trigger_hash "
                "LEFT JOIN commits f ON f.hash = r.fix_hash "
                f"WHERE t.repository_id IN ({marks}) "
                "ORDER BY r.hours_delta", repos).fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    @app.get("/timeline")
    def timeline(c: dict = Depends(caller)):
        repos = sorted(c["repos"])
        if not repos:
            return {"months": [], "regrets": []}
        marks = _marks(repos)
        conn = open_db()
        try:
            months = [dict(r) for r in conn.execute(
                "SELECT substr(timestamp,1,7) AS month, COUNT(*) AS commits "
                f"FROM commits WHERE repository_id IN ({marks}) GROUP BY 1 ORDER BY 1", repos)]
            hot = [dict(r) for r in conn.execute(
                "SELECT substr(t.timestamp,1,7) AS month, COUNT(*) AS regrets "
                "FROM regrets r JOIN commits t ON t.hash = r.trigger_hash "
                f"WHERE t.repository_id IN ({marks}) GROUP BY 1 ORDER BY 1", repos)]
        finally:
            conn.close()
        return {"months": months, "regrets": hot}

    @app.get("/cochange")
    def cochange(path: str, limit: int = 8, c: dict = Depends(caller)):
        repos = sorted(c["repos"])
        if not repos:
            return {"path": path, "cochanged": []}
        conn = open_db()
        try:
            rows = cochange_files(conn, path, max(1, min(limit, 50)), repository_ids=repos)
        finally:
            conn.close()
        return {"path": path, "cochanged": rows}

    @app.post("/ask")
    def ask(req: AskRequest, c: dict = Depends(caller)):
        repos = c["repos"]
        repo_id = req.repository_id
        if repo_id is None:
            if len(repos) == 1:
                repo_id = next(iter(repos))
            elif not repos:
                raise HTTPException(403, "tidak ada repository yang dapat diakses")
            else:
                raise HTTPException(422, "sertakan repository_id")
        elif repo_id not in repos:
            raise HTTPException(403, "tidak ada akses ke repository ini")
        conn = open_db()
        try:
            return answer_question(conn, req.question, k=req.k, transport=transport,
                                   repository_ids={repo_id}, repository_id=repo_id)
        finally:
            conn.close()

    return app


app = create_app()
