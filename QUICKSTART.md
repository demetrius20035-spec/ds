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

# 1) Вход (один раз), в том числе через Google:
ds-login                 # откроет ваш Chrome/Edge (не Firefox!) — войдите, затем Enter

# 2) Проверка, что селекторы живы
ds-probe --send "Скажи привет"

# 3) Разовый чат
ds-chat "Напиши короткий тест"

# 4) Полный прогон по brief
ds-run examples\brief.yaml
```

---

## Работа по своим промптам (статьи, рефераты)

**Промпты всегда держите в файлах, а не в командной строке.** В командной строке Windows
длина ограничена примерно 8 тыс. символов, а переносы строк, кавычки и обратные апострофы
ломаются. Файлы сохраняйте в UTF-8: Блокнот в Windows 10/11 так и делает по умолчанию.

### Что и куда записать

Промпт делится на две части:

| Что | Файл | Сколько штук |
|---|---|---|
| Общие правила: роль, протокол, квоты, каркас, стиль, рисунки, формат `# ФАЙЛ:` | `prompts\master_article.md` | один на все темы |
| Тема и задания по частям (старт 1: §1–§4, старт 2: §5–§8, …, код) | `topics\<папка темы>\brief.yaml` | один на каждую тему |

```
F:\proj\ds\
  prompts\
    master_article.md          ← общий мастер-промпт (правьте под себя)
  topics\
    _template\brief.yaml       ← шаблон темы, не трогайте, копируйте
    10_dijkstra\brief.yaml     ← ваша тема (копия шаблона)
```

Тему в мастер-промпт **не** пишите: её подставляет brief (поля `title` и `topic`).

### Новая тема — по шагам

1. Скопируйте папку `topics\_template` в `topics\10_dijkstra` (имя папки любое).
2. Откройте `topics\10_dijkstra\brief.yaml` и поменяйте строки с пометкой `<<< ПОМЕНЯТЬ`:
   ```yaml
   name: dijkstra                 # латиница без пробелов: так назовутся work\dijkstra и out\dijkstra.*
   title: Алгоритм Дейкстры
   topic: "Алгоритм Дейкстры: кратчайшие пути в графах с неотрицательными весами"
   ```
   В части `code` замените `код_тема.py` на своё имя, например `код_дейкстра.py`, в двух
   местах: в `run:` и в тексте `prompt`.
3. По желанию поправьте задания частей (`chapters`), квоты (`quotas`) и `min_words`.
   Текст задания пишется после `prompt: |` с отступом в 6 пробелов, как в шаблоне.

### Как запускать

```powershell
cd F:\proj\ds
.\.venv\Scripts\Activate.ps1

# прогон всей темы
ds-run topics\10_dijkstra\brief.yaml --provider qwen
```

| Нужно | Команда |
|---|---|
| Продолжить прерванный прогон (сеть, закрыли браузер) | та же команда ещё раз — готовые части пропускаются |
| Переделать одну часть | `ds-run topics\10_dijkstra\brief.yaml --only start2` |
| Ещё раз дожать по квотам, не трогая готовое | `ds-run topics\10_dijkstra\brief.yaml --dozhim` |
| Начать тему с нуля | `ds-run topics\10_dijkstra\brief.yaml --restart` |
| Замерить любой Markdown (и склеенный руками) | `ds-measure out\dijkstra.md --brief topics\10_dijkstra\brief.yaml` |
| Посмотреть реальную длину ответов сайта | `ds-stats` (или `ds-stats --by-hour`) |

Если поправить текст задания части в brief, при следующем запуске эта часть переделается сама.

### Где результат

| Файл | Что внутри |
|---|---|
| `out\dijkstra.md`, `.docx`, `.pdf` | склеенная статья |
| `out\dijkstra.metrics.md` | замер: слова по §, формулы, таблицы, рисунки и список дефицитов |
| `out\dijkstra_files\` | скрипты из части «код» и созданные ими картинки и CSV |
| `work\dijkstra\` | сырые ответы по частям (`*.md`, `*.chunks.json`) и `state.json` |

### Разовый запрос без brief

```powershell
ds-chat --provider qwen --preamble prompts\master_article.md -f задание.txt -o work\ответ.md
```

`задание.txt` — текстовый файл с заданием. Мастер-промпт ставится перед ним, обрывы
склеиваются, результат сохраняется в `work\ответ.md`.

### Если правите `master_article.md`

Две вещи программа ищет в ответах — их не меняйте:
- формат `` # ФАЙЛ: `статья.md` `` (имя должно совпадать с `document_file` в brief);
- заголовки дожима `### ДОПОЛНЕНИЕ К §N`.

Всё остальное (требования, квоты, стиль) меняйте как угодно.

---

## Типичные сбои

| Симптом | Что сделать |
|---|---|
| «Нет сессии» / редирект на логин | `ds-login` ещё раз (с окном, не headless) |
| Google: «браузер небезопасен», открылся Firefox | Старая версия или задано `DS_BROWSER=firefox`: обновите код, `pip install -e .`, проверьте `echo %DS_BROWSER%` |
| cdp: «порт не отвечает» | Закрыть окна Chrome с профилем `chrome_cdp` и повторить; либо `--exe` с путём к chrome.exe |
| Нет поля ввода / пустой ответ / таймаут | `ds-probe --send "привет"`, поправить `./providers.yaml`; скриншот и HTML лежат в `work/debug/` |
| Ответ обрезается слишком рано | Проверьте `completion_url` через `ds-probe` или увеличьте `DS_STREAM_IDLE_MS` |
| Profile locked | Закрыть другие окна с тем же профилем |
| DOCX не собрался | Поставить pandoc или `pip install -e ".[export]"` |
| PDF пропущен | LibreOffice (`soffice`) или pandoc + xelatex |
| Скрипт артефакта упал | Модель получает traceback и исправляет код; итоговые ошибки — в `work/<job>/state.json` (`artifact_errors`) |
| Надо переделать одну главу | `ds-run brief.yaml --only ch02` |
