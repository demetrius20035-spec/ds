from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from .config import Settings


@contextmanager
def firefox_context(settings: Settings) -> Iterator[tuple[Playwright, BrowserContext, Page]]:
    """Open Firefox with a persistent profile (survives Google OAuth cookies)."""
    settings.ensure_dirs()
    pw = sync_playwright().start()
    try:
        context = pw.firefox.launch_persistent_context(
            user_data_dir=str(settings.browser_profile),
            headless=settings.headless,
            viewport={"width": 1400, "height": 900},
            locale="ru-RU",
            accept_downloads=True,
        )
        context.set_default_timeout(settings.navigation_timeout_ms)
        page = context.pages[0] if context.pages else context.new_page()
        yield pw, context, page
    finally:
        try:
            context.close()
        except Exception:
            pass
        pw.stop()


def looks_logged_in(page: Page) -> bool:
    """Heuristic: chat composer visible and we are not on a Google/login interstitial."""
    url = page.url.lower()
    if "accounts.google.com" in url:
        return False
    if "login" in url and "deepseek" in url:
        return False
    # DeepSeek chat textarea / contenteditable — selectors may drift; keep several fallbacks.
    selectors = [
        "textarea",
        "[contenteditable='true']",
        "div[role='textbox']",
        "textarea#chat-input",
    ]
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if loc.count() and loc.is_visible():
                return True
        except Exception:
            continue
    return False
