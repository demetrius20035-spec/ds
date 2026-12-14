# Web Chat Orchestrator (DeepSeek и другие)

Локальный оркестратор: **Playwright** управляет веб-чатом (DeepSeek, ChatGPT, Qwen, Kimi…)
«как API», а артефакты (скрипты → картинки/таблицы → DOCX/PDF) собираются на вашей машине.

```
brief.yaml → orchestrator → браузер (Playwright) → веб-чат
                 │
                 ├─ work/<job>/<глава>.md, .chunks.json, state.json
                 ├─ artifacts/<job>/<глава>/  ← скрипты из ответа и их результаты
                 └─ out/<job>.md | .docx | .pdf + out/<job>_files/
```

## Как это работает

| Задача | Как решено |
|---|---|
| Снять ответ без потерь | HTML ответа переводится обратно в Markdown прямо на странице: блоки кода с языком, заголовки, списки, таблицы, формулы. Блок «размышлений» (DeepThink) отбрасывается |
| Понять, что ответ закончен | Пока открыт стрим-запрос генерации (`completion_url`) или видна кнопка Stop, ответ не готов. Если таких сигналов нет, ждём, пока текст не меняется `DS_STREAM_IDLE_MS` |
| Длинные ответы | Сначала родная кнопка «Продолжить», если она есть. Иначе маркеры `<<<CONTINUE>>>`/`<<<END>>>` и признаки обрыва (незакрытый блок кода, оборванное предложение). Куски склеиваются без повторов, в том числе внутри кода |
| «Server busy» | Короткий ответ с текстом ошибки → пауза и повторный запрос |
| Файлы | Блоки ```` ```python ```` запускаются в `artifacts/<job>/<глава>/` с таймаутом и `MPLBACKEND=Agg`. Упавшие скрипты отправляются модели на исправление вместе с traceback (до `DS_ARTIFACT_FIX_ATTEMPTS` раз). Картинки встают в документ на место кода |
| Документы | DOCX собирается через pandoc (если нет, то через python-docx). PDF — через LibreOffice или pandoc+xelatex. Ошибки экспорта не роняют прогон |
| Сломался селектор | При ошибке сохраняются скриншот и HTML в `work/debug/`. `ds-probe` показывает, какие селекторы совпали |

## Быстрый старт

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[export]"
playwright install firefox      # или chromium

ds-login                         # один раз войти руками
ds-chat "Кратко опиши архитектуру оркестратора"
ds-run examples/brief.yaml
```

Другой сайт: `--provider chatgpt` (или `DS_PROVIDER=qwen`). Список: `ds-probe --list`.

## Вход через Google

Автоматизировать «Sign in with Google» нельзя: мешают капча, 2FA и антибот. К тому же Google
часто вообще не пускает в браузер, которым управляет Playwright («браузер небезопасен»).
Варианты по надёжности:

1. **Подключиться к своему Chrome (CDP).** Это обычный Chrome, Google его пускает.
   ```powershell
   & "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="F:\proj\ds\chrome_cdp"
   ```
   В этом окне один раз войдите в DeepSeek, окно не закрывайте, дальше:
   `ds-run examples/brief.yaml --browser cdp`. Отдельный `--user-data-dir` обязателен: новые
   версии Chrome не дают включать отладку на основном профиле.
2. **Войти по почте/паролю или телефону** в профиле Playwright: `ds-login`.
3. `ds-login --browser chrome` — установленный Google Chrome с отдельным профилем.
4. Копия профиля Firefox (`scripts/copy_firefox_profile.ps1`). Работает не всегда:
   у Playwright свой билд Firefox.

## Свой сайт или поменялась вёрстка

Всё, что зависит от вёрстки сайта, лежит в `src/ds_orchestrator/providers.yaml`. Свои правки
кладите в `./providers.yaml` в корне проекта: они накладываются поверх встроенных по ключам.

```yaml
deepseek:
  answer: [".ds-markdown"]
  completion_url: "/api/v0/chat/completion"
```

Как подобрать селекторы:

```powershell
ds-probe --provider deepseek                 # что нашлось на странице + скриншот
ds-probe --provider deepseek --send "привет" # отправить, разобрать ответ, показать сетевые запросы
```

Результаты лежат в `work/probe/`: HTML узлов ответа, полученный Markdown и скриншот. По списку
сетевых запросов видно, какой URL стримит ответ; его и нужно указать в `completion_url`.

Проверены на макете: DeepSeek. `chatgpt` — по известной вёрстке; `qwen` и `kimi` — шаблоны,
проверьте их через `ds-probe`.

## Команды

| Команда | Назначение |
|---|---|
| `ds-login` | Ручной вход, сессия остаётся в профиле |
| `ds-chat "..."` / `-f prompt.txt` | Один запрос + продолжение → `work/last_chat.md`; `--chat-url` — продолжить существующий чат |
| `ds-run brief.yaml` | Главы → артефакты → `out/`. Повторный запуск пропускает готовые главы; изменённый промпт главы — переделывает. `--only ch02`, `--restart`, `--no-exec`, `--fail-fast` |
| `ds-probe` | Диагностика селекторов |

Общие флаги: `--provider`, `--browser firefox|chromium|chrome|cdp`, `--cdp-url`, `--profile`, `--headless`.

## Переменные окружения

| Переменная | Смысл | По умолчанию |
|---|---|---|
| `DS_PROVIDER` | сайт из providers.yaml | `deepseek` |
| `DS_PROVIDERS_FILE` | доп. файл с провайдерами | `./providers.yaml` |
| `DS_BROWSER` | `firefox` / `chromium` / `chrome` / `cdp` | `firefox` |
| `DS_CDP_URL` | адрес отладки Chrome | `http://127.0.0.1:9222` |
| `DS_PROFILE` (`DS_FIREFOX_PROFILE`) | каталог профиля | `./browser_profile[_<браузер>]` |
| `DS_HEADLESS` | без окна | выкл. |
| `DS_MAX_CONTINUES` | макс. продолжений на ответ | `8` |
| `DS_STREAM_IDLE_MS` | тишина, после которой ответ считается готовым (если нет сетевого сигнала) | `6000` |
| `DS_ANSWER_TIMEOUT_S` | предел на один ответ (R1 думает долго) | `900` |
| `DS_MIN_INTERVAL_S` | пауза между сообщениями | `3` |
| `DS_RUN_ARTIFACTS` | запускать скрипты из ответов | `1` |
| `DS_ARTIFACT_TIMEOUT_S` / `DS_ARTIFACT_FIX_ATTEMPTS` | таймаут скрипта / попыток исправления | `180` / `2` |
| `DS_PDF_FONT` | шрифт для PDF через xelatex | `DejaVu Serif` / `Times New Roman` |

## Безопасность

Скрипты из ответов нейросети **исполняются на вашей машине** с вашими правами. Для чужих или
непроверенных brief-файлов запускайте `ds-run --no-exec` или работайте в виртуалке/контейнере.

## Тесты

```bash
pip install -e ".[export,dev]"
pytest
```

`tests/mock_chat.py` — локальный макет чата в стиле DeepSeek: SSE-стрим, блок размышлений,
блоки кода с шапкой, «server busy», паузы. Сквозные тесты гоняют через него весь пайплайн
в headless Chromium.

## Важно

Это не официальный API: правила сервиса, лимиты, хрупкая вёрстка. Для продакшена надёжнее
официальный API (у DeepSeek он дешёвый и совместим с OpenAI). Пайплайн глав и артефактов
останется тем же, поменяется только клиент.
