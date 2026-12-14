from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw not in (None, "") else default


@dataclass
class Settings:
    """Paths, browser and timing settings. All of them can be set from env (DS_*)."""

    root: Path = ROOT
    provider: str = "deepseek"
    providers_file: Path | None = None

    # firefox | chromium | chrome (installed Google Chrome) | cdp (attach to a running Chrome)
    browser: str = "firefox"
    cdp_url: str = "http://127.0.0.1:9222"
    browser_profile: Path | None = None
    headless: bool = False

    work_dir: Path = ROOT / "work"
    out_dir: Path = ROOT / "out"
    artifacts_dir: Path = ROOT / "artifacts"

    max_continues: int = 8
    # Text must stay unchanged this long when there is no "still generating" signal.
    stream_idle_ms: int = 6000
    # ...and this long when a generating signal (network / stop button) was seen and is gone.
    settle_ms: int = 1200
    answer_timeout_s: int = 900
    navigation_timeout_ms: int = 60_000
    min_interval_s: float = 3.0
    busy_retries: int = 3
    busy_retry_pause_s: float = 15.0

    run_artifacts: bool = True
    artifact_timeout_s: int = 180
    artifact_fix_attempts: int = 2

    debug_dir: Path = field(default=ROOT / "work" / "debug")

    @classmethod
    def from_env(cls) -> Settings:
        s = cls()
        s.provider = os.environ.get("DS_PROVIDER", s.provider)
        pf = os.environ.get("DS_PROVIDERS_FILE")
        s.providers_file = Path(pf) if pf else None
        s.browser = os.environ.get("DS_BROWSER", s.browser).lower()
        s.cdp_url = os.environ.get("DS_CDP_URL", s.cdp_url)
        profile = os.environ.get("DS_PROFILE") or os.environ.get("DS_FIREFOX_PROFILE")
        s.browser_profile = Path(profile) if profile else None
        s.headless = _env_bool("DS_HEADLESS", s.headless)
        s.max_continues = _env_int("DS_MAX_CONTINUES", s.max_continues)
        s.stream_idle_ms = _env_int("DS_STREAM_IDLE_MS", s.stream_idle_ms)
        s.answer_timeout_s = _env_int("DS_ANSWER_TIMEOUT_S", s.answer_timeout_s)
        s.min_interval_s = float(os.environ.get("DS_MIN_INTERVAL_S", s.min_interval_s))
        s.run_artifacts = _env_bool("DS_RUN_ARTIFACTS", s.run_artifacts)
        s.artifact_timeout_s = _env_int("DS_ARTIFACT_TIMEOUT_S", s.artifact_timeout_s)
        s.artifact_fix_attempts = _env_int("DS_ARTIFACT_FIX_ATTEMPTS", s.artifact_fix_attempts)
        return s

    @property
    def profile_dir(self) -> Path:
        """Firefox and Chromium profiles are incompatible, so keep them apart."""
        if self.browser_profile:
            return self.browser_profile
        if self.browser == "firefox":
            return self.root / "browser_profile"
        return self.root / f"browser_profile_{self.browser}"

    def ensure_dirs(self) -> None:
        dirs = [self.work_dir, self.out_dir, self.artifacts_dir]
        if self.browser != "cdp":
            dirs.append(self.profile_dir)
        for path in dirs:
            path.mkdir(parents=True, exist_ok=True)


CONTINUE_MARKER_PREFIX = "<<<CONTINUE"
END_MARKER = "<<<END>>>"

SYSTEM_CONTRACT = """\
Правила оформления ответа (ответ читает программа, а не человек):
1. Пиши в Markdown.
2. Когда ответ ПОЛНОСТЬЮ готов — последней отдельной строкой напиши <<<END>>>
3. Если понимаешь, что не уместишься в одно сообщение, — остановись на границе \
абзаца или раздела и последней строкой напиши <<<CONTINUE>>>. Тебе ответят \
«продолжай» — продолжай ровно с этого места, без повторов и без вступлений.
4. Если нужен файл (график, таблица, xlsx/csv/png) — дай полностью самодостаточный \
скрипт в блоке ```python. Сохраняй файлы в текущую папку, указывая только имя файла. \
Для matplotlib не вызывай plt.show().
5. Не проси нажимать кнопки и не спрашивай, продолжать ли.
"""
