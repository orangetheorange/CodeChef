/* Shared helpers for the student and teacher web apps. */
(function () {
  "use strict";

  const VERSIONS = { monaco: "0.52.2", marked: "15.0.12", dompurify: "3.2.6", katex: "0.16.22" };
  const CDN = "https://cdn.jsdelivr.net/npm/";
  const VENDOR = [
    // [local path, cdn url]
    ["/vendor/marked/marked.min.js", CDN + "marked@" + VERSIONS.marked + "/marked.min.js"],
    ["/vendor/dompurify/purify.min.js", CDN + "dompurify@" + VERSIONS.dompurify + "/dist/purify.min.js"],
    ["/vendor/katex/katex.min.js", CDN + "katex@" + VERSIONS.katex + "/dist/katex.min.js"],
    ["/vendor/katex/auto-render.min.js", CDN + "katex@" + VERSIONS.katex + "/dist/contrib/auto-render.min.js"],
  ];

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = () => { s.remove(); reject(new Error("failed " + src)); };
      document.head.appendChild(s);
    });
  }
  function loadCss(href) {
    const l = document.createElement("link");
    l.rel = "stylesheet"; l.href = href;
    document.head.appendChild(l);
    return l;
  }
  async function loadWithFallback(local, cdn) {
    try { await loadScript(local); return "local"; }
    catch (e) { await loadScript(cdn); return "cdn"; }
  }

  let libsPromise = null;
  function loadLibs() {
    if (!libsPromise) {
      libsPromise = (async () => {
        const css = loadCss("/vendor/katex/katex.min.css");
        css.onerror = () => loadCss(CDN + "katex@" + VERSIONS.katex + "/dist/katex.min.css");
        for (const [local, cdn] of VENDOR) {
          try { await loadWithFallback(local, cdn); } catch (e) { console.warn(e); }
        }
      })();
    }
    return libsPromise;
  }

  let monacoPromise = null;
  function loadMonaco() {
    if (!monacoPromise) {
      monacoPromise = (async () => {
        let base = "/vendor/monaco-editor/min/vs";
        try { await loadScript(base + "/loader.js"); }
        catch (e) {
          base = CDN + "monaco-editor@" + VERSIONS.monaco + "/min/vs";
          await loadScript(base + "/loader.js");
          // workers must be same-origin: bootstrap them through a data: URL
          window.MonacoEnvironment = {
            getWorkerUrl: () => "data:text/javascript;charset=utf-8," + encodeURIComponent(
              "self.MonacoEnvironment={baseUrl:'" + base.replace(/vs$/, "") + "'};importScripts('" + base + "/base/worker/workerMain.js');")
          };
        }
        window.require.config({ paths: { vs: base } });
        return new Promise((resolve) => window.require(["vs/editor/editor.main"], () => resolve(window.monaco)));
      })();
    }
    return monacoPromise;
  }

  async function api(method, path, body) {
    const opts = { method, headers: {}, credentials: "same-origin" };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const r = await fetch(path, opts);
    let data = null;
    const text = await r.text();
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = { error: text }; }
    if (!r.ok) {
      const err = new Error((data && data.error) || ("HTTP " + r.status));
      err.status = r.status;
      throw err;
    }
    return data;
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function renderMarkdown(el, md) {
    if (!window.marked || !window.DOMPurify) {
      el.innerHTML = "<pre>" + esc(md) + "</pre>";
      return;
    }
    // protect math from the markdown parser
    const math = [];
    const src = String(md || "").replace(/\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?!\s)[^$\n]+?(?<!\s)\$/g, (m) => {
      math.push(m);
      return "@@MATH" + (math.length - 1) + "@@";
    });
    let html = window.marked.parse(src, { gfm: true, breaks: false });
    html = window.DOMPurify.sanitize(html);
    html = html.replace(/@@MATH(\d+)@@/g, (_, i) => esc(math[+i]));
    el.innerHTML = html;
    if (window.renderMathInElement) {
      try {
        window.renderMathInElement(el, {
          delimiters: [
            { left: "$$", right: "$$", display: true }, { left: "\\[", right: "\\]", display: true },
            { left: "\\(", right: "\\)", display: false }, { left: "$", right: "$", display: false }],
          throwOnError: false,
        });
      } catch (e) { console.warn(e); }
    }
  }

  function toast(msg, kind) {
    let box = document.getElementById("toasts");
    if (!box) { box = document.createElement("div"); box.id = "toasts"; document.body.appendChild(box); }
    const t = document.createElement("div");
    t.className = "toast" + (kind === "error" ? " error" : "");
    t.textContent = msg;
    box.appendChild(t);
    setTimeout(() => t.remove(), kind === "error" ? 6000 : 3000);
  }

  const VERDICTS = {
    AC: "Accepted", WA: "Wrong Answer", TLE: "Time Limit Exceeded", MLE: "Memory Limit Exceeded",
    RE: "Runtime Error", CE: "Compilation Error", OLE: "Output Limit Exceeded", SE: "System Error",
    OK: "Finished", queued: "In queue", running: "Judging",
  };
  function verdictBadge(sub, long) {
    const v = sub.status && sub.status !== "done" ? sub.status : sub.verdict;
    const label = long ? (VERDICTS[v] || v) : (v === "queued" ? "Queued" : v === "running" ? "Judging" : v);
    const spin = v === "queued" || v === "running" ? '<span class="spinner"></span> ' : "";
    return '<span class="badge v-' + esc(v) + '" title="' + esc(VERDICTS[v] || v) + '">' + spin + esc(label) + "</span>";
  }

  function ago(ts) {
    if (!ts) return "";
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return Math.floor(s) + "s ago";
    if (s < 3600) return Math.floor(s / 60) + "m ago";
    if (s < 86400) return Math.floor(s / 3600) + "h ago";
    return new Date(ts * 1000).toLocaleDateString();
  }
  function clock(ts) { return ts ? new Date(ts * 1000).toLocaleString() : ""; }
  function mem(kb) { return kb ? (kb >= 1024 ? (kb / 1024).toFixed(1) + " MB" : kb + " KB") : ""; }

  function theme(set) {
    const saved = set || localStorage.getItem("cj:theme") ||
      (window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.dataset.theme = saved;
    if (set) localStorage.setItem("cj:theme", set);
    if (window.monaco) window.monaco.editor.setTheme(saved === "dark" ? "vs-dark" : "vs");
    return saved;
  }
  theme();

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(() => copyFallback(text));
    }
    return copyFallback(text);
  }
  function copyFallback(text) {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
    return Promise.resolve();
  }

  function modal(title, bodyHtml, opts) {
    opts = opts || {};
    const bg = document.createElement("div");
    bg.className = "modal-bg";
    bg.innerHTML = '<div class="modal" style="' + (opts.width ? "width:min(" + opts.width + ",100%)" : "") + '">' +
      '<div class="modal-h"><h2>' + esc(title) + '</h2><span class="spacer"></span><span class="mh-actions"></span>' +
      '<button class="ghost close" title="Close (Esc)">✕</button></div><div class="modal-b"></div></div>';
    bg.querySelector(".modal-b").innerHTML = bodyHtml;
    const close = () => { bg.remove(); document.removeEventListener("keydown", onKey); if (opts.onClose) opts.onClose(); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    bg.querySelector(".close").onclick = close;
    bg.addEventListener("mousedown", (e) => { if (e.target === bg) close(); });
    document.addEventListener("keydown", onKey);
    document.body.appendChild(bg);
    return { el: bg, body: bg.querySelector(".modal-b"), actions: bg.querySelector(".mh-actions"), close };
  }

  /* draggable splitter: gutter between a and b; horizontal (x) or vertical (y) */
  function splitter(gutter, target, axis, key, min) {
    min = min || 120;
    const saved = localStorage.getItem("cj:split:" + key);
    if (saved) target.style.flexBasis = saved;
    gutter.addEventListener("mousedown", (e) => {
      e.preventDefault();
      gutter.classList.add("drag");
      const start = axis === "x" ? e.clientX : e.clientY;
      const rect = target.getBoundingClientRect();
      const size0 = axis === "x" ? rect.width : rect.height;
      const sign = gutter.dataset.invert ? -1 : 1;
      const move = (ev) => {
        const d = ((axis === "x" ? ev.clientX : ev.clientY) - start) * sign;
        target.style.flexBasis = Math.max(min, size0 + d) + "px";
      };
      const up = () => {
        gutter.classList.remove("drag");
        document.removeEventListener("mousemove", move);
        document.removeEventListener("mouseup", up);
        localStorage.setItem("cj:split:" + key, target.style.flexBasis);
        window.dispatchEvent(new Event("resize"));
      };
      document.addEventListener("mousemove", move);
      document.addEventListener("mouseup", up);
    });
  }

  const DEFAULT_TEMPLATES = {
    python3: "import sys\n\ndef main():\n    data = sys.stdin.read().split()\n    \n\nmain()\n",
    java_old: "import java.util.*;\nimport java.io.*;\n\npublic class Main {\n    public static void main(String[] args) throws IOException {\n        BufferedReader br = new BufferedReader(new InputStreamReader(System.in));\n        \n    }\n}\n",
    java_new: "import java.util.*;\nimport java.io.*;\n\npublic class Main {\n    public static void main(String[] args) throws IOException {\n        BufferedReader br = new BufferedReader(new InputStreamReader(System.in));\n        \n    }\n}\n",
    cpp17: "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n    \n    return 0;\n}\n",
    cpp_new: "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n    \n    return 0;\n}\n",
  };

  window.CJ = { api, esc, renderMarkdown, toast, verdictBadge, VERDICTS, ago, clock, mem, theme, loadLibs,
    loadMonaco, copyText, modal, splitter, DEFAULT_TEMPLATES };
})();
