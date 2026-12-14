"""End-to-end against a local fake chat (Chromium, headless)."""
import dataclasses

import pytest

pytest.importorskip("playwright")

from mock_chat import Scenario, start_server

from ds_orchestrator.browser import open_page
from ds_orchestrator.chat_client import WebChatClient
from ds_orchestrator.config import Settings
from ds_orchestrator.orchestrator import run_brief
from ds_orchestrator.providers import get_provider


@pytest.fixture()
def env(tmp_path):
    scenario = Scenario()
    server, url = start_server(scenario)
    settings = Settings(
        root=tmp_path, work_dir=tmp_path / "work", out_dir=tmp_path / "out",
        artifacts_dir=tmp_path / "artifacts", debug_dir=tmp_path / "debug",
        browser="chromium", headless=True, min_interval_s=0, stream_idle_ms=1500,
        settle_ms=400, answer_timeout_s=60, busy_retry_pause_s=0.2,
    )
    spec = dataclasses.replace(get_provider("deepseek"), url=url)
    yield scenario, settings, spec
    server.shutdown()


@pytest.fixture()
def client(env):
    scenario, settings, spec = env
    with open_page(settings) as page:
        c = WebChatClient(page, settings, spec)
        assert c.open_chat()
        yield c


def test_simple_answer_skips_thinking(client):
    turn = client.ask("Привет")
    assert turn.response == "Привет! Это **ответ**."
    assert turn.continues_used == 0


def test_long_answer_is_continued(client):
    turn = client.ask("LONG")
    assert turn.continues_used == 1
    assert turn.response.startswith("# Глава")
    assert "Конец главы." in turn.response and "<<<" not in turn.response


def test_pause_longer_than_idle_is_not_cut(client):
    turn = client.ask("PAUSE")
    assert "вторая часть после долгой паузы" in turn.response


def test_server_busy_is_retried(client, env):
    turn = client.ask("BUSY")
    assert "busy" not in turn.response.lower()
    assert sum("BUSY" in p for p in env[0].prompts) == 2


def test_code_blocks_keep_language(client):
    turn = client.ask("CODE")
    assert "```python\nimport struct, zlib" in turn.response
    assert "Хм, нужно подумать" not in turn.response
    assert "Copy" not in turn.response and "- пункт один\n- пункт два" in turn.response


def test_run_brief_end_to_end(env, tmp_path):
    scenario, settings, spec = env
    brief = tmp_path / "brief.yaml"
    brief.write_text(
        "name: demo\ntitle: Демо\ntopic: тест\nchapters:\n"
        "  - {id: ch01, title: Введение, prompt: Привет}\n"
        "  - {id: ch02, title: Графики, prompt: CODE}\n",
        encoding="utf-8",
    )
    md = run_brief(brief, settings, provider=spec)
    text = md.read_text("utf-8")
    assert "## Введение" in text and "## Графики" in text
    assert "![chart](demo_files/ch02/chart.png)" in text
    assert "[table.csv](demo_files/ch02/table.csv)" in text  # produced by the fixed script
    assert "raise ValueError" not in text
    assert (settings.out_dir / "demo_files" / "ch02" / "chart.png").exists()
    assert (settings.out_dir / "demo.docx").exists()
    # second run: everything is done, nothing is sent again
    n = len(scenario.prompts)
    run_brief(brief, settings, provider=spec)
    assert len(scenario.prompts) == n
