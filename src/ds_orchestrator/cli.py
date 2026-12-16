from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

from .browser import dump_debug, open_page
from .chat_client import ChatError, WebChatClient
from .chrome import cdp_alive, chrome_profile_dir, launch_chrome
from .config import Settings
from .export_docs import write_markdown
from .metrics import measure
from .orchestrator import load_brief, run_brief
from .page_scripts import FIND_ANSWERS_JS
from .providers import get_provider, load_providers

console = Console()


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider", help="deepseek | chatgpt | qwen | kimi | … (DS_PROVIDER)")
    parser.add_argument(
        "--browser",
        choices=["firefox", "chromium", "chrome", "cdp"],
        help="Браузер (DS_BROWSER). cdp — подключиться к запущенному Chrome",
    )
    parser.add_argument("--cdp-url", help="Адрес CDP, по умолчанию http://127.0.0.1:9222")
    parser.add_argument("--profile", type=Path, help="Каталог профиля браузера")
    parser.add_argument("--headless", action="store_true", help="Без окна (не для логина)")


def _settings(args: argparse.Namespace) -> Settings:
    s = Settings.from_env()
    if args.provider:
        s.provider = args.provider
    if args.browser:
        s.browser = args.browser
    if args.cdp_url:
        s.cdp_url = args.cdp_url
        s.browser = "cdp"
    if args.profile:
        s.browser_profile = args.profile
    if args.headless:
        s.headless = True
    return s


def _spec(s: Settings):
    try:
        return get_provider(s.provider, s.providers_file, s.root)
    except KeyError as exc:
        console.print(f"[red]{exc.args[0]}[/red]")
        sys.exit(1)


def _wait_enter(text: str) -> None:
    console.print(text)
    try:
        input()
    except EOFError:
        console.print("[red]Нет интерактивного ввода.[/red]")
        sys.exit(1)


def login_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Ручной вход в веб-чат")
    _common(parser)
    parser.add_argument("--exe", help="Путь к chrome.exe / msedge.exe (для --browser cdp)")
    args = parser.parse_args(argv)
    settings = _settings(args)
    settings.headless = False
    spec = _spec(settings)

    if settings.browser == "cdp":
        # Sign in while NOTHING is attached to the browser: then Google sees a normal Chrome.
        already = cdp_alive(settings)
        info = launch_chrome(settings, url=spec.url, exe=args.exe)
        console.print(
            Panel.fit(
                f"[bold]{info.get('Browser', 'Chrome')}[/bold] — обычный браузер, программа к нему "
                "пока не подключена.\n\n"
                + (f"Откройте в нём {spec.url}\n" if already else "")
                + "1. Войдите (в том числе через Google).\n"
                "2. Дождитесь окна чата и нажмите Enter здесь.\n"
                "3. Окно браузера не закрывайте — ds-run подключится к нему.\n\n"
                f"Профиль: [cyan]{chrome_profile_dir(settings)}[/cyan] (вход сохраняется в нём)",
                title=f"ds-login · {spec.name} · cdp",
            )
        )
        _wait_enter("[yellow]Вход выполнен?[/yellow] Enter…")
    else:
        console.print(
            Panel.fit(
                "[bold]Вход — только руками[/bold] (капчи и 2FA не автоматизируются)\n\n"
                f"1. Откроется {settings.browser} на {spec.url}\n"
                "2. Войдите по почте/паролю или телефону.\n"
                "3. Дождитесь окна чата и нажмите Enter здесь.\n\n"
                f"Профиль: [cyan]{settings.profile_dir}[/cyan]\n"
                "[yellow]Через Google здесь не войти[/yellow] («браузер небезопасен»): "
                "для Google запустите [bold]ds-login[/bold] без --browser (ваш Chrome/Edge).",
                title=f"ds-login · {spec.name}",
            )
        )
    with open_page(settings) as page:
        client = WebChatClient(page, settings, spec)
        if settings.browser != "cdp":
            client.open_chat(wait_s=3)
            _wait_enter("\n[yellow]Выполните вход в окне браузера[/yellow], затем Enter…")
        if client.is_logged_in() or client.open_chat():
            hint = ""
            console.print(
                f"[bold green]Сессия есть.[/bold green] Дальше: ds-chat{hint} / ds-run{hint}"
            )
        else:
            shot = dump_debug(page, settings.debug_dir, f"login-{spec.name}")
            console.print(
                "[yellow]Нет поля ввода: вход не завершён или изменилась вёрстка.[/yellow]\n"
                f"Проверьте: ds-probe --provider {spec.name}"
                + (f"\nСкриншот: {shot}.png" if shot else "")
            )
            sys.exit(2)


def chrome_main(argv: list[str] | None = None) -> None:
    """Start an ordinary Chrome/Edge with a debugging port and a separate profile."""
    parser = argparse.ArgumentParser(description="Запустить свой Chrome/Edge для --browser cdp")
    parser.add_argument("--exe", help="Путь к chrome.exe / msedge.exe")
    parser.add_argument("--url", help="Что открыть (по умолчанию чат провайдера)")
    _common(parser)
    args = parser.parse_args(argv)
    settings = _settings(args)
    settings.browser = "cdp"
    spec = _spec(settings)
    try:
        info = launch_chrome(settings, url=args.url or spec.url, exe=args.exe)
    except (FileNotFoundError, RuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)
    console.print(
        f"[green]{info.get('Browser', 'Chrome')}[/green] слушает {settings.cdp_url}, "
        f"профиль {chrome_profile_dir(settings)}\n"
        "Войдите в чат в этом окне (Google работает), окно не закрывайте, затем:\n"
        "  ds-run brief.yaml"
    )


def chat_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Один запрос к веб-чату + авто-продолжение")
    parser.add_argument("prompt", nargs="?", help="Текст запроса")
    parser.add_argument("-f", "--file", type=Path, help="Прочитать промпт из файла")
    parser.add_argument("-o", "--out", type=Path, default=None, help="Куда сохранить ответ")
    parser.add_argument("--chat-url", help="Продолжить существующий чат по его URL")
    parser.add_argument("--no-contract", action="store_true", help="Не добавлять правила маркеров")
    parser.add_argument(
        "--preamble", type=Path, help="Мастер-промпт (файл); повторяется в каждом новом чате"
    )
    parser.add_argument(
        "--continue-mode", choices=["auto", "same_chat", "new_chat"],
        help="Как продолжать оборванный ответ (по умолчанию auto)",
    )
    _common(parser)
    args = parser.parse_args(argv)

    if args.file:
        prompt = args.file.read_text(encoding="utf-8")
    elif args.prompt:
        prompt = args.prompt
    else:
        parser.error("Укажите prompt или --file")

    settings = _settings(args)
    spec = _spec(settings)
    out = args.out or (settings.work_dir / "last_chat.md")
    with open_page(settings) as page:
        client = WebChatClient(page, settings, spec)
        if not client.open_chat(args.chat_url):
            console.print(f"[red]Нет сессии. Сначала: ds-login --provider {spec.name}[/red]")
            sys.exit(2)
        console.print("[cyan]Ждём ответ…[/cyan]")
        try:
            turn = client.ask(
                prompt,
                preamble=args.preamble.read_text(encoding="utf-8") if args.preamble else None,
                with_contract=not args.no_contract,
                continue_mode=args.continue_mode,
            )
        except ChatError as exc:
            shot = dump_debug(page, settings.debug_dir, "chat")
            console.print(f"[red]{exc}[/red]" + (f"\nСкриншот: {shot}.png" if shot else ""))
            sys.exit(3)
        write_markdown(turn.response, out)
        console.print(
            f"[green]OK[/green] продолжений={turn.continues_used} "
            f"(новых чатов {turn.new_chats}) → {out}"
            + ("" if turn.complete else " [yellow](возможно, неполный)[/yellow]")
        )
        console.print(turn.response[:2000] + ("…" if len(turn.response) > 2000 else ""))


def run_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Прогон brief.yaml через веб-чат")
    parser.add_argument("brief", type=Path, help="Путь к brief.yaml")
    parser.add_argument("--only", nargs="+", metavar="ID", help="Переделать только эти главы")
    parser.add_argument("--restart", action="store_true", help="Игнорировать state.json")
    parser.add_argument("--fail-fast", action="store_true", help="Остановиться на первой ошибке")
    parser.add_argument("--no-exec", action="store_true", help="Не запускать скрипты из ответов")
    parser.add_argument(
        "--dozhim", action="store_true", help="Сделать проход дожима по quotas без новых глав"
    )
    parser.add_argument("--continue-mode", choices=["auto", "same_chat", "new_chat"])
    _common(parser)
    args = parser.parse_args(argv)
    if not args.brief.exists():
        console.print(f"[red]Нет файла:[/red] {args.brief}")
        sys.exit(1)
    settings = _settings(args)
    if args.no_exec:
        settings.run_artifacts = False
    if args.continue_mode:
        settings.continue_mode = args.continue_mode
    try:
        run_brief(
            args.brief,
            settings,
            provider=args.provider,
            only=args.only,
            restart=args.restart,
            fail_fast=args.fail_fast,
            force_dozhim=args.dozhim,
        )
    except ChatError as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(2)


def probe_main(argv: list[str] | None = None) -> None:
    """Shows which selectors match — for adapting providers.yaml to a changed site."""
    parser = argparse.ArgumentParser(description="Диагностика селекторов провайдера")
    parser.add_argument("--send", help="Отправить тестовое сообщение и разобрать ответ")
    parser.add_argument("--list", action="store_true", help="Показать известных провайдеров")
    _common(parser)
    args = parser.parse_args(argv)
    settings = _settings(args)
    if args.list:
        for name, data in sorted(load_providers(settings.providers_file, settings.root).items()):
            console.print(f"[cyan]{name:10}[/cyan] {data.get('url')}")
        return
    spec = _spec(settings)
    out_dir = settings.work_dir / "probe"
    with open_page(settings) as page:
        client = WebChatClient(page, settings, spec)
        requests: list[str] = []
        page.on(
            "request",
            lambda r: requests.append(f"{r.method} {r.url}")
            if r.resource_type in {"fetch", "xhr", "eventsource", "websocket"}
            else None,
        )
        ready = client.open_chat()
        console.print(f"URL: {page.url}")
        console.print(f"Страница логина: {client.on_login_page()}  Поле ввода найдено: {ready}")
        for group in ("composer", "send_button", "stop_button", "answer"):
            for sel in getattr(spec, group):
                try:
                    n = page.locator(sel).count()
                except Exception as exc:
                    n = f"ошибка селектора: {exc}"
                console.print(f"  {group:12} {sel!r:60} → {n}")
        if not args.send:
            shot = dump_debug(page, out_dir, spec.name)
            console.print(f"Снимок страницы: {shot}.png / .html" if shot else "")
            return
        if not ready:
            console.print("[red]Нет поля ввода — сначала ds-login[/red]")
            sys.exit(2)
        requests.clear()
        before = client.answer_state()
        t0 = time.monotonic()
        client.send(args.send)
        busy_seen = False
        try:
            while time.monotonic() - t0 < 30:
                busy_seen |= client.is_generating()
                if client.answer_state()[0] > before[0]:
                    break
                page.wait_for_timeout(300)
            client.wait_for_answer(*before)
        except ChatError as exc:
            console.print(f"[red]{exc}[/red]")
        took = time.monotonic() - t0
        console.print(f"Ответ за {took:.1f} с; сигнал генерации виден: {busy_seen}")
        nodes = page.evaluate(
            f"(o) => ({FIND_ANSWERS_JS.strip()})(o).map(n => n.outerHTML.slice(0, 3000))",
            {"answer": spec.answer, "exclude": spec.exclude_within},
        )
        console.print(f"Узлов ответа: {len(nodes)}")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{spec.name}-answer.html").write_text(
            "\n\n<!-- ---- -->\n\n".join(nodes), encoding="utf-8"
        )
        md = client.extract_markdown()
        (out_dir / f"{spec.name}-answer.md").write_text(md, encoding="utf-8")
        for sel in spec.answer:
            try:
                n = page.locator(sel).count()
            except Exception:
                n = "?"
            console.print(f"  answer после ответа {sel!r:60} → {n}")
        fences = len(re.findall(r"^\s*```", md, re.M))
        console.print(
            f"Markdown: {len(md)} симв., блоков кода: {fences // 2}"
            + ("" if fences else " [yellow](блоков кода не найдено)[/yellow]")
        )
        shown = md if len(md) <= 2500 else md[:1200] + "\n\n[…середина пропущена…]\n\n" + md[-1200:]
        full = out_dir / f"{spec.name}-answer.md"
        console.print(Panel(shown or "(пусто)", title=f"Markdown ответа (целиком: {full})"))
        if spec.completion_url:
            rx = re.compile(spec.completion_url)
            hits = [r for r in requests if rx.search(r)]
            console.print(f"Запросы под completion_url: {len(hits)}")
        console.print("[bold]Сетевые запросы во время ответа[/bold] (ищите стрим генерации):")
        for r in requests[:40]:
            console.print(f"  {r}")
        shot = dump_debug(page, out_dir, spec.name)
        console.print(f"Файлы диагностики: {out_dir}")


def measure_main(argv: list[str] | None = None) -> None:
    """Word counts per section and quota deficits for any Markdown file."""
    parser = argparse.ArgumentParser(description="Замер склеенного Markdown (слова, формулы…)")
    parser.add_argument("file", type=Path, help="Markdown-файл")
    parser.add_argument("--brief", type=Path, help="brief.yaml с quotas")
    parser.add_argument("--level", type=int, default=None, help="Уровень заголовков разделов")
    args = parser.parse_args(argv)
    quotas = dict(load_brief(args.brief).get("quotas") or {}) if args.brief else {}
    if args.level:
        quotas["section_level"] = args.level
    report = measure(args.file.read_text(encoding="utf-8"), quotas)
    console.print(report.table())


def stats_main(argv: list[str] | None = None) -> None:
    """How long answers really are, per provider and kind (start / continue / new chat)."""
    import json
    import statistics
    from collections import defaultdict

    parser = argparse.ArgumentParser(description="Статистика длины ответов из work/stats.jsonl")
    parser.add_argument("--file", type=Path, default=None)
    parser.add_argument("--by-hour", action="store_true", help="Разбить по часам суток")
    args = parser.parse_args(argv)
    path = args.file or Settings.from_env().stats_file
    if not path.exists():
        console.print(f"[yellow]Нет данных: {path}[/yellow]")
        return
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            key = (r["provider"], r["kind"]) + ((r["hour"],) if args.by_hour else ())
            groups[key].append(r)
    head = "провайдер   вид                  " + ("час " if args.by_hour else "")
    console.print(head + "   n  медиана слов  макс слов  с END")
    for key in sorted(groups):
        rows = groups[key]
        w = [r["words"] for r in rows]
        ended = sum(r["end"] for r in rows)
        label = f"{key[0]:11} {key[1]:20} " + (f"{key[2]:>3} " if args.by_hour else "")
        console.print(
            f"{label}{len(rows):4}  {statistics.median(w):12.0f}  {max(w):9}  {ended:5}"
        )


if __name__ == "__main__":
    console.print("Используйте: ds-login | ds-chat | ds-run | ds-probe | ds-measure | ds-stats")
