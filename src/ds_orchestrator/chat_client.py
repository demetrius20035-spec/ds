from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from playwright.sync_api import Locator, Page, Request
from rich.console import Console

from .config import SYSTEM_CONTRACT, Settings
from .metrics import count_words, outline
from .page_scripts import ANSWER_STATE_JS, DOM_TO_MARKDOWN_JS
from .providers import ProviderSpec
from .textutil import (
    cut_to_boundary,
    fence_state,
    has_end,
    looks_truncated,
    merge_chunks,
    parse_continue,
    strip_markers,
    tail_excerpt,
)

console = Console(stderr=True)


class ChatError(RuntimeError):
    pass


class NotLoggedIn(ChatError):
    pass


@dataclass
class ChatTurn:
    prompt: str
    response: str
    continues_used: int = 0
    chunks: list[str] = field(default_factory=list)
    complete: bool = True  # False when we gave up continuing (limit / no progress)
    new_chats: int = 0  # continuations sent as a fresh chat


def compose(*parts: str | None) -> str:
    return "\n\n---\n\n".join(p.strip() for p in parts if p and p.strip())


def _code_note(text: str) -> str:
    st = fence_state(text)
    if not st:
        return ""
    return (
        f" Обрыв пришёлся внутри блока {st[0]}{st[1]} — продолжай его содержимое,"
        " не открывая блок заново."
    )


def same_chat_continue_prompt(text: str, hint: str = "") -> str:
    return (
        "ПРОДОЛЖАЙ С МЕСТА ОБРЫВА. Это снова полный длинный ответ, а не краткое дополнение.\n"
        "Последние строки перед обрывом:\n«««\n"
        f"{tail_excerpt(text)}\n»»»\n"
        "Пиши дальше сразу после этих строк, не повторяя их, без вступления, резюме и "
        f"нового плана.{_code_note(text)}{hint} Максимальная длина и плотность. Когда всё "
        "задание выполнено — последней строкой <<<END>>>"
    )


def new_chat_continue_prompt(task: str, text: str, hint: str = "") -> str:
    heads = outline(text, level=3)
    heads_md = "\n".join(heads[-40:]) if heads else "(заголовков ещё нет)"
    return (
        "Ты продолжаешь ответ на задание, начатый в другом чате: канал оборвал ответ. "
        "Задание:\n=====\n"
        f"{task.strip()}\n=====\n\n"
        f"Уже написано ≈{count_words(text)} слов. Готовые заголовки:\n{heads_md}\n\n"
        "Последние строки перед обрывом:\n«««\n"
        f"{tail_excerpt(text)}\n»»»\n\n"
        "Пиши дальше сразу после этих строк: без повтора, без резюме и вступления, тот же "
        f"стиль и плотность — это полный длинный ответ.{_code_note(text)}{hint} Когда всё "
        "задание выполнено — последней строкой <<<END>>>"
    )


class WebChatClient:
    """Treats a chat web UI as a (slow, fragile) API. Site specifics come from ProviderSpec."""

    poll_ms = 400

    def __init__(self, page: Page, settings: Settings, provider: ProviderSpec) -> None:
        self.page = page
        self.settings = settings
        self.provider = provider
        self._last_send = 0.0
        self._pending: dict[Request, float] = {}
        self._started = 0  # generation requests seen so far
        self._completion_re = (
            re.compile(provider.completion_url) if provider.completion_url else None
        )
        self._error_res = [re.compile(re.escape(p), re.I) for p in provider.error_patterns]
        if self._completion_re:
            page.on("request", self._on_request)
            page.on("requestfinished", self._on_request_done)
            page.on("requestfailed", self._on_request_done)

    # ------------------------------------------------------------------ network
    def _on_request(self, request: Request) -> None:
        if self._completion_re and self._completion_re.search(request.url):
            self._pending[request] = time.monotonic()
            self._started += 1

    def _on_request_done(self, request: Request) -> None:
        self._pending.pop(request, None)

    def _network_busy(self) -> bool:
        limit = time.monotonic() - self.settings.answer_timeout_s
        for req, started in list(self._pending.items()):
            if started < limit:
                self._pending.pop(req, None)
        return bool(self._pending)

    # ------------------------------------------------------------------ page helpers
    @property
    def _js_opts(self) -> dict:
        p = self.provider
        return {
            "answer": p.answer,
            "exclude": p.exclude_within,
            "skip": p.skip,
            "codeLang": p.code_lang,
        }

    def _first_visible(self, selectors: list[str]) -> Locator | None:
        for sel in selectors:
            loc = self.page.locator(sel)
            try:
                n = loc.count()
            except Exception:
                continue
            for i in range(n - 1, -1, -1):  # prefer the last one (bottom composer)
                item = loc.nth(i)
                try:
                    if item.is_visible():
                        return item
                except Exception:
                    continue
        return None

    def composer(self) -> Locator | None:
        return self._first_visible(self.provider.composer)

    def on_login_page(self) -> bool:
        url = self.page.url.lower()
        return any(m.lower() in url for m in self.provider.login_url_markers)

    def is_logged_in(self) -> bool:
        return not self.on_login_page() and self.composer() is not None

    def answer_state(self) -> tuple[int, str]:
        try:
            st = self.page.evaluate(ANSWER_STATE_JS, self._js_opts)
            return int(st["count"]), st["text"] or ""
        except Exception:
            return 0, ""

    def is_generating(self) -> bool:
        if self._network_busy():
            return True
        return self._first_visible(self.provider.stop_button) is not None

    def extract_markdown(self) -> str:
        md = self._extract_via_copy() if self.provider.copy_button else ""
        if not md:
            md = self.page.evaluate(DOM_TO_MARKDOWN_JS, self._js_opts) or ""
        return md

    def _extract_via_copy(self) -> str:
        p = self.provider
        try:
            self.page.evaluate("() => { window.__dsClipboard = null; }")
            container = self.page.locator(p.message_container or p.answer[0]).last
            btn = container.locator(p.copy_button).last
            btn.click(timeout=3000)
            self.page.wait_for_timeout(300)
            return self.page.evaluate("() => window.__dsClipboard") or ""
        except Exception:
            return ""

    # ------------------------------------------------------------------ actions
    def open_chat(self, url: str | None = None, wait_s: float = 20) -> bool:
        """Navigate to a new (or given) chat. Returns True if the composer is ready."""
        self._pending.clear()
        self.page.goto(url or self.provider.url, wait_until="domcontentloaded")
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if self.on_login_page():
                return False
            if self.composer() is not None:
                self.page.wait_for_timeout(500)
                return True
            self.page.wait_for_timeout(500)
        return False

    def _pace(self) -> None:
        wait = self.settings.min_interval_s - (time.monotonic() - self._last_send)
        if wait > 0:
            self.page.wait_for_timeout(int(wait * 1000))

    def _composer_text(self, box: Locator) -> str:
        try:
            return box.evaluate("el => (el.value !== undefined ? el.value : el.innerText) || ''")
        except Exception:
            return ""

    def _submit(self, box: Locator) -> None:
        btn = self._first_visible(self.provider.send_button)
        if btn is not None:
            try:
                btn.click(timeout=3000)
                return
            except Exception:
                pass
        box.press("Enter")

    def send(self, text: str) -> None:
        self._pace()
        box = self.composer()
        if box is None:
            raise ChatError("Нет поля ввода: проверьте логин (ds-login) и селектор composer.")
        box.click()
        box.fill(text)
        if not self._composer_text(box).strip():
            box.press_sequentially(text, delay=2)
        before = self.answer_state()
        started, url = self._started, self.page.url
        self._submit(box)
        self._last_send = time.monotonic()

        def left() -> bool:
            # Some sites (Qwen) first create the chat and change the URL, and start
            # generating only seconds later: any of these signs means "sent".
            if self._started > started or self.page.url != url or self.is_generating():
                return True
            box_now = self.composer()
            if box_now is None or not self._composer_text(box_now).strip():
                return True
            return self.answer_state() != before

        for attempt in range(2):
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                self.page.wait_for_timeout(300)
                if left():
                    return
            box_now = self.composer()
            still_ours = box_now is not None and self._composer_text(box_now).strip()[:200] == (
                text.strip()[:200]
            )
            if attempt == 0 and still_ours:
                console.print("[yellow]Сообщение не ушло за 12 с, жму отправку ещё раз[/yellow]")
                self._submit(box_now)
            elif attempt == 0:
                return  # the composer changed: the message has left, the site is just slow
        raise ChatError("Сообщение так и не отправилось (кнопка/Enter не сработали).")

    def wait_for_answer(self, before_count: int, before_text: str) -> None:
        """Block until a new answer has appeared and finished streaming."""
        s = self.settings
        start = time.monotonic()
        deadline = start + s.answer_timeout_s
        last_text: str | None = None
        stable_since = start  # last change of text or of "busy"
        text_since = start  # last change of text only
        saw_busy = False
        while time.monotonic() < deadline:
            busy = self.is_generating()
            count, text = self.answer_state()
            now = time.monotonic()
            fresh = count > before_count or (bool(text) and text != before_text)
            if busy:
                saw_busy = True
            if text != last_text:
                text_since = now
            if text != last_text or busy:
                last_text = text
                stable_since = now
            elif fresh and text.strip():
                idle = (s.settle_ms if saw_busy else s.stream_idle_ms) / 1000
                if now - stable_since >= idle:
                    return
            # A stop-button selector that never disappears must not hang us forever.
            if fresh and text.strip() and busy and not self._network_busy():
                if now - text_since > max(60.0, 10 * s.stream_idle_ms / 1000):
                    console.print("[yellow]Индикатор генерации не гаснет — ответ готов?[/yellow]")
                    return
            self.page.wait_for_timeout(self.poll_ms)
        raise ChatError(f"Ответ не завершился за {s.answer_timeout_s} с")

    def _is_error_answer(self, text: str) -> bool:
        return len(text) < 400 and any(r.search(text) for r in self._error_res)

    def exchange(self, prompt: str, kind: str = "start") -> str:
        """Send one message and return the Markdown of the answer it produced."""
        for attempt in range(self.settings.busy_retries + 1):
            before_count, before_text = self.answer_state()
            t0 = time.monotonic()
            self.send(prompt)
            self.wait_for_answer(before_count, before_text)
            md = self.extract_markdown()
            if not self._is_error_answer(md):
                self._log(kind, md, time.monotonic() - t0)
                return md
            self._log(kind + ":error", md, time.monotonic() - t0)
            pause = self.settings.busy_retry_pause_s * (attempt + 1)
            console.print(
                f"[yellow]Сервер ответил ошибкой: {md[:80]!r}. Повтор через {pause:.0f} с[/yellow]"
            )
            self.page.wait_for_timeout(int(pause * 1000))
        raise ChatError(f"Сервер стабильно отвечает ошибкой: {md[:200]!r}")

    def _log(self, kind: str, md: str, seconds: float) -> None:
        """One line per answer in work/stats.jsonl: helps to see the real length limits."""
        now = datetime.now()
        rec = {
            "ts": now.isoformat(timespec="seconds"),
            "hour": now.hour,
            "provider": self.provider.name,
            "kind": kind,
            "chars": len(md),
            "words": count_words(md),
            "end": has_end(md),
            "seconds": round(seconds, 1),
        }
        try:
            self.settings.stats_file.parent.mkdir(parents=True, exist_ok=True)
            with self.settings.stats_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def try_native_continue(self) -> bool:
        """Click the site's own 'Continue generating' button if it is shown."""
        texts = self.provider.continue_button_text
        if not texts:
            return False
        pattern = re.compile(r"^\s*(" + "|".join(re.escape(t) for t in texts) + r")\s*$", re.I)
        btn = self.page.get_by_role("button", name=pattern)
        try:
            if btn.count() and btn.last.is_visible():
                btn.last.click()
                return True
        except Exception:
            pass
        return False

    def ask(
        self,
        prompt: str,
        *,
        preamble: str | None = None,
        with_contract: bool = True,
        max_continues: int | None = None,
        continue_mode: str | None = None,
        kind: str = "start",
    ) -> ChatTurn:
        """Send a task and keep continuing until <<<END>>> (or no progress / limit).

        preamble — a master prompt; it is repeated at the top of every new chat.
        """
        s = self.settings
        limit = s.max_continues if max_continues is None else max_continues
        mode = (continue_mode or s.continue_mode).lower()
        if mode not in {"auto", "same_chat", "new_chat"}:
            raise ValueError(f"continue_mode={mode!r}: ожидается auto | same_chat | new_chat")
        contract = SYSTEM_CONTRACT if with_contract else None
        # Without the contract the model never writes <<<END>>>, so only heuristics are left.
        require_end = with_contract

        chunk = self.exchange(compose(preamble, contract, prompt), kind)
        chunks = [chunk]
        first_len = max(len(chunk), 1)
        base, current = "", chunk  # text before the latest message / the latest message
        continues = new_chats = 0
        complete = True
        use_new_chat = mode == "new_chat"

        def joined() -> str:
            return merge_chunks(base, current) if base else current

        while True:
            if has_end(current):
                break
            whole = joined()
            cont = parse_continue(current)
            if cont is None and not require_end and not looks_truncated(whole):
                break
            if continues >= limit:
                complete = False
                console.print(f"[yellow]Лимит продолжений ({limit}) исчерпан[/yellow]")
                break
            continues += 1
            hint = f" Начни с: {cont['next']}." if cont and cont.get("next") else ""

            if not use_new_chat and cont is None:
                count, cur = self.answer_state()
                if self.try_native_continue():
                    self.wait_for_answer(count, cur)
                    new_count, _ = self.answer_state()
                    chunk = self.extract_markdown()
                    chunks.append(chunk)
                    if new_count > count:
                        base, current = whole, chunk
                    else:  # the same message grew in place
                        current = chunk
                    continue

            kept, dropped = cut_to_boundary(whole)
            if dropped:
                console.print(f"[dim]обрыв: отбрасываю недописанное ({len(dropped)} симв.)[/dim]")
            if use_new_chat:
                if not self.open_chat():
                    raise NotLoggedIn("Не удалось открыть новый чат для продолжения")
                new_chats += 1
                msg = compose(preamble, contract, new_chat_continue_prompt(prompt, kept, hint))
                chunk = self.exchange(msg, "continue_new_chat")
            else:
                chunk = self.exchange(same_chat_continue_prompt(kept, hint), "continue")
            chunks.append(chunk)
            base, current = kept, chunk
            added = len(joined()) - len(kept)
            console.print(
                f"[cyan]продолжение {continues}[/cyan] "
                f"{'новый чат' if use_new_chat else 'тот же чат'}: +{max(added, 0)} симв."
            )

            if added < s.min_progress_chars and not has_end(chunk):
                if mode == "auto" and not use_new_chat:
                    use_new_chat = True  # this chat is exhausted, try a long first slot
                    continue
                complete = False
                console.print("[yellow]Продолжение не даёт нового текста — останавливаюсь[/yellow]")
                break
            short = len(chunk) < s.short_continue_ratio * first_len
            if mode == "auto" and not use_new_chat and short:
                console.print("[dim]продолжения короткие — дальше новые чаты[/dim]")
                use_new_chat = True

        return ChatTurn(
            prompt=prompt,
            response=strip_markers(joined()),
            continues_used=continues,
            chunks=chunks,
            complete=complete,
            new_chats=new_chats,
        )


# Backwards-compatible name.
DeepSeekWebClient = WebChatClient
