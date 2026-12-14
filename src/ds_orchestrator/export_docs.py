from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def write_markdown(text: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _run(cmd: list[str], cwd: Path) -> None:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} exit={proc.returncode}: {proc.stderr.strip()[-800:]}")


def markdown_to_docx(md_path: Path, docx_path: Path) -> Path:
    """pandoc if available (tables, lists, images, code), otherwise python-docx."""
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("pandoc"):
        _run(
            [
                "pandoc", md_path.name, "-f", "markdown", "-o", str(docx_path.resolve()),
                "--resource-path", str(md_path.parent.resolve()),
            ],
            cwd=md_path.parent,
        )
        return docx_path
    return _docx_fallback(md_path, docx_path)


IMG_RE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")


def _docx_fallback(md_path: Path, docx_path: Path) -> Path:
    try:
        from docx import Document
        from docx.shared import Inches, Pt
    except ImportError as exc:
        raise RuntimeError(
            "Нет ни pandoc, ни python-docx: pip install -e \".[export]\" или поставьте pandoc"
        ) from exc

    doc = Document()
    lines = md_path.read_text(encoding="utf-8").splitlines()
    para: list[str] = []

    def flush() -> None:
        if para:
            doc.add_paragraph(_strip_inline(" ".join(s.strip() for s in para)))
            para.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].lstrip().startswith("```"):
                code.append(lines[i])
                i += 1
            p = doc.add_paragraph()
            run = p.add_run("\n".join(code))
            run.font.name = "Consolas"
            run.font.size = Pt(9)
        elif m := re.match(r"^(#{1,6})\s+(.*)", line):
            flush()
            doc.add_heading(_strip_inline(m.group(2)), level=min(len(m.group(1)), 4))
        elif m := IMG_RE.match(line.strip()):
            flush()
            img = (md_path.parent / m.group(2)).resolve()
            if img.exists() and img.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif"}:
                doc.add_picture(str(img), width=Inches(6))
            else:
                doc.add_paragraph(f"[{m.group(1) or img.name}]")
        elif m := re.match(r"^\s*([-*+]|\d+[.)])\s+(.*)", line):
            flush()
            style = "List Number" if m.group(1)[0].isdigit() else "List Bullet"
            doc.add_paragraph(_strip_inline(m.group(2)), style=style)
        elif line.strip().startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            if rows:
                width = max(len(r) for r in rows)
                table = doc.add_table(rows=len(rows), cols=width)
                table.style = "Table Grid"
                for r, row in enumerate(rows):
                    for c, val in enumerate(row):
                        table.cell(r, c).text = _strip_inline(val)
            continue
        elif not line.strip():
            flush()
        else:
            para.append(line)
        i += 1
    flush()
    doc.save(docx_path)
    return docx_path


def _strip_inline(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)


def _pdf_font() -> str:
    if env := os.environ.get("DS_PDF_FONT"):
        return env
    return "Times New Roman" if sys.platform == "win32" else "DejaVu Serif"


def make_pdf(md_path: Path, docx_path: Path | None, pdf_path: Path) -> Path | None:
    """LibreOffice (docx→pdf) or pandoc+xelatex/lualatex (Cyrillic needs a real font)."""
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    errors = []
    if soffice and docx_path and docx_path.exists():
        try:
            _run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir",
                 str(pdf_path.parent.resolve()), str(docx_path.resolve())],
                cwd=pdf_path.parent,
            )
            produced = pdf_path.parent / (docx_path.stem + ".pdf")
            if produced != pdf_path and produced.exists():
                produced.replace(pdf_path)
            return pdf_path
        except RuntimeError as exc:
            errors.append(str(exc))
    if shutil.which("pandoc"):
        for engine in ("xelatex", "lualatex"):
            if not shutil.which(engine):
                continue
            try:
                _run(
                    ["pandoc", md_path.name, "-o", str(pdf_path.resolve()),
                     f"--pdf-engine={engine}", "-V", f"mainfont={_pdf_font()}",
                     "-V", "geometry:margin=2cm",
                     "--resource-path", str(md_path.parent.resolve())],
                    cwd=md_path.parent,
                )
                return pdf_path
            except RuntimeError as exc:
                errors.append(str(exc))
    if errors:
        raise RuntimeError("; ".join(errors))
    return None
