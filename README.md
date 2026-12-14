# DeepSeek Web Orchestrator

Локальный оркестратор: **Firefox + Playwright** дёргает веб-чат DeepSeek «как API», а артефакты (скрипты → картинки/таблицы → PDF/Word) собираются на вашей машине.

## Google-логин и Firefox

Автоматизировать вход через Google **нельзя** (капча, 2FA, антибот). Правильный путь:

1. Отдельный профиль Playwright (`browser_profile/`), **не** основной Firefox, пока он открыт.
2. Один раз запускаете `ds-login` → открывается Firefox → жмёте «Sign in with Google» **руками** → после редиректа в чат сессия сохраняется.
3. Дальше `ds-chat` / `ds-run` переиспользуют cookies из `browser_profile/`.

### Почему не цепляемся к «живому» Firefox

Пока Firefox запущен с тем же профилем, профиль залочен. Можно:

- **Рекомендуется:** один раз залогиниться в `browser_profile/` через Google (как выше).
- **Опционально:** закрыть Firefox и указать путь к копии профиля (см. `DS_FIREFOX_PROFILE`), но копия должна быть сделана при закрытом Firefox.

```powershell
# Пример: скопировать профиль вручную (Firefox ЗАКРЫТ)
# %APPDATA%\Mozilla\Firefox\Profiles\<id>.default-release  →  F:\proj\ds\browser_profile
```

## Быстрый старт

```powershell
cd F:\proj\ds
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
playwright install firefox

# 1) Интерактивный Google-логин (один раз)
ds-login

# 2) Разовый чат с авто-продолжением
ds-chat "Кратко опиши архитектуру оркестратора DeepSeek"

# 3) Полный прогон по brief
ds-run examples/brief.yaml
```

## Структура

```
src/ds_orchestrator/
  browser.py      # Firefox persistent context
  deepseek.py     # send / wait / scrape / continue
  continue_loop.py
  artifacts.py    # вырезать ```python``` и запустить локально
  export_docs.py  # md → docx (каркас)
  orchestrator.py
  cli.py
  config.py
examples/brief.yaml
work/             # черновики чата, state
out/              # финальные документы
artifacts/        # скрипты и бинарники от модели
browser_profile/  # сессия Firefox (gitignore)
```

## Контракт промптов (обрыв текста)

Оркестратор просит модель:

- при нехватке места писать `<<<CONTINUE id=...>>>`;
- в конце главы/статьи — `<<<END>>>`.

Клиент сам шлёт «продолжи с …» и склеивает ответ, пока не увидит `<<<END>>>` или лимит циклов.
