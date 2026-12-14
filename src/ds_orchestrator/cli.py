from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

from .browser import firefox_context, looks_logged_in
from .config import Settings
from .deepseek import DeepSeekWebClient
from .export_docs import write_markdown
from .orchestrator import run_brief

console = Console()


def login_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Интерактивный Google-логин в DeepSeek (Firefox profile)."
    )
    parser.add_argument(
        "--profile",
        type=Path,
        default=None,
        help="Путь к Firefox user_data_dir (по умолчанию ./browser_profile)",
    )
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    if args.profile:
        settings.browser_profile = args.profile
    settings.headless = False

    settings.ensure_dirs()
    console.print(
        Panel.fit(
            "[bold]Google OAuth — только руками[/bold]\n\n"
            "1. Откроется Firefox с профилем оркестратора.\n"
            "2. Нажмите Sign in with Google и завершите вход.\n"
            "3. Дождитесь чата DeepSeek, затем вернитесь в терминал и нажмите Enter.\n\n"
            f"Профиль: [cyan]{settings.browser_profile}[/cyan]\n"
            "[dim]Не используйте основной профиль Firefox, пока он открыт.[/dim]",
            title="ds-login",
        )
    )

    with firefox_context(settings) as (_pw, _ctx, page):
        page.goto(settings.chat_url, wait_until="domcontentloaded")
        console.print(
            "\n[yellow]Выполните вход в окне Firefox.[/yellow] "
            "Когда увидите чат — нажмите Enter здесь…"
        )
        try:
            input()
        except EOFError:
            console.print("[red]Нет интерактивного ввода.[/red]")
            sys.exit(1)

        if looks_logged_in(page):
            console.print("[bold green]Сессия сохранена.[/bold green] Дальше: ds-chat / ds-run")
        else:
            console.print(
                "[yellow]Похоже, вход ещё не завершён.[/yellow] "
                "Запустите ds-login снова или проверьте URL/селекторы."
            )
            sys.exit(2)


def chat_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Один запрос к DeepSeek web + auto-continue")
    parser.add_argument("prompt", nargs="?", help="Текст запроса")
    parser.add_argument("-f", "--file", type=Path, help="Прочитать промпт из файла")
    parser.add_argument("-o", "--out", type=Path, default=None, help="Куда сохранить ответ")
    parser.add_argument(
        "--no-new-chat",
        action="store_true",
        help="Не нажимать New chat",
    )
    args = parser.parse_args(argv)

    if args.file:
        prompt = args.file.read_text(encoding="utf-8")
    elif args.prompt:
        prompt = args.prompt
    else:
        parser.error("Укажите prompt или --file")

    settings = Settings.from_env()
    settings.ensure_dirs()
    out = args.out or (settings.work_dir / "last_chat.md")

    with firefox_context(settings) as (_pw, _ctx, page):
        client = DeepSeekWebClient(page, settings)
        client.open_chat(new_chat=not args.no_new_chat)
        if not looks_logged_in(page):
            console.print("[red]Нет сессии. Сначала: ds-login[/red]")
            sys.exit(2)
        console.print("[cyan]Ждём ответ…[/cyan]")
        turn = client.ask(prompt)
        write_markdown(turn.response, out)
        console.print(
            f"[green]OK[/green] continues={turn.continues_used} → {out}"
        )
        console.print(turn.response[:2000] + ("…" if len(turn.response) > 2000 else ""))


def run_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Прогон brief.yaml через DeepSeek web")
    parser.add_argument("brief", type=Path, help="Путь к brief.yaml")
    args = parser.parse_args(argv)
    if not args.brief.exists():
        console.print(f"[red]Нет файла:[/red] {args.brief}")
        sys.exit(1)
    run_brief(args.brief, Settings.from_env())


if __name__ == "__main__":
    console.print("Используйте: ds-login | ds-chat | ds-run")
