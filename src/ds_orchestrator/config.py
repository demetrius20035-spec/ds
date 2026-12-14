from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Settings:
    """Paths and DeepSeek web defaults."""

    root: Path = ROOT
    chat_url: str = "https://chat.deepseek.com/"
    browser_profile: Path = ROOT / "browser_profile"
    work_dir: Path = ROOT / "work"
    out_dir: Path = ROOT / "out"
    artifacts_dir: Path = ROOT / "artifacts"
    headless: bool = False
    max_continues: int = 12
    stream_idle_ms: int = 2500
    navigation_timeout_ms: int = 60_000

    @classmethod
    def from_env(cls) -> Settings:
        profile = os.environ.get("DS_FIREFOX_PROFILE")
        headless = os.environ.get("DS_HEADLESS", "").lower() in {"1", "true", "yes"}
        return cls(
            browser_profile=Path(profile) if profile else ROOT / "browser_profile",
            headless=headless,
            max_continues=int(os.environ.get("DS_MAX_CONTINUES", "12")),
            stream_idle_ms=int(os.environ.get("DS_STREAM_IDLE_MS", "2500")),
        )

    def ensure_dirs(self) -> None:
        for path in (
            self.browser_profile,
            self.work_dir,
            self.out_dir,
            self.artifacts_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


CONTINUE_MARKER_PREFIX = "<<<CONTINUE"
END_MARKER = "<<<END>>>"

SYSTEM_CONTRACT = """\
Ты работаешь через локальный оркестратор. Соблюдай маркеры строго:
- Если ответ не вмещается целиком — закончи на границе секции и напиши
  <<<CONTINUE id=<короткий_id> next="<с чего продолжить>">>>
- Когда задача полностью завершена — последней строкой напиши <<<END>>>
- Для графиков/таблиц/бинарников отдавай исполняемый Python в блоке ```python
  с явным путём сохранения файла внутри каталога artifacts/ (относительно CWD).
- Не проси пользователя нажать «Продолжай» — оркестратор сделает это сам.
"""
