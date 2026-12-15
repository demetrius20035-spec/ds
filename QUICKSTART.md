# Quickstart — Web Chat Orchestrator

Оркестратор превращает веб-чат (DeepSeek, ChatGPT, Qwen, Kimi…) в «кривой API»: шлёт промпты
через Playwright, сам продолжает обрезанные ответы, вытаскивает Python-блоки, запускает их
локально и собирает Markdown / DOCX / PDF. Подробности, вход через Google и настройка
селекторов описаны в [README.md](README.md).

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
ds-probe --list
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

# 1) Вход (один раз). Через Google — только так (обычный Chrome, программа подключится позже):
ds-login --browser cdp
setx DS_BROWSER cdp      # чтобы дальше не писать --browser cdp (в новом окне консоли)

# 2) Проверка, что селекторы живы
ds-probe --send "Скажи привет"

# 3) Разовый чат
ds-chat "Напиши короткий тест"

# 4) Полный прогон по brief
ds-run examples\brief.yaml
```

---

## Типичные сбои

| Симптом | Что сделать |
|---|---|
| «Нет сессии» / редирект на логин | `ds-login` ещё раз (с окном, не headless) |
| Google: «браузер небезопасен» | `ds-login --browser cdp`, затем `ds-run … --browser cdp` (README, «Вход через Google») |
| cdp: «порт не отвечает» | Закрыть окна Chrome с профилем `chrome_cdp` и повторить; либо `--exe` с путём к chrome.exe |
| Нет поля ввода / пустой ответ / таймаут | `ds-probe --send "привет"`, поправить `./providers.yaml`; скриншот и HTML лежат в `work/debug/` |
| Ответ обрезается слишком рано | Проверьте `completion_url` через `ds-probe` или увеличьте `DS_STREAM_IDLE_MS` |
| Profile locked | Закрыть другие окна с тем же профилем |
| DOCX не собрался | Поставить pandoc или `pip install -e ".[export]"` |
| PDF пропущен | LibreOffice (`soffice`) или pandoc + xelatex |
| Скрипт артефакта упал | Модель получает traceback и исправляет код; итоговые ошибки — в `work/<job>/state.json` (`artifact_errors`) |
| Надо переделать одну главу | `ds-run brief.yaml --only ch02` |
