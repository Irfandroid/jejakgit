"""Noise/docs classification (PRD F-01). Pure functions, no I/O."""
from __future__ import annotations

NOISE_BASENAMES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
    "Cargo.lock", "Gemfile.lock", "go.sum", "composer.lock",
    "Pipfile.lock", "uv.lock",
}
NOISE_SUFFIXES = (".lock", ".min.js", ".min.css", ".map", ".pb.go", "_pb2.py")
NOISE_DIRS = {"dist", "build", "vendor", "node_modules", ".venv", "__pycache__", ".git"}
DOC_SUFFIXES = (".md", ".rst")


def is_noise_path(path: str) -> bool:
    parts = path.split("/")
    if any(p in NOISE_DIRS for p in parts[:-1]):
        return True
    if parts[-1] in NOISE_BASENAMES:
        return True
    if path.endswith(NOISE_SUFFIXES):
        return True
    return ".generated." in path or path.endswith(".generated.ts")


def is_docs_path(path: str) -> bool:
    if path.startswith("docs/"):
        return True
    return path.endswith(DOC_SUFFIXES)


def is_test_path(path: str) -> bool:
    parts = path.split("/")
    return "test" in parts or "tests" in parts or parts[-1].startswith("test_")
