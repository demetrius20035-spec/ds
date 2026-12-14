from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# ```python / ```py / ```python3, closing fence on its own line.
FENCE_RE = re.compile(
    r"^[ \t]{0,3}```[ \t]*(?:python3?|py)[ \t]*\r?\n(.*?)^[ \t]{0,3}```[ \t]*$",
    re.IGNORECASE | re.DOTALL | re.MULTILINE,
)
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}
COMMON_LIBS = ("matplotlib", "numpy", "pandas", "openpyxl", "docx", "PIL", "seaborn", "plotly")


@dataclass
class ArtifactRun:
    index: int
    code: str
    script_path: Path
    returncode: int
    stdout: str
    stderr: str
    new_files: list[Path] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def extract_python_blocks(markdown: str) -> list[str]:
    return [m.group(1).rstrip() + "\n" for m in FENCE_RE.finditer(markdown)]


def replace_python_blocks(markdown: str, replacements: dict[int, str]) -> str:
    """Replace the n-th python block (0-based) with given text; others stay."""
    counter = iter(range(10**6))

    def sub(m: re.Match) -> str:
        i = next(counter)
        return replacements.get(i, m.group(0))

    return FENCE_RE.sub(sub, markdown)


def available_libs() -> list[str]:
    return [name for name in COMMON_LIBS if importlib.util.find_spec(name) is not None]


def _snapshot(directory: Path) -> dict[Path, float]:
    out = {}
    for p in directory.rglob("*"):
        if p.is_file() and p.suffix != ".py" and "__pycache__" not in p.parts:
            out[p] = p.stat().st_mtime
    return out


def run_block(
    code: str,
    workdir: Path,
    name: str,
    index: int,
    *,
    timeout_s: int = 180,
    python_exe: str | None = None,
) -> ArtifactRun:
    """Run one script with CWD=workdir; report the files it created or changed."""
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "artifacts").mkdir(exist_ok=True)  # models love writing to artifacts/...
    path = workdir / f"{name}.py"
    path.write_text(code, encoding="utf-8")
    before = _snapshot(workdir)
    env = dict(os.environ, MPLBACKEND="Agg", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        proc = subprocess.run(
            [python_exe or sys.executable, path.name],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
        )
        rc, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        rc = -1
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        err = f"Timeout: скрипт работал дольше {timeout_s} с и был остановлен."
    after = _snapshot(workdir)
    new_files = sorted(p for p, m in after.items() if before.get(p) != m)
    return ArtifactRun(index, code, path, rc, out, err, new_files)


def run_blocks(
    blocks: list[str],
    workdir: Path,
    prefix: str,
    *,
    timeout_s: int = 180,
) -> list[ArtifactRun]:
    return [
        run_block(code, workdir, f"{prefix}_{i + 1:02d}", i, timeout_s=timeout_s)
        for i, code in enumerate(blocks)
    ]


def format_failures(runs: list[ArtifactRun]) -> str:
    parts: list[str] = []
    for n, r in enumerate(runs, start=1):
        parts.append(f"### Скрипт {n} (exit={r.returncode})")
        parts.append("```python\n" + r.code.rstrip() + "\n```")
        if r.stderr.strip():
            parts.append("Ошибка:\n```\n" + r.stderr.strip()[-3000:] + "\n```")
        elif r.stdout.strip():
            parts.append("Вывод:\n```\n" + r.stdout.strip()[-1500:] + "\n```")
    return "\n\n".join(parts)


def fix_prompt(failed: list[ArtifactRun]) -> str:
    libs = ", ".join(available_libs()) or "только стандартная библиотека"
    return (
        f"Эти скрипты упали при запуске (Python {sys.version_info.major}."
        f"{sys.version_info.minor}; доступны: {libs}).\n\n"
        f"{format_failures(failed)}\n\n"
        f"Верни исправленные скрипты: ровно {len(failed)} блок(а) ```python в том же "
        "порядке, каждый полностью, без пояснений. Файлы сохраняй в текущую папку. "
        "Последней строкой <<<END>>>"
    )
