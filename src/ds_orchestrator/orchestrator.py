from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from rich.console import Console

from .artifacts import format_failures, save_and_run_blocks
from .browser import firefox_context, looks_logged_in
from .config import Settings
from .deepseek import DeepSeekWebClient
from .export_docs import markdown_to_docx, try_pandoc_pdf, write_markdown

console = Console()


@dataclass
class Chapter:
    id: str
    title: str
    prompt: str
    status: str = "pending"  # pending|done|error
    response_path: str | None = None
    continues_used: int = 0
    error: str | None = None


@dataclass
class JobState:
    name: str
    chapters: list[Chapter] = field(default_factory=list)
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "updated_at": self.updated_at,
            "chapters": [asdict(c) for c in self.chapters],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> JobState:
        chapters = [Chapter(**c) for c in data.get("chapters", [])]
        return cls(
            name=data["name"],
            chapters=chapters,
            updated_at=data.get("updated_at", ""),
        )


def load_brief(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def state_path(settings: Settings, name: str) -> Path:
    return settings.work_dir / name / "state.json"


def save_state(settings: Settings, state: JobState) -> None:
    state.updated_at = datetime.now(timezone.utc).isoformat()
    path = state_path(settings, state.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(state.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_or_create_state(settings: Settings, brief: dict[str, Any]) -> JobState:
    name = brief["name"]
    path = state_path(settings, name)
    if path.exists():
        return JobState.from_dict(json.loads(path.read_text(encoding="utf-8")))
    chapters = [
        Chapter(
            id=ch["id"],
            title=ch["title"],
            prompt=ch["prompt"],
        )
        for ch in brief["chapters"]
    ]
    return JobState(name=name, chapters=chapters)


def run_brief(brief_path: Path, settings: Settings | None = None) -> Path:
    settings = settings or Settings.from_env()
    settings.ensure_dirs()
    brief = load_brief(brief_path)
    state = load_or_create_state(settings, brief)
    job_dir = settings.work_dir / state.name
    job_dir.mkdir(parents=True, exist_ok=True)

    with firefox_context(settings) as (_pw, _ctx, page):
        client = DeepSeekWebClient(page, settings)
        client.open_chat(new_chat=True)
        if not looks_logged_in(page):
            raise RuntimeError(
                "Нет сессии DeepSeek. Закройте этот процесс и выполните: ds-login"
            )

        for chapter in state.chapters:
            if chapter.status == "done":
                console.print(f"[dim]skip[/dim] {chapter.id}: {chapter.title}")
                continue

            console.print(f"[bold cyan]→[/bold cyan] {chapter.id}: {chapter.title}")
            topic = brief.get("topic", state.name)
            prompt = (
                f"Тема проекта: {topic}\n"
                f"Глава: {chapter.title} (id={chapter.id})\n\n"
                f"{chapter.prompt}\n\n"
                "Пиши развёрнуто по-русски в Markdown."
            )
            try:
                turn = client.ask(prompt)
                out = job_dir / f"{chapter.id}.md"
                write_markdown(turn.response, out)
                chapter.response_path = str(out)
                chapter.continues_used = turn.continues_used
                chapter.status = "done"
                chapter.error = None

                runs = save_and_run_blocks(
                    turn.response,
                    settings.artifacts_dir / state.name,
                    prefix=chapter.id,
                )
                failed = [r for r in runs if not r.ok]
                if failed:
                    feedback = format_failures(failed)
                    console.print(
                        f"[yellow]Артефакты с ошибками — просим модель исправить[/yellow]"
                    )
                    fix = client.ask(
                        "Исправь скрипты по traceback. Верни только исправленные "
                        f"```python``` блоки.\n\n{feedback}",
                        with_contract=True,
                    )
                    save_and_run_blocks(
                        fix.response,
                        settings.artifacts_dir / state.name,
                        prefix=f"{chapter.id}_fix",
                    )
            except Exception as exc:
                chapter.status = "error"
                chapter.error = str(exc)
                save_state(settings, state)
                raise
            finally:
                save_state(settings, state)

    # Assemble final markdown
    parts: list[str] = [f"# {brief.get('title', state.name)}\n"]
    for chapter in state.chapters:
        if chapter.response_path and Path(chapter.response_path).exists():
            parts.append(f"## {chapter.title}\n")
            parts.append(Path(chapter.response_path).read_text(encoding="utf-8"))
            parts.append("")
    assembled = "\n\n".join(parts)
    md_out = settings.out_dir / f"{state.name}.md"
    write_markdown(assembled, md_out)

    docx_out = settings.out_dir / f"{state.name}.docx"
    try:
        markdown_to_docx(md_out, docx_out)
        console.print(f"[green]DOCX[/green] {docx_out}")
    except RuntimeError as exc:
        console.print(f"[yellow]DOCX пропущен:[/yellow] {exc}")

    pdf = try_pandoc_pdf(md_out, settings.out_dir / f"{state.name}.pdf")
    if pdf:
        console.print(f"[green]PDF[/green] {pdf}")
    else:
        console.print("[dim]pandoc не найден — PDF пропущен[/dim]")

    console.print(f"[bold green]Готово:[/bold green] {md_out}")
    return md_out
