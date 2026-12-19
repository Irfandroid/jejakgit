"""LLM enrichment (PRD F-02): pending commits -> structured archaeology record.

Stdlib only: Gemini REST via urllib. Sequential, retry on 429/5xx, per-row commit
so a killed Colab run resumes. Provider boundary is a `transport(prompt) -> str`
callable, which tests replace with a fake.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable

from ..core.db import connect, set_meta

INTENTS = {"feature", "refactor", "bugfix", "hotfix", "config", "docs"}
PROMPT_VERSION = "1"
DEFAULT_MODEL = os.environ.get("JEJAKGIT_ENRICH_MODEL", "gemini-flash-lite-latest")

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "intent_category": {"type": "STRING", "enum": sorted(INTENTS)},
        "architectural_summary": {"type": "STRING"},
        "impacted_components": {"type": "ARRAY", "items": {"type": "STRING"}},
        "potential_tradeoffs": {"type": "STRING"},
        "risk_score": {"type": "INTEGER", "minimum": 1, "maximum": 5},
    },
    "required": ["intent_category", "architectural_summary", "impacted_components",
                 "potential_tradeoffs", "risk_score"],
}

PROMPT = """Kamu arkeolog kode. Baca commit Git berikut, lalu isi record arkeologi.
Balas JSON sesuai skema. Bahasa Indonesia. Hanya simpulkan dari pesan, file, dan diff;
jangan mengarang file atau alasan yang tidak didukung bukti.

Commit: {hash}
Pesan: {subject}
Body: {body}
File (churn, non-noise): {files}
Diff (maks 3000 karakter):
{diff}
"""


def _transport(api_key: str, model: str) -> Callable[[str], str]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def call(prompt: str) -> str:
        body = json.dumps({
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "responseSchema": RESPONSE_SCHEMA,
            },
        }).encode()
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": "application/json", "x-goog-api-key": api_key})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    payload = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 503) and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"Gemini HTTP {e.code}: {e.read()[:200]!r}") from e
        parts = payload["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)

    return call


POLLINATIONS_MODEL = os.environ.get("JEJAKGIT_POLLINATIONS_MODEL", "openai-fast")


def pollinations_transport(model: str = POLLINATIONS_MODEL) -> Callable[[str], str]:
    """Free, no-key text endpoint. One reply per 45s per IP; waits on 402."""
    def call(prompt: str) -> str:
        body = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        req = urllib.request.Request("https://text.pollinations.ai/openai", data=body,
                                     headers={"Content-Type": "application/json"})
        for _ in range(6):
            try:
                with urllib.request.urlopen(req, timeout=240) as r:
                    payload = json.load(r)
                return payload["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as e:
                if e.code in (402, 429, 500, 503):
                    wait = int(e.headers.get("Retry-After", "45") or 45) + 1
                    time.sleep(min(wait, 90))
                    continue
                raise RuntimeError(f"Pollinations HTTP {e.code}: {e.read()[:200]!r}") from e
        raise RuntimeError("Pollinations: kuota/limit tidak pulih setelah 6 percobaan")

    return call


BATCH_PROMPT = """Kamu arkeolog kode. Untuk SETIAP commit di bawah, isi record arkeologi.
Balas HANYA JSON array, satu objek per commit, tanpa markdown:
[{{"commit":"7char","intent_category":"feature|refactor|bugfix|hotfix|config|docs","architectural_summary":"2 kalimat Indonesia","impacted_components":["..."],"potential_tradeoffs":"1 kalimat","risk_score":1-5}}]
Risk: 1 trivial, 5 besar/berisiko. Jangan mengarang file atau alasan di luar bukti.

{blocks}
"""


def _parse_batch(text: str) -> list[dict]:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0]
    start = text.find("[")
    if start < 0:
        raise ValueError("jawaban bukan JSON array")
    data = json.loads(text[start:])
    if not isinstance(data, list) or not data:
        raise ValueError("JSON array kosong")
    return [r for r in data if isinstance(r, dict)]


def _store(conn, commit_hash: str, rec: dict, model: str, prompt_version: str) -> None:
    conn.execute(
        "UPDATE commits SET enrichment_status = 'enriched', intent_category = ?, "
        "architectural_summary = ?, impacted_components = ?, potential_tradeoffs = ?, "
        "risk_score = ?, enrich_model = ?, enrich_prompt_version = ? WHERE hash = ?",
        (rec["intent_category"], rec["architectural_summary"],
         json.dumps(rec["impacted_components"], ensure_ascii=False),
         rec["potential_tradeoffs"], rec["risk_score"], model, prompt_version,
         commit_hash))
    conn.commit()


def _fail(conn, commit_hash: str) -> None:
    conn.execute("UPDATE commits SET enrichment_status = 'failed' WHERE hash = ?",
                 (commit_hash,))
    conn.commit()


def enrich_pending_batch(db_path, batch_size: int = 3, limit: int | None = None,
                         transport=None) -> dict:
    """Enrich several commits per request using the free Pollinations endpoint."""
    transport = transport or pollinations_transport()
    conn = connect(db_path)
    sql = ("SELECT hash, subject, body, diff_truncated FROM commits "
           "WHERE enrichment_status = 'pending' ORDER BY epoch")
    rows = conn.execute(sql + " LIMIT ?", (limit,)).fetchall() if limit \
        else conn.execute(sql).fetchall()

    enriched = failed = 0
    errors: list[str] = []
    for i in range(0, len(rows), batch_size):
        chunk = rows[i:i + batch_size]
        by_prefix = {r["hash"][:7]: r for r in chunk}
        blocks = "\n\n".join(
            f"COMMIT {r['hash'][:7]}\nPesan: {r['subject']}\nBody: {r['body'] or '-'}\n"
            f"File: {_files_for(conn, r['hash']) or '-'}\n"
            f"Diff: {(r['diff_truncated'] or '-')[:1800]}"
            for r in chunk)
        try:
            records = _parse_batch(transport(BATCH_PROMPT.format(blocks=blocks)))
        except Exception as e:
            for r in chunk:
                _fail(conn, r["hash"])
                errors.append(f"{r['hash'][:7]}: {e}")
            failed += len(chunk)
            continue
        seen = set()
        for rec in records:
            prefix = str(rec.get("commit", "")).strip()[:7]
            row = by_prefix.get(prefix)
            if row is None or prefix in seen:
                continue
            try:
                _store(conn, row["hash"], parse_record(json.dumps(rec)),
                       f"pollinations:{POLLINATIONS_MODEL}", PROMPT_VERSION + "-batch")
            except Exception as e:
                _fail(conn, row["hash"])
                errors.append(f"{row['hash'][:7]}: {e}")
                failed += 1
            else:
                enriched += 1
            seen.add(prefix)
        for prefix, row in by_prefix.items():
            if prefix not in seen:
                _fail(conn, row["hash"])
                errors.append(f"{prefix}: tidak ada di jawaban model")
                failed += 1

    set_meta(conn, "enrichment_model", f"pollinations:{POLLINATIONS_MODEL}")
    set_meta(conn, "enrichment_prompt_version", PROMPT_VERSION + "-batch")
    conn.commit()
    remaining = conn.execute(
        "SELECT COUNT(*) n FROM commits WHERE enrichment_status = 'pending'").fetchone()["n"]
    conn.close()
    return {"model": f"pollinations:{POLLINATIONS_MODEL}", "selected": len(rows), "enriched": enriched,
            "failed": failed, "remaining_pending": remaining, "errors": errors}


def parse_record(text: str) -> dict:
    """Validate one model answer. Raises ValueError with a human reason."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"bukan JSON: {e}") from e
    intent = data.get("intent_category")
    if intent not in INTENTS:
        raise ValueError(f"intent_category tidak valid: {intent!r}")
    summary = str(data.get("architectural_summary", "")).strip()
    if not summary:
        raise ValueError("architectural_summary kosong")
    raw = data.get("impacted_components")
    if not isinstance(raw, list) or not raw:
        raise ValueError("impacted_components harus list tidak kosong")
    components = [str(c).strip() for c in raw if str(c).strip()][:8]
    if not components:
        raise ValueError("impacted_components kosong setelah dibersihkan")
    tradeoffs = str(data.get("potential_tradeoffs", "")).strip() or "-"
    risk = data.get("risk_score")
    if type(risk) is not int or not 1 <= risk <= 5:
        raise ValueError(f"risk_score tidak valid: {risk!r}")
    return {
        "intent_category": intent,
        "architectural_summary": summary[:700],
        "impacted_components": components,
        "potential_tradeoffs": tradeoffs[:500],
        "risk_score": risk,
    }


def _files_for(conn, commit_hash: str) -> str:
    rows = conn.execute(
        "SELECT path, insertions, deletions FROM file_changes "
        "WHERE commit_hash = ? AND is_noise = 0 AND is_docs = 0 "
        "ORDER BY insertions + deletions DESC LIMIT 8", (commit_hash,)).fetchall()
    return ", ".join(f"{r['path']} (+{r['insertions']}/-{r['deletions']})" for r in rows)


def enrich_pending(db_path, api_key: str | None = None, model: str = DEFAULT_MODEL,
                   limit: int | None = None, transport=None) -> dict:
    if transport is None:
        if not api_key:
            raise ValueError("API key kosong (set GEMINI_API_KEY)")
        transport = _transport(api_key, model)

    conn = connect(db_path)
    sql = ("SELECT hash, subject, body, diff_truncated FROM commits "
           "WHERE enrichment_status = 'pending' ORDER BY epoch")
    rows = conn.execute(sql + " LIMIT ?", (limit,)).fetchall() if limit \
        else conn.execute(sql).fetchall()

    enriched = failed = 0
    errors: list[str] = []
    for row in rows:
        prompt = PROMPT.format(
            hash=row["hash"], subject=row["subject"], body=row["body"] or "-",
            files=_files_for(conn, row["hash"]) or "-", diff=row["diff_truncated"] or "-")
        try:
            rec = parse_record(transport(prompt))
        except Exception as e:  # one bad commit must not stop the batch
            _fail(conn, row["hash"])
            failed += 1
            errors.append(f"{row['hash'][:7]}: {e}")
            continue
        _store(conn, row["hash"], rec, model, PROMPT_VERSION)
        enriched += 1

    set_meta(conn, "enrichment_model", model)
    set_meta(conn, "enrichment_prompt_version", PROMPT_VERSION)
    conn.commit()
    remaining = conn.execute(
        "SELECT COUNT(*) n FROM commits WHERE enrichment_status = 'pending'").fetchone()["n"]
    conn.close()
    return {"model": model, "selected": len(rows), "enriched": enriched,
            "failed": failed, "remaining_pending": remaining, "errors": errors}
