"""Deterministic project map — a cheap, 0-token inventory of what is WHERE.

Most of an agent's wasted turns are exploration chains (ls -> find -> cat -> grep) to locate
a file or a symbol. This module walks the tree ONCE, in pure stdlib (no tree-sitter, no
ctags), and extracts a compact structural fingerprint per file:
  - .py   : defs/classes + their line number (via the stdlib `ast`)
  - .yaml : top-level keys + line count
  - .md   : heading outline + line count
  - other : size + line count + first line (so .dat/.txt/.jsonl are not invisible)
Entries are then filtered by the existing reranker against the task, so the worker receives
only the 10-15 most relevant lines and can go straight to the right file + line range.
"""
import ast
import os
import re

from . import rerank

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
              ".mypy_cache", ".pytest_cache", ".hermes", "cmd_out", "graphify-out", "cache",
              "target", ".cache", "coverage"}
_MAX_FILES = 4000
_MAX_DEPTH = 8
_MAX_BYTES = 512 * 1024          # skip huge files
_CACHE = {}                      # root -> (timestamp, entries)
_CACHE_TTL = 30                  # seconds


def _lines_of(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(_MAX_BYTES)
    except OSError:
        return None
    return head.decode("utf-8", "replace")


def _py_symbols(text):
    """(symbols, nlines): top-level + class-level def/class names with their line number."""
    try:
        tree = ast.parse(text)
    except Exception:
        return [], text.count("\n") + 1
    syms = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "def"
            syms.append((node.name, kind, node.lineno))
    syms.sort(key=lambda s: s[2])
    return syms, text.count("\n") + 1


def _yaml_keys(text):
    keys = []
    for ln in text.splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):", ln)
        if m:
            keys.append(m.group(1))
    return keys, text.count("\n") + 1


def _md_headings(text):
    heads = []
    for ln in text.splitlines():
        m = re.match(r"^(#{1,3})\s+(.+)$", ln)
        if m:
            heads.append(m.group(2).strip()[:60])
    return heads, text.count("\n") + 1


_MAP_EXTS = {".py", ".yaml", ".yml", ".md", ".jsonl", ".json", ".txt", ".dat", ".log"}


def _entry(relpath, path):
    ext = os.path.splitext(path)[1].lower()
    if ext not in _MAP_EXTS:          # skip binary/media BEFORE reading (big perf win)
        return None
    text = _lines_of(path)
    if text is None:
        return None
    if ext == ".py":
        syms, n = _py_symbols(text)
        if not syms:
            return None                       # no symbols -> not useful in the map
        body = ", ".join("%s:%d" % (name, line) for name, _k, line in syms[:12])
        return "%s (%d lignes) — %s" % (relpath, n, body)
    if ext in (".yaml", ".yml"):
        keys, n = _yaml_keys(text)
        if not keys:
            return None
        return "%s (%d lignes) — clés: %s" % (relpath, n, ", ".join(keys[:12]))
    if ext == ".md":
        heads, n = _md_headings(text)
        return "%s (%d lignes) — %s" % (relpath, n, " | ".join(heads[:8]) if heads else "texte")
    if ext in (".jsonl", ".json", ".txt", ".dat", ".log"):
        n = text.count("\n") + 1
        first = (text.splitlines()[0][:60] if text.strip() else "")
        return "%s (%d lignes) — %s" % (relpath, n, first)
    return None


def build_map(root=".", max_files=_MAX_FILES, max_depth=_MAX_DEPTH):
    """Walk `root` and return a list of compact per-file entries (strings).
    Cached per root for _CACHE_TTL s so back-to-back worker spawns on the same project don't
    re-walk the tree."""
    import time
    root = os.path.abspath(root)
    now = time.time()
    hit = _CACHE.get(root)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_depth = dirpath[len(root):].count(os.sep)
        if rel_depth > max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if len(entries) >= max_files:
                break
            path = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(path) > _MAX_BYTES:
                    continue
            except OSError:
                continue
            rel = os.path.relpath(path, root)
            e = _entry(rel, path)
            if e:
                entries.append(e)
        if len(entries) >= max_files:
            break
    _CACHE[root] = (now, entries)
    return entries


def relevant(task, root=".", n=12):
    """Build the map and let the reranker pick the `n` most relevant entries for `task`.
    Falls back to the first `n` entries if reranking is unavailable."""
    entries = build_map(root)
    if not entries:
        return []
    try:
        ranked = rerank.rerank(task, entries) if task else []
    except Exception:
        ranked = []
    if ranked:
        picked = [entries[i] for i, _score in ranked[:n] if 0 <= i < len(entries)]
        if picked:
            return picked
    return entries[:n]
