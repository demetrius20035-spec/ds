"""A tiny fake chat site that behaves like DeepSeek web: streamed SSE answer,
a "thinking" block, code blocks with a language banner, server-busy errors."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>mock chat</title></head>
<body>
<div id="log"></div>
<textarea id="chat-input" placeholder="Message"></textarea>
<script>
const log = document.getElementById("log");
const box = document.getElementById("chat-input");
const esc = s => s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
function render(md) {
  const out = []; const lines = md.split("\n"); let i = 0; let para = []; let list = [];
  const flushP = () => { if (para.length) out.push("<p>" + esc(para.join(" ")) + "</p>"); para = []; };
  const flushL = () => { if (list.length) out.push("<ul>" + list.map(x => "<li>" + esc(x) + "</li>").join("") + "</ul>"); list = []; };
  while (i < lines.length) {
    const l = lines[i];
    if (l.startsWith("```")) {
      flushP(); flushL();
      const lang = l.slice(3).trim(); const code = []; i++;
      while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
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
  const resp = await fetch("/api/v0/chat/completion", {method: "POST", body: JSON.stringify({prompt: text})});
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
        if (!answer) { answer = document.createElement("div"); answer.className = "ds-markdown"; msg.appendChild(answer); }
        md += d.t; answer.innerHTML = render(md);
      }
    }
  }
}
box.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault(); const t = box.value; if (!t.trim()) return; box.value = ""; send(t);
  }
});
</script></body></html>"""

LONG_HEAD = "# Глава\n\n" + "Это длинный связный текст про оркестратор. " * 30 + "и тут обрыв посреди"
LONG_TAIL = "продолжения фразы, которое закончилось.\n\nКонец главы.\n\n<<<END>>>"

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


class Scenario:
    def __init__(self) -> None:
        self.busy_left = 1
        self.prompts: list[str] = []

    def events(self, prompt: str):
        self.prompts.append(prompt)
        if "BUSY" in prompt and self.busy_left:
            self.busy_left -= 1
            yield {"t": "The server is busy. Please try again later."}
            return
        if "упали при запуске" in prompt:
            yield from _stream(FIX_ANSWER)
            return
        if prompt.startswith("Продолжай"):
            yield from _stream(LONG_TAIL)
            return
        if "LONG" in prompt:
            yield from _stream(LONG_HEAD)
            return
        if "CODE" in prompt:
            yield {"think": "Хм, нужно подумать про график..."}
            time.sleep(0.3)
            yield from _stream(CODE_ANSWER)
            return
        if "PAUSE" in prompt:
            yield from _stream("Первая часть ответа")
            time.sleep(3.0)  # longer than the idle timeout used in tests
            yield from _stream(", а это вторая часть после долгой паузы.\n\n<<<END>>>")
            return
        yield {"think": "думаю"}
        yield from _stream("Привет! Это **ответ**.\n\n<<<END>>>")


def _stream(text: str, size: int = 40):
    for i in range(0, len(text), size):
        yield {"t": text[i : i + size]}
        time.sleep(0.02)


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
            prompt = json.loads(self.rfile.read(length) or b"{}").get("prompt", "")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for ev in scenario.events(prompt):
                self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"
