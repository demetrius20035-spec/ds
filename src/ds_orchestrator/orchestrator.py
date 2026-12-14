from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from rich.console import Console

from .artifacts import (
    IMAGE_EXT,
    ArtifactRun,
    extract_python_blocks,
    fix_prompt,
    replace_python_blocks,
    run_blocks,
)
from .browser import dump_debug, open_page
from .chat_client import NotLoggedIn, WebChatClient
from .config import Settings
from .export_docs import make_pdf, markdown_to_docx, write_markdown
from .providers import ProviderSpec, get_provider
from .textutil import normalize_chapter

console = Console()

DEFAULT_INSTRUCTIONS = "Пиши развёрнуто, по-русски, в Markdown."


@dataclass
class Chapter:
    id: str
    title: str
    prompt: str
    prompt_hash: str = ""
    status: str = "pending"  # pending | done | error
    response_path: str | None = None
    final_path: str | None = None
    continues_used: int = 0
    complete: bool = True
    files: list[str] = field(default_factory=list)
    artifact_errors: list[str] = field(default_factory=list)
    error: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Chapter:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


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
        return cls(
            name=data["name"],
            chapters=[Chapter.from_dict(c) for c in data.get("chapters", [])],
            updated_at=data.get("updated_at", ""),
        )


def _hash(text: str) -> str:
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:12]


def load_brief(path: Path) -> dict[str, Any]:
    brief = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for key in ("name", "chapters"):
        if key not in brief:
            raise ValueError(f"{path}: нет обязательного поля '{key}'")
    ids = [str(ch["id"]) for ch in brief["chapters"]]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: id глав повторяются")
    return brief


def state_path(settings: Settings, name: str) -> Path:
    return settings.work_dir / name / "state.json"


def save_state(settings: Settings, state: JobState) -> None:
    state.updated_at = datetime.now(UTC).isoformat()
    path = state_path(settings, state.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_or_create_state(
    settings: Settings, brief: dict[str, Any], *, restart: bool = False
) -> JobState:
    """State follows the brief: new chapters are added, changed prompts are redone."""
    name = brief["name"]
    path = state_path(settings, name)
    old: dict[str, Chapter] = {}
    if path.exists() and not restart:
        old = {c.id: c for c in JobState.from_dict(json.loads(path.read_text("utf-8"))).chapters}
    chapters = []
    for ch in brief["chapters"]:
        cid, title, prompt = str(ch["id"]), ch.get("title", str(ch["id"])), ch["prompt"]
        h = _hash(prompt)
        prev = old.get(cid)
        if prev and (prev.prompt_hash in ("", h)):
            prev.title, prev.prompt, prev.prompt_hash = title, prompt, h
            chapters.append(prev)
        else:
            chapters.append(Chapter(id=cid, title=title, prompt=prompt, prompt_hash=h))
    return JobState(name=name, chapters=chapters)


def build_prompt(brief: dict[str, Any], state: JobState, chapter: Chapter) -> str:
    topic = brief.get("topic", state.name)
    outline = "\n".join(
        f"{'→' if c.id == chapter.id else ' '} {i}. {c.title}"
        for i, c in enumerate(state.chapters, start=1)
    )
    instructions = brief.get("instructions", DEFAULT_INSTRUCTIONS)
    return (
        f"Документ: {brief.get('title', state.name)}\n"
        f"Тема: {topic}\n"
        f"План документа:\n{outline}\n\n"
        f"Сейчас пишем только главу «{chapter.title}». Другие главы не пиши, "
        f"заголовок главы не повторяй.\n\n"
        f"{chapter.prompt.strip()}\n\n{instructions}"
    )


def _process_artifacts(
    client: WebChatClient,
    settings: Settings,
    state: JobState,
    chapter: Chapter,
    markdown: str,
    keep_code: bool,
) -> str:
    """Run python blocks, ask the model to fix failures, embed produced files."""
    blocks = extract_python_blocks(markdown)
    if not blocks or not settings.run_artifacts:
        return markdown
    workdir = settings.artifacts_dir / state.name / chapter.id
    runs: list[ArtifactRun] = run_blocks(
        blocks, workdir, chapter.id, timeout_s=settings.artifact_timeout_s
    )
    for attempt in range(1, settings.artifact_fix_attempts + 1):
        failed = [r for r in runs if not r.ok]
        if not failed:
            break
        console.print(
            f"  [yellow]{len(failed)} скрипт(ов) упало — прошу исправить "
            f"(попытка {attempt})[/yellow]"
        )
        fix = client.ask(fix_prompt(failed), with_contract=False)
        fixed = extract_python_blocks(fix.response)
        if not fixed:
            break
        for old_run, code in zip(failed, fixed, strict=False):
            new = run_blocks([code], workdir, f"{chapter.id}_fix{attempt}_{old_run.index + 1}",
                             timeout_s=settings.artifact_timeout_s)[0]
            new.index = old_run.index
            runs[old_run.index] = new

    files_dir = settings.out_dir / f"{state.name}_files" / chapter.id
    replacements: dict[int, str] = {}
    chapter.files, chapter.artifact_errors = [], []
    for run in runs:
        if not run.ok:
            chapter.artifact_errors.append(f"{run.script_path.name}: {run.stderr.strip()[-300:]}")
            continue
        embeds = []
        for src in run.new_files:
            rel = src.relative_to(workdir)
            dst = files_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            link = dst.relative_to(settings.out_dir).as_posix()
            chapter.files.append(str(dst))
            if src.suffix.lower() in IMAGE_EXT:
                embeds.append(f"![{src.stem}]({link})")
            else:
                embeds.append(f"Файл: [{src.name}]({link})")
        code_md = f"```python\n{run.code.rstrip()}\n```"
        body = "\n\n".join(embeds)
        if keep_code:
            replacements[run.index] = code_md + ("\n\n" + body if body else "")
        elif body:
            replacements[run.index] = body
        # script that produced nothing: keep its code so nothing silently disappears
    for err in chapter.artifact_errors:
        console.print(f"  [red]артефакт не собрался:[/red] {err}")
    for f in chapter.files:
        console.print(f"  [green]файл[/green] {f}")
    return replace_python_blocks(markdown, replacements)


def run_brief(
    brief_path: Path,
    settings: Settings | None = None,
    *,
    provider: str | dict | ProviderSpec | None = None,
    only: list[str] | None = None,
    restart: bool = False,
    fail_fast: bool = False,
) -> Path:
    settings = settings or Settings.from_env()
    settings.ensure_dirs()
    brief = load_brief(brief_path)
    spec = get_provider(
        provider or brief.get("provider") or settings.provider,
        settings.providers_file,
        settings.root,
    )
    state = load_or_create_state(settings, brief, restart=restart)
    if only:
        for c in state.chapters:
            if c.id in only:
                c.status = "pending"
    job_dir = settings.work_dir / state.name
    job_dir.mkdir(parents=True, exist_ok=True)
    per_chapter = brief.get("chat_mode", "per_chapter") != "single"
    keep_code = bool(brief.get("keep_code", False))
    todo = [c for c in state.chapters if c.status != "done" and (not only or c.id in only)]

    if todo:
        with open_page(settings) as page:
            client = WebChatClient(page, settings, spec)
            chat_open = False
            for chapter in todo:
                console.print(f"[bold cyan]→[/bold cyan] {chapter.id}: {chapter.title}")
                try:
                    if per_chapter or not chat_open:
                        if not client.open_chat():
                            raise NotLoggedIn(
                                f"Нет сессии {spec.name} (или не найдено поле ввода). "
                                "Выполните ds-login."
                            )
                        chat_open = True
                    turn = client.ask(build_prompt(brief, state, chapter))
                    raw = write_markdown(turn.response, job_dir / f"{chapter.id}.md")
                    (job_dir / f"{chapter.id}.chunks.json").write_text(
                        json.dumps(turn.chunks, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    final = _process_artifacts(
                        client, settings, state, chapter, turn.response, keep_code
                    )
                    chapter.final_path = str(
                        write_markdown(final, job_dir / f"{chapter.id}.final.md")
                    )
                    chapter.response_path = str(raw)
                    chapter.continues_used = turn.continues_used
                    chapter.complete = turn.complete
                    chapter.status = "done"
                    chapter.error = None
                    console.print(
                        f"  [green]готово[/green] продолжений: {turn.continues_used}"
                        + ("" if turn.complete else " [yellow](может быть неполной)[/yellow]")
                    )
                except NotLoggedIn:
                    chapter.status = "error"
                    chapter.error = "not logged in"
                    save_state(settings, state)
                    dump_debug(page, settings.debug_dir, f"{state.name}-{chapter.id}-login")
                    raise
                except Exception as exc:
                    chapter.status = "error"
                    chapter.error = f"{type(exc).__name__}: {exc}"
                    shot = dump_debug(page, settings.debug_dir, f"{state.name}-{chapter.id}")
                    console.print(f"  [red]ошибка:[/red] {chapter.error}")
                    if shot:
                        console.print(f"  [dim]скриншот/HTML: {shot}.*[/dim]")
                    chat_open = False  # start clean for the next chapter
                    if fail_fast:
                        save_state(settings, state)
                        raise
                finally:
                    save_state(settings, state)

    return assemble(settings, brief, state)


def assemble(settings: Settings, brief: dict[str, Any], state: JobState) -> Path:
    parts: list[str] = [f"# {brief.get('title', state.name)}"]
    missing = []
    for chapter in state.chapters:
        path = chapter.final_path or chapter.response_path
        if chapter.status == "done" and path and Path(path).exists():
            body = normalize_chapter(Path(path).read_text(encoding="utf-8"))
            parts.append(f"## {chapter.title}\n\n{body}")
        else:
            missing.append(chapter.id)
    md_out = write_markdown("\n\n".join(parts) + "\n", settings.out_dir / f"{state.name}.md")
    console.print(f"[green]MD[/green]   {md_out}")

    docx_out = settings.out_dir / f"{state.name}.docx"
    try:
        markdown_to_docx(md_out, docx_out)
        console.print(f"[green]DOCX[/green] {docx_out}")
    except Exception as exc:
        docx_out = None
        console.print(f"[yellow]DOCX пропущен:[/yellow] {exc}")

    try:
        pdf = make_pdf(md_out, docx_out, settings.out_dir / f"{state.name}.pdf")
        if pdf:
            console.print(f"[green]PDF[/green]  {pdf}")
        else:
            console.print("[dim]PDF пропущен: нужен LibreOffice или pandoc + xelatex[/dim]")
    except Exception as exc:
        console.print(f"[yellow]PDF не собрался:[/yellow] {exc}")

    if missing:
        console.print(
            f"[yellow]Не готовы главы: {', '.join(missing)}[/yellow] — повторите ds-run, "
            "готовые главы будут пропущены."
        )
    else:
        console.print("[bold green]Готово.[/bold green]")
    return md_out
