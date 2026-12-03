"""Clean assistant output into speakable text before TTS.

The orchestrator writes markdown: * stars *, _ underscores _, ` code `, # titles,
(parens), « quotes », links, bullets. A TTS must not read those symbols aloud.
This module turns such text into plain speech, French-friendly.

Rule of thumb: keep the words, drop the scaffolding, read parenthetical content
as normal words (not "open parenthesis ... close parenthesis").
"""

from __future__ import annotations

import re

# ---- code fences and inline code --------------------------------------------
_FENCE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")

# ---- links and bare URLs -----------------------------------------------------
_MD_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")          # [label](url) -> label
_BARE_URL = re.compile(r"https?://\S+|www\.\S+")

# ---- emphasis / headings / bullets ------------------------------------------
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)   # "# Title" -> "Title"
_BOLD_IT = re.compile(r"(\*\*\*|\*\*|\*|___|__|_)(.+?)\1", re.DOTALL)  # **b** _i_ *i*
_STRIKE = re.compile(r"~~(.+?)~~")
_BULLET = re.compile(r"^\s{0,3}[-*+]\s+", re.MULTILINE)      # "- item" -> "item"
_NUM_BULLET = re.compile(r"^\s{0,3}\d+[.)]\s+", re.MULTILINE)  # "1. item" -> "item"
_RULE = re.compile(r"^\s*([-*_]\s*){3,}$", re.MULTILINE)     # horizontal rule

# ---- tables ----------------------------------------------------------------
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$", re.MULTILINE)


def _table_to_words(text: str) -> str:
    """A markdown table read row by row, cells joined by commas."""
    out = []
    for line in text.splitlines():
        if _TABLE_SEP.match(line):
            continue
        if line.count("|") >= 2:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            cells = [c for c in cells if c]
            if cells:
                out.append(" ; ".join(cells))
        else:
            out.append(line)
    return "\n".join(out)


def apply_pronunciation(text: str, table: dict | None) -> str:
    """Rewrite known terms to how they must be spoken (e.g. 'Ma Agent' -> 'M-A').
    Done on raw text, before markdown cleanup, so the spelling the TTS receives is ours."""
    if not table or not text:
        return text
    for term, spoken in table.items():
        if not term:
            continue
        text = re.sub(re.escape(term), spoken, text, flags=re.IGNORECASE)
    return text


def split_channels(text: str) -> tuple[str, str]:
    """Separate assistant output into (spoken, data).

    spoken = natural prose the voice reads aloud.
    data   = tables, code blocks and their ilk: shown in the message, NOT spoken.
    """
    if not text:
        return "", ""
    blocks: list[str] = []

    def grab(m):
        blocks.append(m.group(0))
        return "\n"

    t = text
    t = _FENCE.sub(grab, t)                 # fenced code
    # whole markdown tables: contiguous lines that contain '|'
    kept = []
    tbl: list[str] = []
    for line in t.splitlines():
        if line.count("|") >= 2:
            tbl.append(line)
        else:
            if tbl:
                blocks.append("\n".join(tbl)); tbl = []
            kept.append(line)
    if tbl:
        blocks.append("\n".join(tbl))
    spoken = "\n".join(kept)
    return speakable(spoken), "\n\n".join(b.strip() for b in blocks if b.strip())


def speakable(text: str, pronounce: dict | None = None) -> str:
    """Return plain, speakable French text from markdown-ish assistant output."""
    if not text:
        return ""
    t = apply_pronunciation(str(text), pronounce)

    t = _FENCE.sub(" ", t)                  # drop code blocks entirely
    t = _INLINE_CODE.sub(r"\1", t)          # inline code: keep the words
    t = _MD_LINK.sub(r"\1", t)              # [label](url) -> label
    t = _BARE_URL.sub(" ", t)               # drop bare urls
    t = _table_to_words(t)                  # tables -> readable rows
    t = _RULE.sub(" ", t)                   # --- horizontal rules
    t = _HEADING.sub("", t)                 # # Title -> Title
    t = _BULLET.sub("", t)                  # - item -> item
    t = _NUM_BULLET.sub("", t)              # 1. item -> item
    t = _STRIKE.sub(r"\1", t)               # ~~x~~ -> x
    # emphasis: repeat until stable (nested ** ** / _ _ )
    prev = None
    while prev != t:
        prev = t
        t = _BOLD_IT.sub(r"\2", t)

    # parentheses / brackets / braces: keep the content, drop the symbols
    # (do it after emphasis so the markers don't confuse pairing)
    t = re.sub(r"[()\[\]{}]", " ", t)

    # typographic quotes and arrows: drop the glyphs, keep the words
    t = re.sub(r"[«»“”„‟]", " ", t)
    t = t.replace("→", " vers ").replace("←", " ").replace("=>", " ").replace("->", " ")
    t = t.replace("…", "...")
    t = t.replace("\u00a0", " ")            # nbsp -> space

    # collapse leftover stray symbols that a voice should never say
    t = re.sub(r"[*_#`|~^\\]", " ", t)

    # whitespace tidy: single spaces, keep paragraph breaks bounded
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def split_sentences(text: str, max_len: int = 220) -> list[str]:
    """Split speakable text into sentence-ish chunks for streaming TTS.

    Splits on . ! ? and … keeping the punctuation, then hard-splits any chunk
    longer than max_len on the nearest space, so no chunk starves the TTS.
    """
    t = speakable(text)
    if not t:
        return []
    # keep the delimiter with the sentence
    parts = re.split(r"(?<=[.!?…])\s+", t)
    chunks: list[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        while len(p) > max_len:
            cut = p.rfind(" ", 0, max_len)
            if cut <= 0:
                cut = max_len
            chunks.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            chunks.append(p)
    return chunks
