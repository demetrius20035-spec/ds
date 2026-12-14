from __future__ import annotations

from pathlib import Path


def write_markdown(text: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def markdown_to_docx(md_path: Path, docx_path: Path) -> Path:
    """Minimal MD→DOCX. Requires python-docx; plain paragraphs only (каркас)."""
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError(
            "Установите python-docx: pip install python-docx"
        ) from exc

    text = md_path.read_text(encoding="utf-8")
    doc = Document()
    for block in text.split("\n\n"):
        line = block.strip()
        if not line:
            continue
        if line.startswith("# "):
            doc.add_heading(line[2:].strip(), level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:].strip(), level=2)
        elif line.startswith("### "):
            doc.add_heading(line[4:].strip(), level=3)
        else:
            doc.add_paragraph(line)
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(docx_path)
    return docx_path


def try_pandoc_pdf(md_path: Path, pdf_path: Path) -> Path | None:
    """Optional PDF via pandoc if installed on PATH."""
    import shutil
    import subprocess

    if not shutil.which("pandoc"):
        return None
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["pandoc", str(md_path), "-o", str(pdf_path)],
        check=True,
    )
    return pdf_path
