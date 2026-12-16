"""A tiny fake chat site that behaves like DeepSeek / Qwen web.

- the answer is streamed over SSE; a "thinking" block comes first;
- code blocks are rendered with a language banner (like DeepSeek);
- every answer is cut at a length limit, mid-word, without <<<END>>>;
  the first answer in a chat gets a long limit, later ones a short one (Qwen-like);
- "server is busy" once for BUSY prompts.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>mock chat</title></head>
<body>
<div id="log"></div>
<textarea id="chat-input" placeholder="Message"></textarea>
<script>
const chatId = Math.random().toString(36).slice(2);
const log = document.getElementById("log");
const box = document.getElementById("chat-input");
const esc = s => s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
function render(md) {
  const out = []; const lines = md.split("\n"); let i = 0; let para = []; let list = [];
  const flushP = () => { if (para.length) out.push("<p>" + esc(para.join(" ")) + "</p>"); para = []; };
  const flushL = () => { if (list.length)
    out.push("<ul>" + list.map(x => "<li>" + esc(x) + "</li>").join("") + "</ul>"); list = []; };
  while (i < lines.length) {
    const l = lines[i]; const f = l.match(/^(`{3,})(.*)$/);
    if (f) {
      flushP(); flushL();
      const lang = f[2].trim(); const code = []; i++;
      while (i < lines.length && !(lines[i].startsWith(f[1]) && !lines[i].slice(f[1].length).trim()))
        code.push(lines[i++]);
      out.push('<div class="md-code-block"><div class="md-code-block-banner"><span>' + lang +
        '</span><div class="btn">Copy</div><div class="btn">Download</div></div><pre><code>' +
        esc(code.join("\n")) + "</code></pre></div>");
    } else if (/^#{1,6} /.test(l)) {
      flushP(); flushL(); const n = l.indexOf(" ");
      out.push("<h" + n + ">" + esc(l.slice(n + 1)) + "</h" + n + ">");
    } else if (l.startsWith("- ")) { flushP(); list.push(l.slice(2)); }
    else if (!l.trim()) { flushP(); flushL(); }
    else { flushL(); para.push(l); }
    i++;
  }
  flushP(); flushL();
  return out.join("");
}
async function send(text) {
  const u = document.createElement("div"); u.className = "user-msg"; u.textContent = text;
  log.appendChild(u);
  const msg = document.createElement("div"); msg.className = "ds-message"; log.appendChild(msg);
  let think = null, answer = null, md = "", th = "";
  const resp = await fetch("/api/v0/chat/completion",
    {method: "POST", body: JSON.stringify({prompt: text, chat: chatId})});
  const reader = resp.body.getReader(); const dec = new TextDecoder(); let buf = "";
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    buf += dec.decode(value, {stream: true});
    let k;
    while ((k = buf.indexOf("\n\n")) >= 0) {
      const ev = buf.slice(0, k); buf = buf.slice(k + 2);
      if (!ev.startsWith("data: ")) continue;
      const d = JSON.parse(ev.slice(6));
      if (d.think !== undefined) {
        if (!think) { think = document.createElement("div"); think.className = "ds-think-content";
          think.innerHTML = '<div class="ds-markdown"></div>'; msg.appendChild(think); }
        th += d.think; think.firstChild.innerHTML = render(th);
      }
      if (d.t !== undefined) {
        if (!answer) { answer = document.createElement("div"); answer.className = "ds-markdown";
          msg.appendChild(answer); }
        md += d.t; answer.innerHTML = render(md);
      }
    }
  }
}
box.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault(); const t = box.value; if (!t.trim()) return;
    if (t.includes("SLOWSEND")) {  // like Qwen: create the chat, change the URL, start later
      setTimeout(() => history.pushState({}, "", "/c/" + chatId), 300);
      setTimeout(() => { box.value = ""; send(t); }, 6000);
      return;
    }
    box.value = ""; send(t);
  }
});
</script></body></html>"""

CODE_ANSWER = """Вот диаграмма.

```python
import struct, zlib
def chunk(t, d):
    return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
raw = b'\\x00\\xff\\x00\\x00'
png = (b'\\x89PNG\\r\\n\\x1a\\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
       + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
open('chart.png', 'wb').write(png)
```

И таблица:

```python
raise ValueError('boom')
```

- пункт один
- пункт два

<<<END>>>"""

FIX_ANSWER = """```python
open('table.csv', 'w').write('a,b\\n1,2\\n')
```
<<<END>>>"""

PNG_SCRIPT = CODE_ANSWER.split("```python\n")[1].split("```")[0].replace("chart.png", "рис_1.png")

FILES_ANSWER = """# Сводка выполнения
Написан §3.

# ФАЙЛ: `статья.md`

````markdown
## 3. Объект

Объект изучения описан здесь подробно и аккуратно.

![Схема](рис_1.png)
````

<<<END>>>"""

CODE_FILES_ANSWER = f"""# ФАЙЛ: `README.md`

````markdown
Запуск: python код_рисунки.py
````

# ФАЙЛ: `код_рисунки.py`

```python
{PNG_SCRIPT}```

<<<END>>>"""


def words(n: int, tag: str) -> str:
    return " ".join(f"слово{tag}x{j}" for j in range(n))


def paragraph(k: int) -> str:
    return f"Абзац {k}. " + words(48, f"п{k}") + "."


class Scenario:
    def __init__(self, first_limit: int = 100_000, next_limit: int = 100_000) -> None:
        self.busy_left = 1
        self.prompts: list[str] = []
        self.first_limit = first_limit
        self.next_limit = next_limit
        self.chat_messages: dict[str, int] = defaultdict(int)
        self.chat_task: dict[str, str] = {}  # first message of a chat = what the model remembers

    @property
    def chats(self) -> int:
        return len(self.chat_messages)

    def events(self, prompt: str, chat: str):
        self.prompts.append(prompt)
        n = self.chat_messages[chat]
        self.chat_messages[chat] += 1
        limit = self.first_limit if n == 0 else self.next_limit
        if "BUSY" in prompt and self.busy_left:
            self.busy_left -= 1
            yield {"t": "The server is busy. Please try again later."}
            return
        yield {"think": "думаю"}
        task = self.chat_task.setdefault(chat, prompt)
        text = self.answer(prompt, task)
        if len(text) > limit:
            text = text[:limit]  # the channel cuts mid-word
        if "PAUSE" in prompt:
            yield from _stream("Первая часть ответа")
            time.sleep(3.0)  # longer than the idle timeout used in tests
        yield from _stream(text)

    def answer(self, prompt: str, task: str = "") -> str:
        m = re.search(r"PARAS (\d+)", prompt) or re.search(r"PARAS (\d+)", task)
        if m:
            total = int(m.group(1))
            start, rest = 1, ""
            tail = re.search(r"«««\n(.*?)\n»»»", prompt, re.S)
            if tail:
                last = list(re.finditer(r"Абзац (\d+)\. ", tail.group(1)))[-1]
                k = int(last.group(1))
                written = tail.group(1)[last.start() :]
                full = paragraph(k)
                if written == full:
                    start = k + 1
                else:  # continue mid-paragraph, like a model would
                    rest, start = full[len(written) :], k + 1
            parts = [paragraph(k) for k in range(start, total + 1)]
            body = rest + ("\n\n" if rest and parts else "") + "\n\n".join(parts)
            return body + "\n\n<<<END>>>"
        if "ДОЖИМ" in prompt:
            keys = re.findall(r"^- §(.+?)=\d+", prompt, re.M)
            return "\n\n".join(
                f"### ДОПОЛНЕНИЕ К §{k}\n\n{words(120, 'доп')}." for k in keys
            ) + "\n\n<<<END>>>"
        if "SECTIONS" in prompt:
            return (
                f"## 1. Введение\n\n{words(40, 'в')}.\n\n"
                f"## 2. Определения\n\n{words(150, 'о')}.\n\n<<<END>>>"
            )
        if "упали при запуске" in prompt:
            return FIX_ANSWER
        if "FILES" in prompt:
            return FILES_ANSWER
        if "КОДФАЙЛЫ" in prompt:
            return CODE_FILES_ANSWER
        if "CODE" in prompt:
            return CODE_ANSWER
        if "PAUSE" in prompt:
            return ", а это вторая часть после долгой паузы.\n\n<<<END>>>"
        return "Привет! Это **ответ**.\n\n<<<END>>>"


def _stream(text: str, size: int = 60):
    for i in range(0, len(text), size):
        yield {"t": text[i : i + size]}
        time.sleep(0.01)


def start_server(scenario: Scenario) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # quiet
            pass

        def do_GET(self):
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for ev in scenario.events(data.get("prompt", ""), data.get("chat", "")):
                self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"
