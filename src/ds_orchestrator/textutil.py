"""Pure text helpers: markers, truncation detection, stitching chunks, headings."""

from __future__ import annotations

import re

from .config import CONTINUE_MARKER_PREFIX, END_MARKER

CONTINUE_RE = re.compile(r"<<<\s*CONTINUE\b([^>]*)>>>", re.I | re.S)
END_RE = re.compile(r"<<<\s*END\s*>>>", re.I)
FENCE_LINE_RE = re.compile(r"^\s{0,3}(```|~~~)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_CONTINUE_PREAMBLE_RE = re.compile(
    r"^\s*(\*\*)?\s*(продолж\w*|continu\w*|далее|итак)[^\n]{0,80}:\s*(\*\*)?\s*\n",
    re.I,
)


def has_end(text: str) -> bool:
    """END marker near the end of the text (a quote of it mid-answer does not count)."""
    return bool(END_RE.search(text.rstrip()[-300:]))


def parse_continue(text: str) -> dict[str, str] | None:
    m = CONTINUE_RE.search(text)
    if not m:
        return None
    raw = m.group(1)
    out: dict[str, str] = {}
    for key in ("id", "next"):
        km = re.search(rf'{key}\s*=\s*"([^"]*)"', raw) or re.search(rf"{key}\s*=\s*(\S+)", raw)
        if km:
            out[key] = km.group(1)
    return out


def strip_markers(text: str) -> str:
    text = END_RE.sub("", text)
    text = CONTINUE_RE.sub("", text)
    # half-written marker at the very end of a cut-off chunk
    text = re.sub(r"<<<\s*(CONT\w*|END)?[^>\n]*$", "", text.rstrip(), flags=re.I)
    return text.strip()


def open_fence(text: str) -> bool:
    """True if the text ends inside an unclosed ``` code block."""
    inside = False
    for line in text.splitlines():
        if FENCE_LINE_RE.match(line):
            inside = not inside
    return inside


def looks_truncated(text: str, min_len: int = 800) -> bool:
    """Heuristic for 'the answer was cut off' when the model gave no marker."""
    if CONTINUE_MARKER_PREFIX in text.upper():
        return True
    t = strip_markers(text).rstrip()
    if not t:
        return False
    if open_fence(t):
        return True
    if len(t) < min_len:
        return False
    last = t.splitlines()[-1].strip()
    # Structural endings: table row, closing fence, heading, list item, quote, rule.
    if re.match(r"^(\||```|~~~|#|>|---|\*\*\*)", last) or last.endswith("|"):
        return False
    if re.match(r"^([-*+]|\d+[.)])\s", last):
        return False
    return last[-1] not in ".!?…»\"')]*`$"


def merge_chunks(prev: str, nxt: str, window: int = 400) -> str:
    """Append a continuation chunk to the text gathered so far."""
    prev = strip_markers(prev)
    nxt = strip_markers(nxt)
    if not prev:
        return nxt
    if not nxt:
        return prev
    in_code = open_fence(prev)
    nxt = _CONTINUE_PREAMBLE_RE.sub("", nxt, count=1)
    if in_code:
        # Models usually reopen the code block when asked to continue.
        lines = nxt.splitlines()
        if lines and FENCE_LINE_RE.match(lines[0]):
            nxt = "\n".join(lines[1:])
    stripped = _strip_overlap(prev, nxt, window)
    if not stripped.strip():
        return prev
    if stripped != nxt:  # exact overlap found: the rest continues prev verbatim
        return prev + stripped
    if in_code:
        sep = "\n"
    elif prev[-1:].isalnum() or prev[-1:] in ",;-(":
        sep = " " if nxt[:1].islower() else "\n\n"
    else:
        sep = "\n\n"
    return prev.rstrip("\n") + sep + nxt.lstrip("\n")


def _strip_overlap(prev: str, nxt: str, window: int) -> str:
    """Drop the beginning of nxt that repeats the tail of prev.

    A repeat right at the start may be short; one found further in must be long,
    otherwise a common phrase could cut real text.
    """
    tail = prev[-window:]
    head = nxt[: window + 200]
    for size in range(len(tail), 7, -1):
        piece = tail[-size:]
        if head.startswith(piece) and (size >= 12 or not piece[:1].isalnum() or " " in piece):
            return nxt[size:]
        if size >= 40:
            idx = head.find(piece)
            if 0 < idx < 200:
                return nxt[idx + size :]
    return nxt


def normalize_chapter(md: str, min_level: int = 3) -> str:
    """Drop the model's own top heading and push the rest below the chapter heading."""
    lines = md.strip().splitlines()
    # leading H1/H2 is almost always the chapter title repeated
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is not None:
        m = HEADING_RE.match(lines[first].strip())
        if m and len(m.group(1)) <= 2:
            lines = lines[first + 1 :]

    levels = []
    inside = False
    for line in lines:
        if FENCE_LINE_RE.match(line):
            inside = not inside
            continue
        if not inside:
            m = HEADING_RE.match(line)
            if m:
                levels.append(len(m.group(1)))
    shift = (min_level - min(levels)) if levels and min(levels) < min_level else 0
    if not shift:
        return "\n".join(lines).strip()

    out = []
    inside = False
    for line in lines:
        if FENCE_LINE_RE.match(line):
            inside = not inside
        elif not inside:
            m = HEADING_RE.match(line)
            if m:
                line = "#" * min(6, len(m.group(1)) + shift) + " " + m.group(2)
        out.append(line)
    return "\n".join(out).strip()


__all__ = [
    "END_MARKER",
    "has_end",
    "looks_truncated",
    "merge_chunks",
    "normalize_chapter",
    "open_fence",
    "parse_continue",
    "strip_markers",
]
