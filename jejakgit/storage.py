"""Portable DB transport (PRD §8 Portabilitas).

Targets:
    file:PATH | drive:REL | catbox | litterbox
    s3://bucket/key | gs://bucket/key | hf://repo_id/path

`catbox`/`litterbox` are anonymous public hosts: they need `allow_public=True`
because a DB can contain private commit messages and author emails.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import urllib.request
import uuid
from pathlib import Path

CATBOX_URL = "https://catbox.moe/user/api.php"
LITTERBOX_URL = "https://litterbox.catbox.moe/resources/internals/api.php"
MAX_ANON_BYTES = 190 * 1024 * 1024  # catbox cap is 200 MB
UA = "jejakgit/0.1 (+https://github.com/Irfandroid/jejakgit)"


def sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_db(path: str | Path) -> dict:
    """Open the DB and prove it is a usable jejakgit database."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
        commits = conn.execute("SELECT COUNT(*) FROM commits").fetchone()[0]
        regrets = conn.execute("SELECT COUNT(*) FROM regrets").fetchone()[0]
    finally:
        conn.close()
    if integrity != "ok":
        raise ValueError(f"corrupt database: {integrity}")
    if commits == 0:
        raise ValueError("database has no commits")
    return {"integrity": integrity, "commits": commits, "regrets": regrets}


def _multipart(fields: dict[str, str], file_path: Path,
               field_name: str = "fileToUpload") -> tuple[bytes, str]:
    boundary = "----jejakgit" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
            f"{value}\r\n".encode()
        )
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field_name}\"; "
        f"filename=\"{file_path.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode()
    )
    parts.append(file_path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _post_file(url: str, fields: dict[str, str], file_path: Path, timeout: int = 300) -> str:
    body, ctype = _multipart(fields, file_path)
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": ctype, "User-Agent": UA},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode().strip()
    if not text.startswith("http"):
        raise RuntimeError(f"upload rejected: {text[:200]}")
    return text


def _push_anon(db_path: Path, kind: str) -> str:
    if db_path.stat().st_size > MAX_ANON_BYTES:
        raise ValueError(f"{kind} only accepts files under {MAX_ANON_BYTES // (1 << 20)} MB")
    if kind == "catbox":
        return _post_file(CATBOX_URL, {"reqtype": "fileupload"}, db_path)
    return _post_file(LITTERBOX_URL, {"reqtype": "fileupload", "time": "72h"}, db_path)


def _push_drive(db_path: Path, rel: str) -> str:
    try:
        from google.colab import drive  # type: ignore
    except ImportError as e:
        raise RuntimeError("drive: target only works inside Google Colab") from e
    mount = Path("/content/drive")
    if not (mount / "MyDrive").exists():
        drive.mount(str(mount))
    dest = mount / "MyDrive" / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(db_path, dest)
    return f"drive:{rel}"


def _push_s3(db_path: Path, rest: str) -> str:
    try:
        import boto3  # type: ignore
    except ImportError as e:
        raise RuntimeError("s3: install boto3 (pip install boto3)") from e
    bucket, _, key = rest.partition("/")
    if not bucket or not key:
        raise ValueError("s3 target must be s3://bucket/key")
    boto3.client("s3").upload_file(str(db_path), bucket, key)
    return f"s3://{bucket}/{key}"


def _push_gcs(db_path: Path, rest: str) -> str:
    try:
        from google.cloud import storage  # type: ignore
        from google.colab import auth  # type: ignore
    except ImportError as e:
        raise RuntimeError("gs: Colab only (google-cloud-storage + user auth)") from e
    auth.authenticate_user()
    bucket, _, key = rest.partition("/")
    storage.Client().bucket(bucket).blob(key).upload_from_filename(str(db_path))
    return f"gs://{bucket}/{key}"


def _push_hf(db_path: Path, rest: str) -> str:
    try:
        from huggingface_hub import HfApi  # type: ignore
    except ImportError as e:
        raise RuntimeError("hf: install huggingface_hub and set HF_TOKEN") from e
    repo_id, _, path = rest.partition("/")
    if not repo_id or not path:
        raise ValueError("hf target must be hf://repo_id/path/in/repo.db")
    HfApi().upload_file(path_or_fileobj=str(db_path), path_in_repo=path,
                        repo_id=repo_id, repo_type="dataset")
    return f"hf://{repo_id}/{path}"


def push_db(db_path: str | Path, target: str, allow_public: bool = False) -> str:
    """Copy/upload the DB. Returns the location (URL or scheme URI)."""
    db = Path(db_path)
    if not db.exists():
        raise ValueError(f"database not found: {db}")
    verify_db(db)

    if target.startswith("file:"):
        dest = Path(target[5:])
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(db, dest)
        return f"file:{dest}"
    if target.startswith("drive:"):
        return _push_drive(db, target[6:] or "jejakgit/jejakgit.db")
    if target in ("catbox", "litterbox"):
        if not allow_public:
            raise ValueError(
                f"{target} is a public host; the DB exposes commit messages and author "
                "emails. Re-run with allow_public=True (CLI: --public) if that is fine.")
        return _push_anon(db, target)
    if target.startswith("s3://"):
        return _push_s3(db, target[5:])
    if target.startswith("gs://"):
        return _push_gcs(db, target[5:])
    if target.startswith("hf://"):
        return _push_hf(db, target[5:])
    raise ValueError(f"unknown target: {target}")


def pull_db(uri: str, db_path: str | Path) -> dict:
    """Fetch a DB from a URL or file: URI, then verify it before it is used."""
    dest = Path(db_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if uri.startswith("file:"):
        shutil.copy(Path(uri[5:]), dest)
    elif uri.startswith("http://") or uri.startswith("https://"):
        req = urllib.request.Request(uri, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as f:
            shutil.copyfileobj(resp, f)
    else:
        raise ValueError(f"cannot pull from: {uri}")
    stats = verify_db(dest)
    stats["path"] = str(dest)
    stats["sha256"] = sha256(dest)
    return stats
