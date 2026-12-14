from __future__ import annotations

import re
import time
from dataclasses import dataclass

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout

from .config import CONTINUE_MARKER_PREFIX, END_MARKER, SYSTEM_CONTRACT, Settings


@dataclass
class ChatTurn:
    prompt: str
    response: str
    continues_used: int = 0


class DeepSeekWebClient:
    """Thin 'API' over DeepSeek chat UI. Selectors are intentionally redundant."""

    def __init__(self, page: Page, settings: Settings) -> None:
        self.page = page
        self.settings = settings

    def open_chat(self, new_chat: bool = True) -> None:
        self.page.goto(self.settings.chat_url, wait_until="domcontentloaded")
        self.page.wait_for_timeout(1500)
        if new_chat:
            self._try_new_chat()

    def _try_new_chat(self) -> None:
        for label in ("New chat", "New Chat", "Новый чат", "新对话"):
            btn = self.page.get_by_role("button", name=re.compile(label, re.I))
            try:
                if btn.count() and btn.first.is_visible():
                    btn.first.click()
                    self.page.wait_for_timeout(800)
                    return
            except Exception:
                continue

    def _composer(self):
        selectors = [
            "textarea",
            "[contenteditable='true']",
            "div[role='textbox']",
        ]
        for sel in selectors:
            loc = self.page.locator(sel).last
            try:
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:
                continue
        raise RuntimeError(
            "Не найден поле ввода чата. Залогиньтесь через `ds-login` "
            "или обновите селекторы в deepseek.py."
        )

    def send(self, text: str) -> None:
        box = self._composer()
        box.click()
        # fill works for textarea; contenteditable needs type/press_sequentially
        try:
            box.fill(text)
        except Exception:
            box.press_sequentially(text, delay=5)
        self.page.keyboard.press("Enter")

    def wait_until_idle(self) -> None:
        """Wait until generation appears finished (idle DOM / no stop button)."""
        idle_needed = self.settings.stream_idle_ms / 1000.0
        last_len = -1
        stable_since = time.monotonic()
        deadline = time.monotonic() + 600  # 10 min hard cap per chunk

        while time.monotonic() < deadline:
            # Prefer explicit "Stop" / generating indicators when present.
            stop = self.page.get_by_role(
                "button", name=re.compile(r"stop|останов|cancel", re.I)
            )
            generating = False
            try:
                generating = bool(stop.count() and stop.first.is_visible())
            except Exception:
                generating = False

            text = self._last_assistant_text()
            length = len(text)
            now = time.monotonic()
            if length != last_len or generating:
                last_len = length
                stable_since = now
            elif now - stable_since >= idle_needed and length > 0:
                return
            self.page.wait_for_timeout(400)

        raise TimeoutError("Таймаут ожидания ответа DeepSeek")

    def _message_nodes(self):
        # Broad fallbacks — DeepSeek DOM меняется; уточним после первого логина.
        candidates = [
            "[data-message-author-role='assistant']",
            ".ds-message",
            ".message-assistant",
            "div.markdown",
            "article",
        ]
        for sel in candidates:
            loc = self.page.locator(sel)
            try:
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
        return self.page.locator("body")

    def _last_assistant_text(self) -> str:
        nodes = self._message_nodes()
        try:
            n = nodes.count()
            if n == 0:
                return ""
            # Take last few nodes and pick the longest non-empty (assistant-ish)
            texts: list[str] = []
            start = max(0, n - 8)
            for i in range(start, n):
                t = nodes.nth(i).inner_text(timeout=2000)
                if t and t.strip():
                    texts.append(t.strip())
            return texts[-1] if texts else ""
        except PlaywrightTimeout:
            return ""
        except Exception:
            return ""

    def ask_once(self, prompt: str) -> str:
        before = self._last_assistant_text()
        self.send(prompt)
        # Wait until text changes from previous assistant bubble
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            self.page.wait_for_timeout(300)
            now = self._last_assistant_text()
            if now and now != before:
                break
        self.wait_until_idle()
        return self._last_assistant_text()

    def ask(
        self,
        prompt: str,
        *,
        with_contract: bool = True,
        max_continues: int | None = None,
    ) -> ChatTurn:
        limit = self.settings.max_continues if max_continues is None else max_continues
        full_prompt = (
            f"{SYSTEM_CONTRACT}\n\n---\n\n{prompt}" if with_contract else prompt
        )
        parts: list[str] = []
        chunk = self.ask_once(full_prompt)
        parts.append(chunk)
        continues = 0

        while continues < limit:
            joined = "\n\n".join(parts)
            if END_MARKER in chunk:
                break
            cont = _parse_continue(chunk)
            if not cont and not _looks_truncated(chunk):
                break
            continues += 1
            if cont:
                follow = (
                    f"Продолжи с места маркера. id={cont.get('id', '')}. "
                    f"next={cont.get('next', '')}. "
                    f"Не повторяй уже написанное. Когда закончишь — {END_MARKER}"
                )
            else:
                follow = (
                    "Продолжай с того места, где оборвался текст. "
                    f"Не повторяй уже написанное. Когда закончишь — {END_MARKER}"
                )
            chunk = self.ask_once(follow)
            parts.append(_strip_overlap(parts[-1], chunk))

        text = "\n\n".join(parts)
        text = text.replace(END_MARKER, "").strip()
        text = re.sub(
            rf"{re.escape(CONTINUE_MARKER_PREFIX)}[^>]*>>>",
            "",
            text,
        ).strip()
        return ChatTurn(prompt=prompt, response=text, continues_used=continues)


def _parse_continue(text: str) -> dict[str, str] | None:
    m = re.search(
        r"<<<CONTINUE\s+([^>]*?)>>>",
        text,
        flags=re.I | re.S,
    )
    if not m:
        return None
    raw = m.group(1)
    out: dict[str, str] = {}
    for key in ("id", "next"):
        km = re.search(rf'{key}\s*=\s*"([^"]*)"', raw) or re.search(
            rf"{key}\s*=\s*(\S+)", raw
        )
        if km:
            out[key] = km.group(1)
    return out or {"id": "unknown"}


def _looks_truncated(text: str) -> bool:
    if CONTINUE_MARKER_PREFIX in text:
        return True
    t = text.rstrip()
    if not t:
        return False
    # Rough heuristic: ends mid-sentence without punctuation.
    return t[-1] not in ".!?…»\"')" and len(t) > 800


def _strip_overlap(prev: str, nxt: str, window: int = 120) -> str:
    """Drop duplicated lead of nxt if it overlaps the tail of prev."""
    if not prev or not nxt:
        return nxt
    tail = prev[-window:]
    for i in range(len(tail), 20, -1):
        piece = tail[-i:]
        if nxt.startswith(piece):
            return nxt[i:]
        idx = nxt.find(piece)
        if 0 <= idx < 80:
            return nxt[idx + i :]
    return nxt
