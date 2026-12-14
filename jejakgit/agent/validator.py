"""Deterministic citation guard: only hashes returned by retrieval may be cited."""
from __future__ import annotations

import re

HASH_RE = re.compile(r"\[([0-9a-fA-F]{7,40})\]")


def validate(answer: str, allowed: set[str]) -> dict:
    """Rewrite every [hash] to a valid retrieved hash or mark it invalid.

    A cited prefix matches only if it is a prefix of an allowed hash. Unknown
    hashes never reach the user; they are replaced with a visible marker.
    """
    allowed = {a.lower() for a in allowed}
    invalid: list[str] = []
    used: list[str] = []

    def repl(m: re.Match) -> str:
        cited = m.group(1).lower()
        for h in allowed:
            if h.startswith(cited):
                if h[:7] not in used:
                    used.append(h[:7])
                return f"[{h[:7]}]"
        invalid.append(cited)
        return "(sitasi tidak valid)"

    clean = HASH_RE.sub(repl, answer)
    return {"answer": clean, "citations": used, "invalid": invalid}
