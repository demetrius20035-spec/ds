"""--browser cdp: start an ordinary browser via the helper, attach, keep it running."""
import dataclasses
import socket
import subprocess
from pathlib import Path

import pytest
from mock_chat import Scenario, start_server

from ds_orchestrator.browser import open_page
from ds_orchestrator.chat_client import WebChatClient
from ds_orchestrator.chrome import cdp_alive, chrome_profile_dir
from ds_orchestrator.config import Settings
from ds_orchestrator.providers import get_provider

CHROME = Path("/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not CHROME.exists(), reason="no local Chromium binary")
def test_cdp_autostart_and_attach(tmp_path, monkeypatch):
    monkeypatch.setenv("DS_CHROME_EXE", str(CHROME))
    monkeypatch.setenv("DS_CHROME_ARGS", "--headless=new --no-sandbox")
    server, url = start_server(Scenario())
    settings = Settings(
        root=tmp_path, work_dir=tmp_path / "work", out_dir=tmp_path / "out",
        artifacts_dir=tmp_path / "artifacts", browser="cdp",
        cdp_url=f"http://127.0.0.1:{free_port()}", min_interval_s=0,
        stream_idle_ms=1500, settle_ms=400, answer_timeout_s=60,
    )
    spec = dataclasses.replace(get_provider("deepseek"), url=url)
    try:
        assert cdp_alive(settings) is None
        with open_page(settings) as page:  # nothing listens → the browser is started
            client = WebChatClient(page, settings, spec)
            assert client.open_chat()
            assert page.evaluate("navigator.webdriver") is False  # no automation flag
            assert client.ask("Привет").response == "Привет! Это **ответ**."
        assert cdp_alive(settings), "our tab is closed, the user's browser must stay"
        assert (chrome_profile_dir(settings) / "Default").exists()
    finally:
        subprocess.run(["pkill", "-f", str(chrome_profile_dir(settings))], check=False)
        server.shutdown()
