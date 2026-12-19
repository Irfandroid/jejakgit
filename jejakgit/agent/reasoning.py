"""RAG answer: BM25 retrieval -> one grounded LLM call -> citation validation."""
from __future__ import annotations

import sqlite3

from ..ingestion.enricher import pollinations_transport
from .retrieval import repo_snapshot, search_commits
from .validator import validate

PROMPT = """Kamu arkeolog kode JejakGit. Jawab pertanyaan HANYA dari konteks commit di bawah.
Aturan:
- Bahasa Indonesia, maksimal 150 kata, urut kronologis bila relevan.
- Setiap klaim teknis wajib diakhiri sitasi [hash7] dari konteks.
- Jangan menyebut hash yang tidak ada di konteks. Jangan mengarang alasan.
- Jika konteks tidak cukup, katakan "tidak ditemukan bukti" dan jelaskan yang kurang.

PERTANYAAN: {question}

KONTEKS:
{context}
"""


def _context(hits: list[dict]) -> str:
    lines = []
    for h in hits:
        lines.append(
            f"[{h['hash'][:7]}] {h['timestamp'][:10]} | {h['intent'] or '-'} | {h['subject']}\n"
            f"  ringkasan: {(h['summary'] or '-')[:400]}\n"
            f"  komponen: {(h['components'] or '-')[:200]}\n"
            f"  file: {(h['paths'] or '-')[:200]}")
    return "\n\n".join(lines)


def answer_question(conn: sqlite3.Connection, question: str, k: int = 6,
                    transport=None, repository_ids=(), repository_id: str | None = None) -> dict:
    hits = search_commits(conn, question, k, repository_ids)
    snapshot = repo_snapshot(conn, repository_id) if repository_id else None
    if not hits:
        return {"answer": "Tidak ditemukan bukti di indeks untuk pertanyaan ini.",
                "citations": [], "invalid": [], "sources": [], "snapshot": snapshot}
    transport = transport or pollinations_transport()
    allowed = {h["hash"] for h in hits}
    try:
        text = transport(PROMPT.format(question=question, context=_context(hits)))
    except Exception as e:  # free LLM endpoint down -> never fail the question
        checked = validate(_extractive(hits), allowed)
        checked["sources"] = hits
        checked["snapshot"] = snapshot
        checked["degraded"] = str(e)[:200]
        return checked
    checked = validate(text.strip(), allowed)
    checked["sources"] = hits
    checked["snapshot"] = snapshot
    return checked


def _extractive(hits: list[dict]) -> str:
    lines = ["Ringkasan ekstraktif (LLM tidak tersedia):"]
    for h in hits[:3]:
        summary = (h["summary"] or h["subject"] or "-").strip().split(". ")[0]
        lines.append(f"- [{h['hash'][:7]}] {h['subject']}: {summary[:200]}")
    return "\n".join(lines)
