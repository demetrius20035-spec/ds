from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from playwright.sync_api import Locator, Page, Request
from rich.console import Console

from .config import SYSTEM_CONTRACT, Settings
from .page_scripts import ANSWER_STATE_JS, DOM_TO_MARKDOWN_JS
from .providers import ProviderSpec
from .textutil import has_end, looks_truncated, merge_chunks, parse_continue, strip_markers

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
    complete: bool = True  # False when we gave up continuing (limit reached)


class WebChatClient:
    """Treats a chat web UI as a (slow, fragile) API. Site specifics come from ProviderSpec."""

    poll_ms = 400

    def __init__(self, page: Page, settings: Settings, provider: ProviderSpec) -> None:
        self.page = page
        self.settings = settings
        self.provider = provider
        self._last_send = 0.0
        self._pending: dict[Request, float] = {}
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
        self._submit(box)
        self._last_send = time.monotonic()
        # Make sure it actually left: composer cleared or generation started.
        for attempt in range(2):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                self.page.wait_for_timeout(250)
                box_now = self.composer()
                if box_now is None or not self._composer_text(box_now).strip():
                    return
                if self.is_generating() or self.answer_state() != before:
                    return
            if attempt == 0:
                console.print("[yellow]Сообщение не ушло, жму отправку ещё раз[/yellow]")
                self._submit(box_now or box)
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

    def exchange(self, prompt: str) -> str:
        """Send one message and return the Markdown of the answer it produced."""
        for attempt in range(self.settings.busy_retries + 1):
            before_count, before_text = self.answer_state()
            self.send(prompt)
            self.wait_for_answer(before_count, before_text)
            md = self.extract_markdown()
            if not self._is_error_answer(md):
                return md
            pause = self.settings.busy_retry_pause_s * (attempt + 1)
            console.print(
                f"[yellow]Сервер ответил ошибкой: {md[:80]!r}. Повтор через {pause:.0f} с[/yellow]"
            )
            self.page.wait_for_timeout(int(pause * 1000))
        raise ChatError(f"Сервер стабильно отвечает ошибкой: {md[:200]!r}")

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
        with_contract: bool = True,
        max_continues: int | None = None,
    ) -> ChatTurn:
        limit = self.settings.max_continues if max_continues is None else max_continues
        full_prompt = f"{SYSTEM_CONTRACT}\n---\n\n{prompt}" if with_contract else prompt
        chunk = self.exchange(full_prompt)
        chunks = [chunk]
        base = ""  # text gathered from earlier messages
        current = chunk  # Markdown of the latest assistant message
        continues = 0
        complete = True

        def joined() -> str:
            return merge_chunks(base, current) if base else current

        while True:
            if has_end(current):
                break
            cont = parse_continue(current)
            if cont is None and not looks_truncated(joined()):
                break
            if continues >= limit:
                complete = False
                console.print(f"[yellow]Лимит продолжений ({limit}) исчерпан[/yellow]")
                break
            continues += 1
            if cont is None:
                count, cur = self.answer_state()
                if self.try_native_continue():
                    self.wait_for_answer(count, cur)
                    new_count, _ = self.answer_state()
                    chunk = self.extract_markdown()
                    chunks.append(chunk)
                    if new_count > count:
                        base, current = joined(), chunk
                    else:  # the same message grew in place
                        current = chunk
                    continue
            hint = f" Начни с: {cont['next']}." if cont and cont.get("next") else ""
            follow = (
                "Продолжай ровно с того места, где остановился, без повторов и вступлений."
                f"{hint} Когда закончишь — последней строкой <<<END>>>"
            )
            chunk = self.exchange(follow)
            chunks.append(chunk)
            base, current = joined(), chunk

        text = joined()
        return ChatTurn(
            prompt=prompt,
            response=strip_markers(text),
            continues_used=continues,
            chunks=chunks,
            complete=complete,
        )


# Backwards-compatible name.
DeepSeekWebClient = WebChatClient
