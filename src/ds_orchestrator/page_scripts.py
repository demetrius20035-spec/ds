"""JavaScript snippets evaluated inside the chat page."""

# Collects answer nodes, dropping the ones that sit inside a "thinking" block.
# Only a few ancestor levels are checked so that a broad selector such as
# [class*='think'] cannot accidentally match a page-level wrapper.
FIND_ANSWERS_JS = r"""
(opts) => {
  const seen = new Set();
  const out = [];
  for (const sel of opts.answer) {
    let nodes;
    try { nodes = document.querySelectorAll(sel); } catch (e) { continue; }
    for (const n of nodes) {
      if (seen.has(n)) continue;
      // drop nodes nested inside another matched answer node
      let p = n.parentElement, nested = false;
      while (p) { if (seen.has(p)) { nested = true; break; } p = p.parentElement; }
      if (nested) continue;
      let excluded = false;
      let a = n, depth = 0;
      while (a && depth < 5 && !excluded) {
        for (const ex of opts.exclude) {
          try { if (a.matches(ex)) { excluded = true; break; } } catch (e) {}
        }
        a = a.parentElement; depth++;
      }
      if (excluded) continue;
      seen.add(n);
      out.push(n);
    }
    if (out.length) break;  // first selector that matches wins
  }
  out.sort((x, y) => (x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1);
  return out;
}
"""

ANSWER_STATE_JS = r"""
(opts) => {
  const nodes = (%s)(opts);
  const last = nodes.length ? nodes[nodes.length - 1] : null;
  return { count: nodes.length, text: last ? (last.innerText || "") : "" };
}
""" % FIND_ANSWERS_JS.strip()

# Rendered HTML -> Markdown. inner_text() loses ``` fences, headings and lists,
# which is why code blocks were never found before.
DOM_TO_MARKDOWN_JS = r"""
(opts) => {
  const nodes = (%s)(opts);
  if (!nodes.length) return "";
  const root = nodes[nodes.length - 1];
  const skipSel = ["script", "style", "svg", "button", "textarea", "input"]
    .concat(opts.skip || []).join(",");
  const langSels = opts.codeLang || [];

  const isSkipped = (el) => { try { return el.matches(skipSel); } catch (e) { return false; } };

  function langOf(pre) {
    for (const n of [pre.querySelector("code"), pre]) {
      if (!n) continue;
      const m = String(n.className || "").match(/(?:language|lang)-([\w+#.-]+)/i);
      if (m) return m[1].toLowerCase();
    }
    let p = pre.parentElement;
    for (let i = 0; i < 3 && p && p !== root.parentElement; i++, p = p.parentElement) {
      for (const sel of langSels) {
        let l = null;
        try { l = p.querySelector(sel); } catch (e) {}
        if (l && !pre.contains(l)) {
          const t = (l.textContent || "").trim().split(/\s+/)[0] || "";
          if (/^[\w+#.-]{1,20}$/.test(t)) return t.toLowerCase();
        }
      }
    }
    return "";
  }

  function children(el, ctx) {
    let s = "";
    for (const c of el.childNodes) s += conv(c, ctx);
    return s;
  }

  function block(s) { s = s.trim(); return s ? "\n\n" + s + "\n\n" : ""; }

  function table(el) {
    const rows = [];
    for (const tr of el.querySelectorAll("tr")) {
      const cells = [...tr.children].filter(c => /^(TD|TH)$/.test(c.tagName))
        .map(c => children(c, {}).replace(/\s+/g, " ").trim().replace(/\|/g, "\\|"));
      if (cells.length) rows.push(cells);
    }
    if (!rows.length) return "";
    const w = Math.max(...rows.map(r => r.length));
    const line = r => "| " + [...r, ...Array(w - r.length).fill("")].join(" | ") + " |";
    const out = [line(rows[0]), "| " + Array(w).fill("---").join(" | ") + " |"];
    for (const r of rows.slice(1)) out.push(line(r));
    return "\n\n" + out.join("\n") + "\n\n";
  }

  function list(el, ctx) {
    const depth = (ctx.depth || 0);
    const ordered = el.tagName === "OL";
    let i = parseInt(el.getAttribute("start") || "1", 10);
    const items = [];
    for (const li of el.children) {
      if (li.tagName !== "LI") continue;
      const marker = ordered ? (i++) + ". " : "- ";
      let body = children(li, { depth: depth + 1 }).trim().replace(/\n{3,}/g, "\n\n");
      const pad = " ".repeat(marker.length);
      body = body.split("\n").map((l, k) => (k === 0 ? marker : (l ? pad : "")) + l).join("\n");
      items.push(body);
    }
    const s = items.join("\n");
    return depth ? "\n" + s + "\n" : "\n\n" + s + "\n\n";
  }

  function conv(node, ctx) {
    if (node.nodeType === 3) return node.nodeValue.replace(/\s+/g, " ");
    if (node.nodeType !== 1) return "";
    const el = node;
    if (isSkipped(el)) return "";
    if (el.classList && (el.classList.contains("katex-display"))) {
      const tex = el.querySelector("annotation[encoding='application/x-tex']");
      if (tex) return "\n\n$$" + tex.textContent.trim() + "$$\n\n";
    }
    if (el.classList && el.classList.contains("katex")) {
      const tex = el.querySelector("annotation[encoding='application/x-tex']");
      if (tex) return "$" + tex.textContent.trim() + "$";
    }
    const tag = el.tagName;
    switch (tag) {
      case "PRE": {
        const lang = langOf(el);
        const code = (el.querySelector("code") || el).textContent.replace(/\n+$/, "");
        // a block that itself contains ``` needs a longer fence
        const runs = code.match(/`{3,}/g) || [];
        const fence = "`".repeat(Math.max(3, ...runs.map(r => r.length + 1)));
        return "\n\n" + fence + lang + "\n" + code + "\n" + fence + "\n\n";
      }
      case "CODE": return "`" + el.textContent + "`";
      case "H1": case "H2": case "H3": case "H4": case "H5": case "H6":
        return block("#".repeat(+tag[1]) + " " + children(el, ctx).trim());
      case "P": return block(children(el, ctx));
      case "BR": return "\n";
      case "HR": return "\n\n---\n\n";
      case "STRONG": case "B": { const t = children(el, ctx).trim(); return t ? "**" + t + "**" : ""; }
      case "EM": case "I": { const t = children(el, ctx).trim(); return t ? "*" + t + "*" : ""; }
      case "DEL": case "S": { const t = children(el, ctx).trim(); return t ? "~~" + t + "~~" : ""; }
      case "A": {
        const t = children(el, ctx).trim();
        const href = el.getAttribute("href") || "";
        return href && t && href !== t && !href.startsWith("javascript:") ? `[${t}](${href})` : t;
      }
      case "IMG": return `![${el.getAttribute("alt") || ""}](${el.getAttribute("src") || ""})`;
      case "UL": case "OL": return list(el, ctx);
      case "TABLE": return table(el);
      case "BLOCKQUOTE":
        return block(children(el, ctx).trim().split("\n").map(l => "> " + l).join("\n"));
      case "DIV": case "SECTION": case "ARTICLE": case "LI": case "DETAILS": case "FIGURE":
        return "\n" + children(el, ctx) + "\n";
      default: return children(el, ctx);
    }
  }

  let md = children(root, {});
  md = md.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n");
  return md.trim();
}
""" % FIND_ANSWERS_JS.strip()

# Hook for providers whose "copy" button gives the exact source Markdown.
CLIPBOARD_HOOK_JS = r"""
(() => {
  if (window.__dsHooked) return;
  window.__dsHooked = true;
  window.__dsClipboard = null;
  const c = navigator.clipboard;
  if (c) {
    const w = c.writeText ? c.writeText.bind(c) : null;
    try {
      c.writeText = (t) => {
        window.__dsClipboard = String(t);
        return w ? w(t).catch(() => {}) : Promise.resolve();
      };
    } catch (e) {}
    const w2 = c.write ? c.write.bind(c) : null;
    if (w2) {
      try {
        c.write = async (items) => {
          try {
            for (const it of items) {
              if (it.types.includes("text/plain")) {
                window.__dsClipboard = await (await it.getType("text/plain")).text();
              }
            }
          } catch (e) {}
          return w2(items).catch(() => {});
        };
      } catch (e) {}
    }
  }
  window.addEventListener("copy", (e) => {
    try {
      let d = e.clipboardData && e.clipboardData.getData("text/plain");
      if (!d) {
        const a = document.activeElement;
        if (a && "value" in a && a.selectionEnd > a.selectionStart) {
          d = a.value.slice(a.selectionStart, a.selectionEnd);
        }
      }
      if (!d) d = String(document.getSelection() || "");
      if (d) window.__dsClipboard = d;
    } catch (e) {}
  });
})();
"""
