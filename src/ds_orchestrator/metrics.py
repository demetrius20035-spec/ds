"""Measuring the glued text, quotas, «# ФАЙЛ:» blocks and «ДОПОЛНЕНИЕ К §N» inserts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textutil import FENCE_OPEN_RE, FILE_HEAD_RE, HEADING_RE

WORD_RE = re.compile(r"[^\W\d_](?:[\w'’-]*\w)?")
DISPLAY_MATH_RE = re.compile(r"\$\$.+?\$\$", re.S)
INLINE_MATH_RE = re.compile(r"(?<!\$)\$(?!\$)[^$\n]+?\$")
IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$", re.M)
STATEMENT_RE = re.compile(
    r"\*\*(Лемма|Теорема|Утверждение|Предложение|Следствие|Lemma|Theorem|Proposition)"
    r"\s+\d+(\.\d+)*\.?\*\*",
    re.I,
)
DEFINITION_RE = re.compile(r"\*\*(Определение|Definition)\s+\d+(\.\d+)*\.?\*\*", re.I)
ALGORITHM_RE = re.compile(r"\*\*(Алгоритм|Algorithm)\s+\d+(\.\d+)*\.?\*\*", re.I)
ADDITION_RE = re.compile(r"^#{1,4}\s*(?:ДОПОЛНЕНИЕ|ADDENDUM)\s+К?\s*(.+?)\s*$", re.I | re.M)

COUNT_KEYS = (
    "words", "formulas", "tables", "images", "png", "gif",
    "statements", "definitions", "algorithms", "bib",
)


# ---------------------------------------------------------------- code fences
def _iter_lines_outside_code(md: str):
    """Yield (line, inside_code) with proper fence matching."""
    current: str | None = None
    for line in md.splitlines():
        m = FENCE_OPEN_RE.match(line)
        if m:
            fence, lang = m.group(1), m.group(2)
            if current is None:
                current = fence
                yield line, True
                continue
            if fence[0] == current[0] and len(fence) >= len(current) and not lang:
                current = None
                yield line, True
                continue
        yield line, current is not None


def strip_code(md: str) -> str:
    return "\n".join(line for line, code in _iter_lines_outside_code(md) if not code)


# ---------------------------------------------------------------- «# ФАЙЛ:» blocks
@dataclass
class FileBlock:
    name: str
    lang: str
    content: str
    closed: bool = True


def split_files(md: str) -> tuple[str, list[FileBlock]]:
    """Cut «# ФАЙЛ: `name`» + fenced block out of the answer.

    Returns (text without the blocks, blocks). An unclosed block (cut-off answer)
    runs to the end; a header without a fence takes text up to the next header.
    """
    lines = md.splitlines()
    rest: list[str] = []
    files: list[FileBlock] = []
    i = 0
    while i < len(lines):
        m = FILE_HEAD_RE.match(lines[i].strip())
        if not m:
            rest.append(lines[i])
            i += 1
            continue
        name = m.group(1).strip()
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        fm = FENCE_OPEN_RE.match(lines[j]) if j < len(lines) else None
        if fm:
            fence = fm.group(1)
            k = j + 1
            content: list[str] = []
            closed = False
            while k < len(lines):
                s = lines[k].strip()
                if s and set(s) == {fence[0]} and len(s) >= len(fence):
                    closed = True
                    break
                content.append(lines[k])
                k += 1
            files.append(FileBlock(name, fm.group(2), "\n".join(content).strip("\n"), closed))
            i = k + 1
        else:
            k = j
            content = []
            while k < len(lines) and not FILE_HEAD_RE.match(lines[k].strip()):
                content.append(lines[k])
                k += 1
            files.append(FileBlock(name, "", "\n".join(content).strip("\n"), False))
            i = k
    return "\n".join(rest).strip(), files


def document_body(md: str, document_file: str | None = None) -> tuple[str, list[FileBlock]]:
    """Text that goes into the document, plus the other files.

    If the answer wraps the article into «# ФАЙЛ: статья.md», the body is the
    content of that file (all .md files except README when no name is given);
    an answer with only code files contributes nothing to the document.
    """
    rest, files = split_files(md)
    if not files:
        return md.strip(), []

    def is_doc(f: FileBlock) -> bool:
        if document_file:
            return f.name == document_file
        return f.name.lower().endswith(".md") and not f.name.lower().startswith("readme")

    doc = [f for f in files if is_doc(f)]
    others = [f for f in files if not is_doc(f)]
    body = "\n\n".join(f.content for f in doc).strip()
    return body, others


# ---------------------------------------------------------------- measuring
def count_words(md: str) -> int:
    text = strip_code(md)
    text = DISPLAY_MATH_RE.sub(" ", text)
    text = INLINE_MATH_RE.sub(" x ", text)
    text = IMAGE_RE.sub(" ", text)
    text = re.sub(r"\]\([^)]*\)", "]", text)  # link targets
    return len(WORD_RE.findall(text))


def counts(md: str) -> dict[str, int]:
    text = strip_code(md)
    images = [m.group(1).lower() for m in IMAGE_RE.finditer(text)]
    return {
        "words": count_words(md),
        "formulas": len(DISPLAY_MATH_RE.findall(text)),
        "tables": len(TABLE_SEP_RE.findall(text)),
        "images": len(images),
        "png": sum(i.endswith(".png") for i in images),
        "gif": sum(i.endswith(".gif") for i in images),
        "statements": len(STATEMENT_RE.findall(text)),
        "definitions": len(DEFINITION_RE.findall(text)),
        "algorithms": len(ALGORITHM_RE.findall(text)),
        "bib": _bib_entries(text),
    }


def _bib_entries(text: str) -> int:
    best = 0
    for sec in sections(text, level=3):
        if re.search(r"литератур|источник|references|bibliograph", sec.title, re.I):
            n = len(re.findall(r"^\s*(\d+[.)]|\[\d+\]|[-*])\s+\S", sec.text, re.M))
            best = max(best, n)
    return best


@dataclass
class Section:
    title: str
    level: int
    text: str
    start: int = 0  # line index of the heading (or 0 for the preamble)
    end: int = 0  # line index after the section
    words: int = field(init=False, default=0)

    def __post_init__(self) -> None:
        self.words = count_words(self.text)


def sections(md: str, level: int = 2) -> list[Section]:
    """Split by headings of level <= `level` (outside code)."""
    lines = md.splitlines()
    bounds: list[tuple[int, int, str]] = []
    for i, (line, code) in enumerate(_iter_lines_outside_code(md)):
        if code:
            continue
        m = HEADING_RE.match(line)
        if m and len(m.group(1)) <= level:
            bounds.append((i, len(m.group(1)), m.group(2).strip()))
    out: list[Section] = []
    first = bounds[0][0] if bounds else len(lines)
    if "\n".join(lines[:first]).strip():
        out.append(Section("", 0, "\n".join(lines[:first]), 0, first))
    for n, (i, lvl, title) in enumerate(bounds):
        end = len(lines)
        for j, lvl2, _ in bounds[n + 1 :]:
            if lvl2 <= lvl:
                end = j
                break
        # body stops at the next heading of any measured level
        body_end = bounds[n + 1][0] if n + 1 < len(bounds) else len(lines)
        out.append(Section(title, lvl, "\n".join(lines[i + 1 : body_end]), i, end))
    return out


def outline(md: str, level: int = 3, with_words: bool = False) -> list[str]:
    secs = [s for s in sections(md, level) if s.title]
    return [
        f"{'#' * s.level} {s.title}" + (f" — {s.words} слов" if with_words else "")
        for s in secs
    ]


def image_names(md: str) -> list[str]:
    seen: list[str] = []
    for m in IMAGE_RE.finditer(md):
        name = m.group(1).rsplit("/", 1)[-1]
        if name not in seen:
            seen.append(name)
    return seen


# ---------------------------------------------------------------- quotas
def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("§", "").replace("*", "")).strip().lower()


def section_matches(title: str, key: str) -> bool:
    """«1» / «1.» / «§1» match «1. Введение» (not «10.»); other keys match a substring."""
    t, k = _norm(title), _norm(key)
    num = re.match(r"^(\d+(?:\.\d+)*)\.?(\s|$)", k)
    if num:
        return bool(re.match(rf"^{re.escape(num.group(1))}(\.|\s|$)(?!\d)", t))
    return bool(k) and k in t


@dataclass
class Report:
    totals: dict[str, int]
    sections: list[Section]
    deficits: list[str]

    def table(self) -> str:
        rows = ["| Раздел | Слов |", "|---|---:|"]
        rows += [f"| {s.title or '(до первого заголовка)'} | {s.words} |" for s in self.sections]
        rows += ["", "| Метрика | Значение |", "|---|---:|"]
        rows += [f"| {k} | {v} |" for k, v in self.totals.items()]
        if self.deficits:
            rows += ["", "**Дефициты:**", ""] + [f"- {d}" for d in self.deficits]
        return "\n".join(rows)


def measure(md: str, quotas: dict | None = None) -> Report:
    quotas = quotas or {}
    level = int(quotas.get("section_level", 2))
    secs = sections(md, level)
    totals = counts(md)
    deficits: list[str] = []
    if quotas.get("total_words") and totals["words"] < int(quotas["total_words"]):
        deficits.append(f"всего слов={totals['words']} нужно ≥{quotas['total_words']}")
    for key, need in (quotas.get("sections") or {}).items():
        found = [s for s in secs if s.title and section_matches(s.title, str(key))]
        if not found:
            deficits.append(f"раздел «{key}» отсутствует, нужно ≥{need} слов")
        elif found[0].words < int(need):
            deficits.append(f"§{found[0].title}={found[0].words} нужно ≥{need}")
    if quotas.get("min_section_words"):
        floor = int(quotas["min_section_words"])
        for s in secs:
            if s.title and s.words < floor and not any(
                section_matches(s.title, str(k)) for k in (quotas.get("sections") or {})
            ):
                deficits.append(f"§{s.title}={s.words} нужно ≥{floor}")
    for key, need in (quotas.get("counts") or {}).items():
        have = totals.get(key)
        if have is None:
            raise ValueError(f"quotas.counts: неизвестная метрика {key!r}; есть {COUNT_KEYS}")
        if have < int(need):
            deficits.append(f"{key}={have} нужно ≥{need}")
    return Report(totals, secs, deficits)


# ---------------------------------------------------------------- «ДОПОЛНЕНИЕ К §N»
def parse_additions(md: str) -> list[tuple[str, str]]:
    """[(section key, text)] from «### ДОПОЛНЕНИЕ К §N» blocks; text without the header."""
    md = md.strip()
    found = list(ADDITION_RE.finditer(md))
    if not found:
        return []
    out = []
    for n, m in enumerate(found):
        end = found[n + 1].start() if n + 1 < len(found) else len(md)
        key = re.sub(r"^(к|to)\s+", "", m.group(1).strip(), flags=re.I).strip(" :*§")
        out.append((key, md[m.end() : end].strip()))
    return out


def new_sections(md: str) -> list[tuple[str, str]]:
    """Whole «## N. Title» sections written outside ДОПОЛНЕНИЕ blocks: [(title, text)]."""
    md = ADDITION_RE.split(md)[0] if ADDITION_RE.search(md) else md
    out = []
    for sec in sections(md, 2):
        if sec.title and sec.level == 2:
            out.append((sec.title, f"## {sec.title}\n\n{sec.text.strip()}"))
    return out


def section_number(title: str) -> float | None:
    m = re.match(r"^\s*§?\s*(\d+)(?:\.(\d+))?", title)
    if not m:
        return None
    return float(f"{m.group(1)}.{m.group(2) or 0}")


def insert_section_in_order(md: str, title: str, text: str) -> str | None:
    """Put a missing «## N. …» after the last section numbered below N; None if none here."""
    n = section_number(title)
    if n is None:
        return None
    lines = md.splitlines()
    best = None
    for sec in sections(md, 2):
        k = section_number(sec.title) if sec.title else None
        if k is not None and k < n and (best is None or k >= best[0]):
            best = (k, sec.end)
    if best is None:
        return None
    end = best[1]
    return "\n".join(lines[:end] + ["", text.strip(), ""] + lines[end:]).strip() + "\n"


def insert_into_section(md: str, key: str, addition: str, level: int = 3) -> str | None:
    """Insert text at the end of the matching section; None if there is no such section."""
    lines = md.splitlines()
    for sec in sections(md, level):
        if sec.title and section_matches(sec.title, key):
            end = sec.end
            while end > sec.start + 1 and not lines[end - 1].strip():
                end -= 1
            new = lines[:end] + ["", addition.strip(), ""] + lines[end:]
            return "\n".join(new).strip() + "\n"
    return None
