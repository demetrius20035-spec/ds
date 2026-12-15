from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from .chrome import cdp_alive, launch_chrome
from .config import Settings
from .page_scripts import CLIPBOARD_HOOK_JS


@contextmanager
def open_page(settings: Settings) -> Iterator[Page]:
    """Yield a page in the configured browser.

    firefox / chromium / chrome — Playwright's own browser with a persistent profile
        (log in once with ds-login, cookies stay in the profile directory);
    cdp — attach to an ordinary Chrome/Edge with a debugging port (ds-chrome starts it,
        and it is started here automatically if nothing answers on the port).
        The only option that works with Google sign-in.
    """
    settings.ensure_dirs()
    with sync_playwright() as pw:
        if settings.browser == "cdp":
            if not cdp_alive(settings):
                launch_chrome(settings)
            browser = pw.chromium.connect_over_cdp(settings.cdp_url)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.new_page()
            page.add_init_script(CLIPBOARD_HOOK_JS)
            page.set_default_timeout(settings.navigation_timeout_ms)
            try:
                yield page
            finally:
                # Never close the user's own browser, only our tab.
                try:
                    page.close()
                except Exception:
                    pass
            return

        common = dict(
            user_data_dir=str(settings.profile_dir),
            headless=settings.headless,
            viewport={"width": 1400, "height": 900},
            locale="ru-RU",
            accept_downloads=True,
        )
        if settings.browser == "firefox":
            context = pw.firefox.launch_persistent_context(**common)
        elif settings.browser in {"chromium", "chrome"}:
            context = pw.chromium.launch_persistent_context(
                channel="chrome" if settings.browser == "chrome" else None,
                args=["--disable-blink-features=AutomationControlled"],
                ignore_default_args=["--enable-automation"],
                **common,
            )
        else:
            raise ValueError(
                f"DS_BROWSER={settings.browser!r}: ожидается firefox | chromium | chrome | cdp"
            )
        context.add_init_script(CLIPBOARD_HOOK_JS)
        context.set_default_timeout(settings.navigation_timeout_ms)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            yield page
        finally:
            try:
                context.close()
            except Exception:
                pass


def dump_debug(page: Page, directory: Path, tag: str) -> Path | None:
    """Screenshot + HTML of the page: the first thing to look at when selectors break."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = directory / f"{stamp}-{tag}"
        page.screenshot(path=str(base.with_suffix(".png")), full_page=False)
        base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
        return base
    except Exception:
        return None
