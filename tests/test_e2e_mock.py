"""End-to-end against a local fake chat (Chromium, headless)."""
import dataclasses

import pytest

pytest.importorskip("playwright")

from mock_chat import Scenario, paragraph, start_server

from ds_orchestrator.browser import open_page
from ds_orchestrator.chat_client import WebChatClient
from ds_orchestrator.config import Settings
from ds_orchestrator.orchestrator import run_brief
from ds_orchestrator.providers import get_provider


@pytest.fixture()
def limits():
    return {}


@pytest.fixture()
def env(tmp_path, limits):
    scenario = Scenario(**limits)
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


def assert_paragraphs(text: str, total: int) -> None:
    for k in range(1, total + 1):
        assert text.count(f"Абзац {k}. ") == 1, f"абзац {k} встречается не один раз"
        assert paragraph(k) in text, f"абзац {k} испорчен склейкой"
    assert f"Абзац {total + 1}. " not in text and "<<<" not in text


QWEN = {"first_limit": 6000, "next_limit": 1500}


@pytest.mark.parametrize("limits", [QWEN])
def test_cut_answer_auto_switches_to_new_chats(client, env):
    turn = client.ask("PARAS 40")
    assert_paragraphs(turn.response, 40)
    assert turn.complete and turn.new_chats >= 1
    assert env[0].chats == 1 + turn.new_chats


@pytest.mark.parametrize("limits", [QWEN])
def test_cut_answer_same_chat(client):
    turn = client.ask("PARAS 20", continue_mode="same_chat", max_continues=20)
    assert_paragraphs(turn.response, 20)
    assert turn.new_chats == 0 and turn.continues_used >= 5


@pytest.mark.parametrize("limits", [QWEN])
def test_new_chat_mode_repeats_master_prompt(client, env):
    turn = client.ask("PARAS 25", preamble="МАСТЕР-ПРОМПТ: пиши плотно", continue_mode="new_chat")
    assert_paragraphs(turn.response, 25)
    cont = [p for p in env[0].prompts if "Ты продолжаешь ответ" in p]
    assert cont and all(p.startswith("МАСТЕР-ПРОМПТ") and "PARAS 25" in p for p in cont)


def test_slow_send_is_not_sent_twice(client, env):
    turn = client.ask("SLOWSEND привет")
    assert turn.response == "Привет! Это **ответ**."
    assert sum("SLOWSEND" in p for p in env[0].prompts) == 1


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


def test_master_prompt_files_and_named_scripts(env, tmp_path):
    scenario, settings, spec = env
    (tmp_path / "master.md").write_text("МАСТЕР: правила статьи", encoding="utf-8")
    brief = tmp_path / "brief.yaml"
    brief.write_text(
        "name: art\nmaster_prompt: master.md\nassemble: raw\nchapters:\n"
        "  - {id: s1, title: '§3', prompt: 'FILES напиши только §3'}\n"
        "  - {id: code, title: Код, prompt: КОДФАЙЛЫ, run: [код_рисунки.py]}\n",
        encoding="utf-8",
    )
    text = run_brief(brief, settings, provider=spec).read_text("utf-8")
    assert all(p.startswith("МАСТЕР: правила статьи") for p in scenario.prompts)
    assert "Уже написано" in scenario.prompts[-1] and "## 3. Объект" in scenario.prompts[-1]
    assert text.startswith("## 3. Объект")
    assert "Сводка выполнения" not in text and "Запуск:" not in text
    assert "![Схема](art_files/code/рис_1.png)" in text
    assert (settings.out_dir / "art_files" / "code" / "код_рисунки.py").exists()


def test_chapter_dozhim_fills_thin_sections(env, tmp_path):
    scenario, settings, spec = env
    brief = tmp_path / "brief.yaml"
    brief.write_text(
        "name: dz\nassemble: raw\nchapters:\n"
        "  - {id: p1, title: Часть 1, prompt: SECTIONS, min_words: 400}\n",
        encoding="utf-8",
    )
    text = run_brief(brief, settings, provider=spec).read_text("utf-8")
    intro = text.split("## 1. Введение")[1].split("## 2.")[0]
    assert "словодопx0" in intro and "ДОПОЛНЕНИЕ" not in text
    assert sum("ДОЖИМ" in p for p in scenario.prompts) >= 1


def test_document_quotas_dozhim(env, tmp_path):
    scenario, settings, spec = env
    brief = tmp_path / "brief.yaml"
    brief.write_text(
        "name: dq\nassemble: raw\nquotas:\n  sections: {'1': 100}\nchapters:\n"
        "  - {id: p1, title: Часть 1, prompt: SECTIONS}\n",
        encoding="utf-8",
    )
    run_brief(brief, settings, provider=spec)
    report = (settings.out_dir / "dq.metrics.md").read_text("utf-8")
    assert "Дефициты" not in report
    assert sum("ДОЖИМ" in p for p in scenario.prompts) == 1
