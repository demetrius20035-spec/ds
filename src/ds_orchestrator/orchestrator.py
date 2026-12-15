from __future__ import annotations

import hashlib
import json
import re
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
    run_block,
)
from .browser import dump_debug, open_page
from .chat_client import NotLoggedIn, WebChatClient, compose
from .config import SYSTEM_CONTRACT, Settings
from .export_docs import make_pdf, markdown_to_docx, write_markdown
from .metrics import (
    IMAGE_RE,
    FileBlock,
    count_words,
    document_body,
    image_names,
    insert_into_section,
    insert_section_in_order,
    measure,
    new_sections,
    outline,
    parse_additions,
    section_matches,
    section_number,
    sections,
)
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
    new_chats: int = 0
    complete: bool = True
    words: int = 0
    dozhim_used: int = 0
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
    brief["_dir"] = path.resolve().parent
    return brief


def load_master_prompt(brief: dict[str, Any]) -> str | None:
    """`master_prompt:` is a file path (relative to the brief) or the text itself."""
    value = brief.get("master_prompt")
    if not value:
        return None
    value = str(value)
    if "\n" not in value and len(value) < 300:
        path = Path(value)
        if not path.is_absolute():
            path = Path(brief.get("_dir", ".")) / path
        if path.is_file():
            return path.read_text(encoding="utf-8")
        if value.lower().endswith((".md", ".txt")):
            raise FileNotFoundError(f"master_prompt: нет файла {path}")
    return value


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


def _read(path: str | None) -> str:
    return Path(path).read_text(encoding="utf-8") if path and Path(path).exists() else ""


def chapter_body(chapter: Chapter) -> str:
    return _read(chapter.final_path)


class Job:
    """One brief: chapters ("starts"), artifacts, dozhim, assembly."""

    def __init__(
        self,
        brief_path: Path,
        settings: Settings,
        provider: str | dict | ProviderSpec | None = None,
        restart: bool = False,
    ) -> None:
        self.settings = settings
        self.brief = load_brief(brief_path)
        b = self.brief
        self.spec = get_provider(
            provider or b.get("provider") or settings.provider,
            settings.providers_file,
            settings.root,
        )
        self.state = load_or_create_state(settings, b, restart=restart)
        self.master = load_master_prompt(b)
        self.contract = bool(b.get("contract", True))
        self.continue_mode = b.get("continue_mode") or settings.continue_mode
        self.raw = b.get("assemble", "titled") == "raw"
        self.keep_code = bool(b.get("keep_code", False))
        self.document_file = b.get("document_file")
        self.use_context = bool(b.get("context", True))
        self.per_chapter = b.get("chat_mode", "per_chapter") != "single"
        self.quotas = b.get("quotas") or {}
        self.dozhim_rounds = int(b.get("dozhim_rounds", settings.dozhim_rounds))
        self.chapter_opts = {str(ch["id"]): ch for ch in b["chapters"]}
        self.job_dir = settings.work_dir / self.state.name
        self.workdir = settings.artifacts_dir / self.state.name
        self.files_dir = settings.out_dir / f"{self.state.name}_files"
        self.client: WebChatClient | None = None

    # ------------------------------------------------------------------ prompts
    def build_prompt(self, chapter: Chapter) -> str:
        b, state = self.brief, self.state
        plan = "\n".join(
            f"{'→' if c.id == chapter.id else ' '} {i}. {c.title}"
            for i, c in enumerate(state.chapters, start=1)
        )
        parts = [
            f"Документ: {b.get('title', state.name)}",
            f"Тема: {b.get('topic', state.name)}",
            f"План работы (части):\n{plan}",
        ]
        if not self.raw:
            parts.append(
                f"Сейчас пишем только часть «{chapter.title}». Другие части не пиши, "
                "заголовок части не повторяй."
            )
        if self.use_context:
            done = [c for c in state.chapters if c.status == "done" and c.id != chapter.id]
            heads, images = [], []
            for c in done:
                body = chapter_body(c)
                heads += outline(body, level=2) or [f"## {c.title}"]
                images += [i for i in image_names(body) if i not in images]
            if heads:
                ctx = "Уже написано (не повторяй и не пересказывай):\n" + "\n".join(heads[-60:])
                if images:
                    ctx += "\nУже использованные рисунки: " + ", ".join(images)
                parts.append(ctx)
        parts.append(chapter.prompt.strip())
        instructions = b.get("instructions", None if self.master else DEFAULT_INSTRUCTIONS)
        if instructions:
            parts.append(str(instructions))
        return "\n\n".join(parts)

    def _ask(self, prompt: str, kind: str = "start", **kw):
        assert self.client is not None
        return self.client.ask(
            prompt,
            preamble=self.master,
            with_contract=self.contract,
            continue_mode=self.continue_mode,
            kind=kind,
            **kw,
        )

    def _new_chat(self) -> None:
        assert self.client is not None
        if not self.client.open_chat():
            raise NotLoggedIn(
                f"Нет сессии {self.spec.name} (или не найдено поле ввода). Выполните ds-login."
            )

    # ------------------------------------------------------------------ chapters
    def write_chapter(self, chapter: Chapter) -> None:
        turn = self._ask(self.build_prompt(chapter))
        raw = write_markdown(turn.response, self.job_dir / f"{chapter.id}.md")
        (self.job_dir / f"{chapter.id}.chunks.json").write_text(
            json.dumps(turn.chunks, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        body, files = document_body(turn.response, self.document_file)
        chapter.files, chapter.artifact_errors = [], []
        named = self._save_files(chapter, files)
        body = self._process_artifacts(chapter, body, named)
        chapter.final_path = str(write_markdown(body, self.job_dir / f"{chapter.id}.final.md"))
        chapter.response_path = str(raw)
        chapter.continues_used = turn.continues_used
        chapter.new_chats = turn.new_chats
        chapter.complete = turn.complete
        chapter.words = count_words(body)
        chapter.dozhim_used = 0
        chapter.status = "done"
        chapter.error = None
        self._dozhim_chapter(chapter)
        console.print(
            f"  [green]готово[/green] слов: {chapter.words}, продолжений: {turn.continues_used}"
            f" (в новых чатах: {turn.new_chats})"
            + ("" if turn.complete else " [yellow](может быть неполной)[/yellow]")
        )

    def _save_files(self, chapter: Chapter, files: list[FileBlock]) -> list[tuple[str, str]]:
        """Write «# ФАЙЛ:» blocks; returns the python ones as (name, code)."""
        named: list[tuple[str, str]] = []
        self.workdir.mkdir(parents=True, exist_ok=True)
        for f in files:
            name = Path(f.name).name  # never write outside the work dir
            (self.workdir / name).write_text(f.content + "\n", encoding="utf-8")
            dst = self.files_dir / chapter.id / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(f.content + "\n", encoding="utf-8")
            chapter.files.append(str(dst))
            if not f.closed:
                console.print(f"  [yellow]файл {name} оборван (нет закрывающего ```)[/yellow]")
            if name.endswith(".py"):
                named.append((name[:-3], f.content + "\n"))
        return named

    def _process_artifacts(
        self, chapter: Chapter, body: str, named: list[tuple[str, str]]
    ) -> str:
        """Run python (blocks in the text + «# ФАЙЛ: x.py»), get failures fixed, embed outputs."""
        s = self.settings
        if not s.run_artifacts:
            return body
        order = self.chapter_opts.get(chapter.id, {}).get("run")
        if order:
            wanted = [Path(str(n)).stem for n in order]
            named = sorted(
                (n for n in named if n[0] in wanted), key=lambda n: wanted.index(n[0])
            )
        # (script name, code, index of the block in body or None)
        items = [(f"{chapter.id}_{i + 1:02d}", code, i)
                 for i, code in enumerate(extract_python_blocks(body))]
        items += [(name, code, None) for name, code in named]
        if not items:
            return body

        runs: list[ArtifactRun] = [
            run_block(code, self.workdir, name, n, timeout_s=s.artifact_timeout_s)
            for n, (name, code, _) in enumerate(items)
        ]
        for attempt in range(1, s.artifact_fix_attempts + 1):
            failed = [r for r in runs if not r.ok]
            if not failed:
                break
            console.print(
                f"  [yellow]{len(failed)} скрипт(ов) упало — прошу исправить "
                f"(попытка {attempt})[/yellow]"
            )
            fix = self._ask(fix_prompt(failed), kind="fix", max_continues=4)
            fixed = extract_python_blocks(fix.response)
            if not fixed:
                break
            for old, code in zip(failed, fixed, strict=False):
                runs[old.index] = run_block(
                    code, self.workdir, items[old.index][0], old.index,
                    timeout_s=s.artifact_timeout_s,
                )

        replacements: dict[int, str] = {}
        out_dir = self.files_dir / chapter.id
        for run, (_, _, block_index) in zip(runs, items, strict=True):
            if not run.ok:
                chapter.artifact_errors.append(
                    f"{run.script_path.name}: {run.stderr.strip()[-300:]}"
                )
                continue
            embeds = []
            for src in run.new_files:
                dst = out_dir / src.relative_to(self.workdir)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                chapter.files.append(str(dst))
                link = dst.relative_to(s.out_dir).as_posix()
                if src.suffix.lower() in IMAGE_EXT:
                    embeds.append(f"![{src.stem}]({link})")
                else:
                    embeds.append(f"Файл: [{src.name}]({link})")
            if block_index is None:
                continue  # named files: the article refers to their outputs by name
            code_md = f"```python\n{run.code.rstrip()}\n```"
            text = "\n\n".join(embeds)
            if self.keep_code:
                replacements[block_index] = code_md + ("\n\n" + text if text else "")
            elif text:
                replacements[block_index] = text
            # a script that produced nothing keeps its code: nothing silently disappears
        for err in chapter.artifact_errors:
            console.print(f"  [red]артефакт не собрался:[/red] {err}")
        return replace_python_blocks(body, replacements)

    # ------------------------------------------------------------------ dozhim
    def _dozhim_prompt(self, deficits: list[str], context_md: str, task: str | None) -> str:
        parts = ["ДОЖИМ (только эти дыры; без резюме, без кода, без пересказа написанного)."]
        if task:
            parts.append(f"Задание этой части было:\n=====\n{task.strip()}\n=====")
        heads = outline(context_md, level=3, with_words=True)
        if heads:
            parts.append("Сейчас написано (разделы и объём):\n" + "\n".join(heads[-80:]))
        parts.append("Дефициты:\n" + "\n".join(f"- {d}" for d in deficits))
        parts.append(
            "Для каждого дефицита напиши новый материал, который не повторяет существующий "
            "текст, отдельным блоком с заголовком «### ДОПОЛНЕНИЕ К §<номер или название "
            "раздела>». Полная плотность, как в основном тексте, а не «краткие дополнения». "
            "Не объявляй, что квоты закрыты. Если раздела нет совсем — напиши его целиком "
            "с заголовком «## N. Название» вместо блока ДОПОЛНЕНИЕ."
        )
        return "\n\n".join(parts)

    def _apply_additions(
        self, answer: str, targets: list[Chapter], fallback: Chapter | None
    ) -> int:
        """Insert «ДОПОЛНЕНИЕ К §N» blocks into the matching sections. Returns how many."""
        additions = parse_additions(answer)
        applied = 0
        if fallback is None:  # document level: whole missing sections go in number order
            for title, text in new_sections(answer):
                if section_number(title) is None:
                    continue
                if any(section_matches(x.title, title) for c in targets
                       for x in sections(chapter_body(c), 2) if x.title):
                    continue  # exists already: not "missing"
                for c in reversed(targets):
                    new = insert_section_in_order(chapter_body(c), title, text)
                    if new is not None:
                        write_markdown(new, Path(c.final_path))
                        c.words = count_words(new)
                        applied += 1
                        break
        if not additions and fallback is not None and answer.strip():
            additions = [(fallback.title, answer.strip())]
        for key, text in additions:
            if not text:
                continue
            for c in targets:
                body = chapter_body(c)
                new = None
                if not self.raw and section_matches(c.title, key):
                    new = body.rstrip() + "\n\n" + text + "\n"
                if new is None:
                    new = insert_into_section(body, key, text, level=4)
                if new is not None:
                    write_markdown(new, Path(c.final_path))
                    c.words = count_words(new)
                    applied += 1
                    break
            else:
                if fallback is not None:
                    body = chapter_body(fallback)
                    write_markdown(body.rstrip() + "\n\n" + text + "\n", Path(fallback.final_path))
                    fallback.words = count_words(chapter_body(fallback))
                    applied += 1
                else:
                    unrouted = self.job_dir / "unrouted_additions.md"
                    with unrouted.open("a", encoding="utf-8") as f:
                        f.write(f"\n\n### ДОПОЛНЕНИЕ К {key}\n\n{text}\n")
                    console.print(f"  [yellow]не нашёл раздел «{key}» — см. {unrouted}[/yellow]")
        return applied

    def _dozhim_chapter(self, chapter: Chapter) -> None:
        need = self.chapter_opts.get(chapter.id, {}).get("min_words")
        if not need:
            return
        need = int(need)
        while chapter.words < need and chapter.dozhim_used < self.dozhim_rounds:
            chapter.dozhim_used += 1
            body = chapter_body(chapter)
            secs = sorted((x for x in sections(body, 3) if x.title), key=lambda x: x.words)
            deficits = [f"§{chapter.title}={chapter.words} нужно ≥{need}"]
            deficits += [f"§{x.title}={x.words} — тонкий раздел" for x in secs[:3]]
            console.print(
                f"  [magenta]дожим {chapter.dozhim_used}:[/magenta] {chapter.words} < {need} слов"
            )
            self._new_chat()
            turn = self._ask(
                self._dozhim_prompt(deficits, body, chapter.prompt), kind="dozhim"
            )
            self._apply_additions(turn.response, [chapter], fallback=chapter)

    def dozhim_document(self) -> None:
        if not self.quotas:
            return
        done = [c for c in self.state.chapters if c.status == "done"]
        if not done:
            return
        for rnd in range(1, self.dozhim_rounds + 1):
            md = self.assembled_text()
            report = measure(md, self.quotas)
            if not report.deficits:
                return
            console.print(
                f"[magenta]дожим документа {rnd}:[/magenta] " + "; ".join(report.deficits[:6])
            )
            self._new_chat()
            turn = self._ask(self._dozhim_prompt(report.deficits, md, None), kind="dozhim")
            if not self._apply_additions(turn.response, done, fallback=None):
                return
            save_state(self.settings, self.state)

    # ------------------------------------------------------------------ run
    def run(
        self,
        *,
        only: list[str] | None = None,
        fail_fast: bool = False,
        force_dozhim: bool = False,
    ) -> Path:
        s, state = self.settings, self.state
        s.ensure_dirs()
        self.job_dir.mkdir(parents=True, exist_ok=True)
        if only:
            for c in state.chapters:
                if c.id in only:
                    c.status = "pending"
        todo = [c for c in state.chapters if c.status != "done" and (not only or c.id in only)]
        # quotas are checked after new chapters; --dozhim forces a pass without new chapters
        need_doc_dozhim = bool(self.quotas) and force_dozhim
        if todo or need_doc_dozhim:
            with open_page(s) as page:
                self.client = WebChatClient(page, s, self.spec)
                chat_open = False
                for chapter in todo:
                    console.print(f"[bold cyan]→[/bold cyan] {chapter.id}: {chapter.title}")
                    try:
                        if self.per_chapter or not chat_open:
                            self._new_chat()
                            chat_open = True
                        self.write_chapter(chapter)
                    except NotLoggedIn:
                        chapter.status, chapter.error = "error", "not logged in"
                        save_state(s, state)
                        dump_debug(page, s.debug_dir, f"{state.name}-{chapter.id}-login")
                        raise
                    except Exception as exc:
                        chapter.status = "error"
                        chapter.error = f"{type(exc).__name__}: {exc}"
                        shot = dump_debug(page, s.debug_dir, f"{state.name}-{chapter.id}")
                        console.print(f"  [red]ошибка:[/red] {chapter.error}")
                        if shot:
                            console.print(f"  [dim]скриншот/HTML: {shot}.*[/dim]")
                        chat_open = False
                        if fail_fast:
                            save_state(s, state)
                            raise
                    finally:
                        save_state(s, state)
                if self.quotas and all(c.status == "done" for c in state.chapters):
                    try:
                        self.dozhim_document()
                    finally:
                        save_state(s, state)
        return self.assemble()

    # ------------------------------------------------------------------ assembly
    def assembled_text(self) -> str:
        parts: list[str] = [] if self.raw else [f"# {self.brief.get('title', self.state.name)}"]
        for c in self.state.chapters:
            if c.status != "done":
                continue
            body = chapter_body(c).strip()
            if not body:
                continue
            if self.raw:
                parts.append(body)
            else:
                parts.append(f"## {c.title}\n\n{normalize_chapter(body)}")
        return self._resolve_images("\n\n".join(parts) + "\n")

    def _resolve_images(self, md: str) -> str:
        """`![…](рис_1.png)` written in the text → the file a script produced later."""
        out_dir = self.settings.out_dir
        index: dict[str, Path] = {}
        if self.files_dir.exists():
            for p in self.files_dir.rglob("*"):
                if p.is_file():
                    index.setdefault(p.name, p)

        def fix(m: re.Match) -> str:
            target = m.group(1)
            if re.match(r"^[a-z]+://", target) or (out_dir / target).exists():
                return m.group(0)
            found = index.get(Path(target).name)
            if not found:
                return m.group(0)
            return m.group(0).replace(target, found.relative_to(out_dir).as_posix(), 1)

        return IMAGE_RE.sub(fix, md)

    def assemble(self) -> Path:
        s, state = self.settings, self.state
        md = self.assembled_text()
        md_out = write_markdown(md, s.out_dir / f"{state.name}.md")
        console.print(f"[green]MD[/green]   {md_out}")

        report = measure(md, self.quotas)
        metrics_out = write_markdown(report.table() + "\n", s.out_dir / f"{state.name}.metrics.md")
        console.print(
            f"[green]Замер[/green] {metrics_out}: слов {report.totals['words']}, "
            f"формул {report.totals['formulas']}, таблиц {report.totals['tables']}, "
            f"рисунков {report.totals['images']}"
        )
        missing_imgs = [
            m.group(1) for m in IMAGE_RE.finditer(md)
            if not re.match(r"^[a-z]+://", m.group(1)) and not (s.out_dir / m.group(1)).exists()
        ]
        if missing_imgs:
            console.print(
                f"[yellow]Нет файлов для {len(missing_imgs)} рисунков[/yellow] "
                f"(их создаст код: {', '.join(missing_imgs[:5])}…)"
            )
        if report.deficits:
            console.print("[yellow]Дефициты:[/yellow] " + "; ".join(report.deficits))

        docx_out: Path | None = s.out_dir / f"{state.name}.docx"
        try:
            markdown_to_docx(md_out, docx_out)
            console.print(f"[green]DOCX[/green] {docx_out}")
        except Exception as exc:
            docx_out = None
            console.print(f"[yellow]DOCX пропущен:[/yellow] {exc}")
        try:
            pdf = make_pdf(md_out, docx_out, s.out_dir / f"{state.name}.pdf")
            if pdf:
                console.print(f"[green]PDF[/green]  {pdf}")
            else:
                console.print("[dim]PDF пропущен: нужен LibreOffice или pandoc + xelatex[/dim]")
        except Exception as exc:
            console.print(f"[yellow]PDF не собрался:[/yellow] {exc}")

        missing = [c.id for c in state.chapters if c.status != "done"]
        if missing:
            console.print(
                f"[yellow]Не готовы части: {', '.join(missing)}[/yellow] — повторите ds-run, "
                "готовые будут пропущены."
            )
        else:
            console.print("[bold green]Готово.[/bold green]")
        return md_out


def run_brief(
    brief_path: Path,
    settings: Settings | None = None,
    *,
    provider: str | dict | ProviderSpec | None = None,
    only: list[str] | None = None,
    restart: bool = False,
    fail_fast: bool = False,
    force_dozhim: bool = False,
) -> Path:
    settings = settings or Settings.from_env()
    job = Job(brief_path, settings, provider=provider, restart=restart)
    return job.run(only=only, fail_fast=fail_fast, force_dozhim=force_dozhim)


__all__ = ["SYSTEM_CONTRACT", "Chapter", "Job", "JobState", "compose", "run_brief"]
