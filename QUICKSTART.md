# Quickstart — DeepSeek Web Orchestrator

Локальный оркестратор превращает веб-чат DeepSeek в «кривой API»: шлёт промпты через Firefox/Playwright, сам продолжает обрезанные ответы, вытаскивает Python-блоки, гоняет их локально и собирает Markdown / DOCX / PDF.

## Какие боли закрываем

| Проблема веб-версии | Что делает оркестратор |
|---|---|
| Ответ обрывается (~длинный текст) | Auto-continue по маркерам `<<<CONTINUE>>>` / `<<<END>>>` и склейка |
| Текст после «Продолжай» собирается руками | Всё пишется в `work/` и `out/` |
| Нет бинарников (картинки, таблицы) | Из ответа вырезаются ` ```python``` `, скрипты запускаются локально в `artifacts/` |
| Нет оркестрации PDF/Word | После глав: сборка `.md` → `.docx` (и PDF через pandoc, если есть) |

Архитектура: **DeepSeek web = мозг**, **локальный Python = руки**.

```
brief.yaml → Orchestrator → Playwright/Firefox → DeepSeek Chat
                              ↓
                    work/<job>/*.md + state.json
                              ↓
              artifacts/ (скрипты → png/xlsx/…) → out/*.md|.docx|.pdf
```

---

## Google OAuth + Firefox

Автоматизировать «Sign in with Google» **нельзя** (капча, 2FA, антибот). Правильный путь:

1. Playwright поднимает **свой** Firefox с профилем `browser_profile/` (это не ваш обычный Firefox).
2. Один раз вручную входите через Google в открывшемся окне (`ds-login`).
3. Cookies сохраняются → дальше `ds-chat` / `ds-run` работают без повторного входа.

### Почему не цепляемся к «живому» Firefox

- Пока Firefox открыт с тем же профилем — профиль **залочен**.
- У Playwright свой билд Firefox; чужой профиль часто капризничает.
- **Рекомендуется:** `ds-login` в `browser_profile/`.
- **Опционально:** закрыть Firefox и скопировать профиль (см. ниже).

### Копия профиля основного Firefox (опционально)

Firefox должен быть **полностью закрыт**.

```powershell
# Скрипт из репозитория
cd F:\proj\ds
.\scripts\copy_firefox_profile.ps1

# Или вручную:
# %APPDATA%\Mozilla\Firefox\Profiles\<id>.default-release  →  F:\proj\ds\browser_profile
```

Переменная окружения (если профиль лежит не в `./browser_profile`):

```powershell
$env:DS_FIREFOX_PROFILE = "F:\path\to\profile"
```

Если после копии DeepSeek всё равно просит логин — используйте `ds-login`.

---

## Создание и проверка venv (любое окружение)

### Windows (PowerShell)

```powershell
cd F:\proj\ds

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -e ".[export]"
playwright install firefox

# проверка
python -c "import sys; print(sys.prefix)"
python -c "import playwright, yaml, rich; print('ok', rich.__version__)"
ds-login --help
ds-chat --help
ds-run --help
where.exe python
```

Ожидаемо: `sys.prefix` заканчивается на `\.venv`, `where.exe python` указывает внутрь `.venv`.

Если `Activate.ps1` блокируется политикой:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

Или без активации:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[export]"
.\.venv\Scripts\ds-login --help
```

### Windows (CMD / `.bat`)

В `cmd.exe` активация другая: `Scripts\activate.bat` (не `.ps1`). Политика PowerShell не мешает.

Разовые команды в консоли:

```bat
cd /d F:\proj\ds

python -m venv .venv
call .venv\Scripts\activate.bat

python -m pip install --upgrade pip
pip install -e ".[export]"
playwright install firefox

python -c "import sys; print(sys.prefix)"
python -c "import playwright, yaml, rich; print('ok')"
ds-login --help
ds-chat --help
ds-run --help
where python
```

`call` обязателен: без него после `activate.bat` скрипт/сессия может не вернуться в ваш `.bat`.

Без активации (пути напрямую):

```bat
.venv\Scripts\python.exe -m pip install -e ".[export]"
.venv\Scripts\ds-login.exe --help
.venv\Scripts\ds-chat.exe "тест <<<END>>>"
.venv\Scripts\ds-run.exe examples\brief.yaml
```

#### Готовые `.bat` в корне проекта (можно создать самому)

`setup.bat` — создать venv, поставить пакет и Firefox Playwright:

```bat
@echo off
setlocal
cd /d "%~dp0"

python -m venv .venv
if errorlevel 1 exit /b 1

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -e ".[export]"
playwright install firefox

echo.
echo === check ===
python -c "import sys; print(sys.prefix)"
python -c "import playwright, yaml, rich; print('ok')"
ds-login --help
where python
echo.
echo Setup done. Next: login.bat
pause
```

`login.bat`:

```bat
@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat
ds-login
pause
```

`chat.bat` (промпт аргументом или интерактивно):

```bat
@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat
if "%~1"=="" (
  ds-chat "Напиши короткий тест и заверши <<<END>>>"
) else (
  ds-chat %*
)
```

`run.bat`:

```bat
@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat
if "%~1"=="" (
  ds-run examples\brief.yaml
) else (
  ds-run %*
)
```

Запуск двойным щелчком или из CMD:

```bat
setup.bat
login.bat
chat.bat
run.bat
run.bat examples\brief.yaml
```

### Linux / macOS / Git Bash

```bash
cd /path/to/ds

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -e ".[export]"
playwright install firefox

python -c "import sys; print(sys.prefix)"
python -c "import playwright, yaml, rich; print('ok')"
ds-login --help
which python
```

---

## Первый запуск

```powershell
cd F:\proj\ds
.\.venv\Scripts\Activate.ps1

# 1) Интерактивный Google-логин (один раз)
ds-login
# В окне Firefox: Sign in with Google → дождаться чата → Enter в терминале

# 2) Разовый чат с авто-продолжением
ds-chat "Напиши короткий тест и заверши <<<END>>>"

# 3) Полный прогон по brief
ds-run examples\brief.yaml
```

Полезные флаги `ds-chat`:

```powershell
ds-chat -f prompt.txt -o work\my_reply.md
ds-chat --no-new-chat "продолжи в том же чате…"
```

---

## Команды CLI

| Команда | Назначение |
|---|---|
| `ds-login` | Ручной Google-вход, сохранение сессии в `browser_profile/` |
| `ds-chat "..."` | Один запрос + auto-continue → файл в `work/` |
| `ds-run examples/brief.yaml` | Главы по плану → артефакты → `out/*.md` + `.docx` (+ PDF если есть pandoc) |

---

## Контракт промптов (обрыв длинного текста)

Оркестратор добавляет к запросу системный контракт. Модель должна:

- при нехватке места закончить на границе секции и написать  
  `<<<CONTINUE id=<короткий_id> next="<с чего продолжить>">>>`
- когда задача полностью готова — последней строкой  
  `<<<END>>>`
- для графиков/таблиц отдавать исполняемый Python в ` ```python ``` ` с путём сохранения в `artifacts/`

Клиент сам шлёт «продолжи…», склеивает чанки (с анти-дублем overlap) до `<<<END>>>` или лимита циклов (`DS_MAX_CONTINUES`, по умолчанию 12).

---

## Структура проекта

```
src/ds_orchestrator/
  browser.py       # Firefox persistent context
  deepseek.py      # send / wait / scrape / continue
  artifacts.py     # вырезать ```python``` и запустить локально
  export_docs.py   # md → docx (+ pandoc PDF)
  orchestrator.py  # brief.yaml → главы → сборка
  cli.py           # ds-login / ds-chat / ds-run
  config.py        # пути, маркеры, контракт
examples/brief.yaml
scripts/copy_firefox_profile.ps1
work/              # черновики чата, state.json по job
out/               # финальные документы
artifacts/         # скрипты и бинарники от модели
browser_profile/   # сессия Firefox (gitignore!)
.venv/             # виртуальное окружение
```

---

## Переменные окружения

| Переменная | Смысл | По умолчанию |
|---|---|---|
| `DS_FIREFOX_PROFILE` | Каталог профиля Firefox для Playwright | `./browser_profile` |
| `DS_HEADLESS` | `1`/`true` — без окна (логин так не делать) | выкл. |
| `DS_MAX_CONTINUES` | Макс. число «продолжи» на один ответ | `12` |
| `DS_STREAM_IDLE_MS` | Сколько мс текст должен не меняться, чтобы считать генерацию законченной | `2500` |

---

## Пример brief.yaml

См. `examples/brief.yaml`. Минимально:

```yaml
name: sample-article
title: Заголовок документа
topic: Тема для всех глав

chapters:
  - id: ch01
    title: Введение
    prompt: |
      Напиши введение… В конце маркеры по контракту.
  - id: ch02
    title: Практика
    prompt: |
      … плюс блок ```python```, сохраняющий файл в artifacts/
```

Повторный `ds-run` того же `name` **пропускает** главы со `status: done` в `work/<name>/state.json`.

---

## Типичные сбои

| Симптом | Что сделать |
|---|---|
| «Нет сессии» / редирект на Google | `ds-login` ещё раз (headed, не headless) |
| Не найдено поле ввода чата | DOM DeepSeek сменился — поправить селекторы в `deepseek.py` |
| Firefox profile locked | Закрыть обычный Firefox, не шарить один профиль на два процесса |
| Activate.ps1 запрещён | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` или вызывать `.venv\Scripts\…` напрямую |
| DOCX не собрался | `pip install -e ".[export]"` (нужен `python-docx`) |
| PDF пропущен | Установить [pandoc](https://pandoc.org/) и добавить в PATH |
| Скрипт артефакта упал | Оркестратор шлёт traceback модели на fix; смотрите `artifacts/<job>/` |

---

## Важно помнить

- Это **не** официальный API: ToS, rate limit, хрупкий DOM.
- Google-логин — **только руками**, один раз на профиль оркестратора.
- `browser_profile/` не коммитить (уже в `.gitignore`).
- Для продакшена надёжнее официальный DeepSeek API; транспорт `chat()` можно будет заменить, пайплайн артефактов останется тем же.
