"""Start your own Chrome (or Edge) with a debugging port, for --browser cdp.

Google refuses sign-in in browsers driven by automation ("this browser or app may
not be secure"). The way around: the browser is an ordinary Chrome started by us
with a separate profile; you sign in while nothing is attached to it; the
orchestrator attaches later over CDP only to type prompts and read answers.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .config import Settings


def _candidates() -> list[str]:
    if sys.platform == "win32":
        roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        paths = []
        for root in filter(None, roots):
            paths.append(os.path.join(root, r"Google\Chrome\Application\chrome.exe"))
        for root in filter(None, roots):
            paths.append(os.path.join(root, r"Microsoft\Edge\Application\msedge.exe"))
        return paths
    if sys.platform == "darwin":
        return [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
             "microsoft-edge"]
    return [p for n in names if (p := shutil.which(n))]


def find_chrome(explicit: str | None = None) -> str:
    exe = explicit or os.environ.get("DS_CHROME_EXE")
    if exe:
        if not Path(exe).exists():
            raise FileNotFoundError(f"Нет файла браузера: {exe}")
        return exe
    for path in _candidates():
        if path and Path(path).exists():
            return path
    raise FileNotFoundError(
        "Не нашёл Chrome или Edge. Укажите путь: ds-chrome --exe \"C:\\...\\chrome.exe\" "
        "или переменную DS_CHROME_EXE."
    )


def cdp_port(settings: Settings) -> int:
    return urlparse(settings.cdp_url).port or 9222


def cdp_alive(settings: Settings, timeout: float = 1.0) -> dict | None:
    """Browser info if something answers on the debugging port."""
    url = f"http://127.0.0.1:{cdp_port(settings)}/json/version"
    try:
        # the debugging port is local: never go through an HTTP proxy
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def chrome_profile_dir(settings: Settings) -> Path:
    if settings.browser_profile and settings.browser == "cdp":
        return settings.browser_profile
    return settings.root / "chrome_cdp"


def launch_chrome(
    settings: Settings,
    url: str | None = None,
    exe: str | None = None,
    wait_s: float = 20,
) -> dict:
    """Start Chrome with --remote-debugging-port and a separate profile; return /json/version."""
    info = cdp_alive(settings)
    if info:
        return info
    exe = find_chrome(exe)
    profile = chrome_profile_dir(settings)
    profile.mkdir(parents=True, exist_ok=True)
    # Chrome 136+ ignores the debugging port on the default profile: a separate
    # --user-data-dir is required (and keeps your everyday profile untouched).
    args = [
        exe,
        f"--remote-debugging-port={cdp_port(settings)}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    args += shlex.split(os.environ.get("DS_CHROME_ARGS", ""))
    if url:
        args.append(url)
    kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED | NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, **kwargs)  # noqa: S603 - the user's own browser
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        info = cdp_alive(settings)
        if info:
            return info
        time.sleep(0.3)
    raise RuntimeError(
        f"Браузер запустился, но порт {cdp_port(settings)} не отвечает. Возможно, Chrome уже "
        f"открыт с профилем {profile} без отладки — закройте его окна и повторите."
    )
