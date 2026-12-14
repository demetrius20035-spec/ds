from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


FENCE_RE = re.compile(
    r"```(?:python|py)\s*\n(.*?)```",
    re.IGNORECASE | re.DOTALL,
)


@dataclass
class ArtifactRun:
    script_path: Path
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def extract_python_blocks(markdown: str) -> list[str]:
    return [m.group(1).strip() + "\n" for m in FENCE_RE.finditer(markdown)]


def save_and_run_blocks(
    markdown: str,
    artifacts_dir: Path,
    *,
    prefix: str = "gen",
    python_exe: str | None = None,
) -> list[ArtifactRun]:
    """Extract ```python``` fences, write to artifacts/, execute with CWD=artifacts parent."""
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    blocks = extract_python_blocks(markdown)
    runs: list[ArtifactRun] = []
    exe = python_exe or sys.executable
    root = artifacts_dir.parent

    for i, code in enumerate(blocks, start=1):
        path = artifacts_dir / f"{prefix}_{i:02d}.py"
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [exe, str(path)],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        runs.append(
            ArtifactRun(
                script_path=path,
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
            )
        )
    return runs


def format_failures(runs: list[ArtifactRun]) -> str:
    lines: list[str] = []
    for r in runs:
        if r.ok:
            continue
        lines.append(f"Script: {r.script_path}")
        lines.append(f"exit={r.returncode}")
        if r.stdout.strip():
            lines.append("--- stdout ---")
            lines.append(r.stdout[-4000:])
        if r.stderr.strip():
            lines.append("--- stderr ---")
            lines.append(r.stderr[-4000:])
        lines.append("")
    return "\n".join(lines).strip()
