/* Student web client. */
(function () {
  "use strict";
  const { api, esc, renderMarkdown, toast, verdictBadge, VERDICTS, ago, mem, theme, loadLibs, loadMonaco, splitter, DEFAULT_TEMPLATES } = window.CJ;
  const $ = (id) => document.getElementById(id);

  const state = { info: null, me: null, problems: [], problem: null, lang: null, editor: null, models: {}, polling: null, langs: [] };

  // ------------------------------------------------------------------ boot
  async function boot() {
    $("themeBtn").onclick = () => theme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
    $("toggleList").onclick = () => { $("probList").classList.toggle("collapsed"); window.dispatchEvent(new Event("resize")); };
    $("logoutBtn").onclick = async () => { await api("POST", "/api/logout", {}); location.reload(); };
    loadLibs();
    try { state.info = await api("GET", "/api/info"); }
    catch (e) { document.body.innerHTML = '<div class="empty">Cannot reach the ClassJudge server.</div>'; return; }
    state.langs = state.info.languages.filter((l) => l.available);
    if (state.info.me) start(state.info.me); else showJoin();
  }

  function showJoin() {
    $("joinView").classList.remove("hidden");
    if (state.info.class_code_required) $("codeField").classList.remove("hidden");
    const last = localStorage.getItem("cj:lastName");
    if (last) $("joinName").value = last;
    $("joinForm").onsubmit = async (e) => {
      e.preventDefault();
      $("joinErr").textContent = "";
      try {
        const r = await api("POST", "/api/join", { name: $("joinName").value, pin: $("joinPin").value, class_code: $("joinCode").value });
        localStorage.setItem("cj:lastName", r.me.name);
        $("joinView").classList.add("hidden");
        start(r.me);
      } catch (err) { $("joinErr").textContent = err.message; }
    };
  }

  async function start(me) {
    state.me = me;
    $("who").textContent = me.name;
    $("who").classList.remove("hidden");
    $("logoutBtn").classList.remove("hidden");
    $("mainView").classList.remove("hidden");
    splitter($("gutterX"), $("leftPane"), "x", "stmt", 260);
    splitter($("gutterY"), $("bottom"), "y", "bottom", 90);
    setupTabs();
    setupEditor();
    await refreshProblems();
    const want = location.hash.slice(1) || localStorage.getItem("cj:lastProblem");
    const p = state.problems.find((x) => x.id === want) || state.problems[0];
    if (p) openProblem(p.id);
    window.addEventListener("hashchange", () => {
      const id = location.hash.slice(1);
      if (id && (!state.problem || state.problem.id !== id)) openProblem(id);
    });
    setInterval(refreshProblems, 30000);
  }

  // ------------------------------------------------------------------ problems
  async function refreshProblems() {
    try { state.problems = await api("GET", "/api/problems"); }
    catch (e) { if (e.status === 401) location.reload(); return; }
    const box = $("probItems");
    if (!state.problems.length) {
      box.innerHTML = '<div class="empty small">No problems yet.<br>Your teacher will publish some soon.</div>';
      return;
    }
    box.innerHTML = state.problems.map((p) => {
      const s = p.status;
      const dot = !s ? "" : s.solved ? "ok" : s.best > 0 ? "part" : "bad";
      return '<div class="pitem' + (state.problem && state.problem.id === p.id ? " active" : "") + '" data-id="' + esc(p.id) + '">' +
        '<span class="dot ' + dot + '" title="' + (s ? (s.solved ? "Solved" : "Attempted") : "Not attempted") + '"></span>' +
        '<span class="t">' + esc(p.title) + "</span>" +
        (p.difficulty ? '<span class="d diff-' + esc(p.difficulty) + '">' + esc(p.difficulty) + "</span>" : "") + "</div>";
    }).join("");
    box.querySelectorAll(".pitem").forEach((el) => el.onclick = () => { location.hash = el.dataset.id; });
  }

  async function openProblem(id) {
    let p;
    try { p = await api("GET", "/api/problems/" + encodeURIComponent(id)); }
    catch (e) { toast(e.message, "error"); return; }
    state.problem = p;
    localStorage.setItem("cj:lastProblem", id);
    if (location.hash.slice(1) !== id) history.replaceState(null, "", "#" + id);
    document.querySelectorAll(".pitem").forEach((el) => el.classList.toggle("active", el.dataset.id === id));
    document.title = p.title + " · ClassJudge";
    await loadLibs();
    renderStatement(p);
    // languages
    const allowed = state.langs.filter((l) => !p.languages.length || p.languages.includes(l.id));
    const sel = $("langSel");
    sel.innerHTML = allowed.map((l) => '<option value="' + l.id + '">' + esc(l.name) + "</option>").join("");
    const prefer = localStorage.getItem("cj:lang:" + id) || localStorage.getItem("cj:lang") || (allowed[0] && allowed[0].id);
    state.lang = allowed.some((l) => l.id === prefer) ? prefer : allowed[0] && allowed[0].id;
    sel.value = state.lang || "";
    // samples into custom input
    const ss = $("sampleSel");
    ss.innerHTML = '<option value="">Custom input</option>' + p.samples.map((s, i) => '<option value="' + i + '">Sample ' + (i + 1) + "</option>").join("");
    const savedIn = localStorage.getItem("cj:stdin:" + id);
    if (savedIn != null) { $("stdin").value = savedIn; ss.value = ""; }
    else if (p.samples.length) { $("stdin").value = p.samples[0].input; ss.value = "0"; }
    else $("stdin").value = "";
    $("runOut").innerHTML = '<span class="muted">Press Run to see your program\'s output.</span>';
    $("runMeta").textContent = "";
    $("resultPane").innerHTML = '<div class="empty">Submit your code to see the result.</div>';
    await setEditorFor(id, state.lang);
    loadSubmissions();
  }

  function renderStatement(p) {
    const el = $("statement");
    const tl = p.time_limit_ms >= 1000 ? (p.time_limit_ms / 1000) + " s" : p.time_limit_ms + " ms";
    el.innerHTML = '<h1 class="title">' + esc(p.title) + "</h1>" +
      '<div class="limits">' +
      (p.difficulty ? '<span class="badge diff-' + esc(p.difficulty) + '">' + esc(p.difficulty) + "</span>" : "") +
      '<span class="badge">⏱ ' + tl + '</span><span class="badge">💾 ' + p.memory_limit_mb + " MB</span>" +
      (p.tags || []).map((t) => '<span class="badge">' + esc(t) + "</span>").join("") + "</div>" +
      '<div class="md" id="stmtMd"></div><div id="samples"></div>';
    renderMarkdown($("stmtMd"), p.statement);
    $("samples").innerHTML = p.samples.map((s, i) =>
      '<div class="sample"><div class="sh">Example ' + (i + 1) + '<span class="spacer"></span>' +
      '<button class="sm ghost" data-use="' + i + '" title="Put this input in the Input box">Use as input</button></div>' +
      '<div class="cols"><div><div class="lbl">Input<span class="spacer"></span><button class="sm ghost" data-copy="i' + i + '">Copy</button></div><pre>' + esc(s.input) + '</pre></div>' +
      '<div><div class="lbl">Output<span class="spacer"></span><button class="sm ghost" data-copy="o' + i + '">Copy</button></div><pre>' + esc(s.output) + "</pre></div></div>" +
      (s.explanation ? '<div class="expl md" data-expl="' + i + '"></div>' : "") + "</div>").join("");
    $("samples").querySelectorAll("[data-expl]").forEach((e) => renderMarkdown(e, p.samples[+e.dataset.expl].explanation));
    $("samples").querySelectorAll("[data-copy]").forEach((b) => b.onclick = () => {
      const s = p.samples[+b.dataset.copy.slice(1)];
      window.CJ.copyText(b.dataset.copy[0] === "i" ? s.input : s.output).then(() => toast("Copied"));
    });
    $("samples").querySelectorAll("[data-use]").forEach((b) => b.onclick = () => {
      $("stdin").value = p.samples[+b.dataset.use].input;
      $("sampleSel").value = b.dataset.use;
      localStorage.removeItem("cj:stdin:" + p.id);
      showTab("io");
    });
  }

  // ------------------------------------------------------------------ editor
  async function setupEditor() {
    const monaco = await loadMonaco();
    state.editor = monaco.editor.create($("editor"), {
      automaticLayout: true, fontSize: +(localStorage.getItem("cj:fontSize") || 14), minimap: { enabled: false },
      theme: document.documentElement.dataset.theme === "dark" ? "vs-dark" : "vs",
      scrollBeyondLastLine: false, tabSize: 4, insertSpaces: true, renderWhitespace: "selection",
      fixedOverflowWidgets: true, padding: { top: 8 },
    });
    state.editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => run());
    state.editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyMod.Shift | monaco.KeyCode.Enter, () => submit());
    state.editor.onDidChangeModelContent(() => saveCode());
    $("langSel").onchange = () => {
      state.lang = $("langSel").value;
      localStorage.setItem("cj:lang:" + state.problem.id, state.lang);
      localStorage.setItem("cj:lang", state.lang);
      setEditorFor(state.problem.id, state.lang);
    };
    $("resetBtn").onclick = () => {
      if (!confirm("Replace your code with the starter template?")) return;
      state.editor.setValue(starter(state.problem, state.lang));
    };
    $("runBtn").onclick = run;
    $("submitBtn").onclick = submit;
    $("stdin").addEventListener("input", () => { if (state.problem) localStorage.setItem("cj:stdin:" + state.problem.id, $("stdin").value); $("sampleSel").value = ""; });
    $("sampleSel").onchange = () => {
      const v = $("sampleSel").value;
      if (v !== "") { $("stdin").value = state.problem.samples[+v].input; localStorage.removeItem("cj:stdin:" + state.problem.id); }
    };
    document.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !e.defaultPrevented && document.activeElement && document.activeElement.id === "stdin") {
        e.preventDefault(); e.shiftKey ? submit() : run();
      }
    });
    if (state.problem && state.lang) setEditorFor(state.problem.id, state.lang);
  }

  function starter(p, lang) {
    return (p.starter_code && p.starter_code[lang]) || DEFAULT_TEMPLATES[lang] || "";
  }
  function codeKey(pid, lang) { return "cj:code:" + state.me.id + ":" + pid + ":" + lang; }

  async function setEditorFor(pid, lang) {
    if (!state.editor || !lang) return;
    const monaco = window.monaco;
    const key = codeKey(pid, lang);
    let model = state.models[key];
    if (!model) {
      const saved = localStorage.getItem(key);
      const l = state.langs.find((x) => x.id === lang);
      model = monaco.editor.createModel(saved != null ? saved : starter(state.problem, lang), l ? l.monaco : "plaintext");
      state.models[key] = model;
    }
    state.editor.setModel(model);
    state.editor.focus();
  }

  let saveTimer = null;
  function saveCode() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      if (state.problem && state.lang) localStorage.setItem(codeKey(state.problem.id, state.lang), state.editor.getValue());
    }, 300);
  }

  // ------------------------------------------------------------------ tabs
  function setupTabs() {
    document.querySelectorAll(".btabs button").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
  }
  function showTab(tab) {
    document.querySelectorAll(".btabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".bbody > [data-pane]").forEach((p) => p.classList.toggle("hidden", p.dataset.pane !== tab));
    if (tab === "subs") loadSubmissions();
  }

  // ------------------------------------------------------------------ run & submit
  async function run() {
    if (!state.problem || !state.editor) return;
    showTab("io");
    const btn = $("runBtn");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> Running';
    $("runMeta").textContent = "";
    try {
      const r = await api("POST", "/api/run", { problem_id: state.problem.id, language: state.lang, code: state.editor.getValue(), input: $("stdin").value });
      const out = $("runOut");
      if (r.verdict === "CE") {
        out.innerHTML = '<div class="stderr"><b>Compilation error</b>\n' + esc(r.compile_output) + "</div>";
      } else {
        let html = esc(r.stdout) || '<span class="muted">(no output)</span>';
        if (r.stderr) html += '<div class="stderr">' + esc(r.stderr) + "</div>";
        if (r.verdict !== "OK") html = '<div>' + verdictBadge({ verdict: r.verdict }, true) + "</div>" + html;
        if (r.matches !== undefined) html = '<div style="margin-bottom:6px">' + (r.matches ? '<span class="badge v-AC">✓ Matches the sample output</span>' : '<span class="badge v-WA">✗ Differs from the sample output</span>') + "</div>" + html;
        out.innerHTML = html;
      }
      $("runMeta").textContent = r.verdict === "CE" ? "" : r.time_ms + " ms · " + mem(r.memory_kb);
    } catch (e) {
      $("runOut").innerHTML = '<div class="stderr">' + esc(e.message) + "</div>";
    } finally {
      btn.disabled = false;
      btn.textContent = "▶ Run";
    }
  }

  async function submit() {
    if (!state.problem || !state.editor) return;
    const code = state.editor.getValue();
    if (!code.trim()) { toast("Your code is empty", "error"); return; }
    const btn = $("submitBtn");
    btn.disabled = true;
    try {
      const r = await api("POST", "/api/submit", { problem_id: state.problem.id, language: state.lang, code });
      showTab("result");
      watchSubmission(r.id);
    } catch (e) { toast(e.message, "error"); }
    finally { setTimeout(() => { btn.disabled = false; }, 1500); }
  }

  function watchSubmission(id) {
    clearTimeout(state.polling);
    const tick = async () => {
      let s;
      try { s = await api("GET", "/api/submissions/" + id); } catch (e) { return; }
      renderResult(s);
      if (s.status !== "done") state.polling = setTimeout(tick, 700);
      else { refreshProblems(); loadSubmissions(); if (s.verdict === "AC") toast("Accepted! 🎉"); }
    };
    tick();
  }

  function renderResult(s) {
    const pane = $("resultPane");
    const langName = (state.langs.find((l) => l.id === s.language) || {}).name || s.language;
    let html = '<div class="res-head"><span class="big">' + verdictBadge(s, true) + "</span>";
    if (s.status === "done" && s.verdict !== "CE") {
      html += "<span>Score <b>" + s.score + " / " + s.max_score + "</b></span><span>Passed <b>" + s.passed + " / " + s.total + "</b></span>" +
        '<span class="muted">' + s.time_ms + " ms · " + mem(s.memory_kb) + "</span>";
    }
    html += '<span class="muted">#' + s.id + " · " + esc(langName) + "</span></div>";
    if (s.verdict === "CE") html += "<pre>" + esc(s.compile_output) + "</pre>";
    else if (s.verdict === "SE") html += "<pre>" + esc(s.compile_output) + "</pre>";
    if (s.results && s.results.length) {
      html += '<div class="tests">' + s.results.map((r, i) =>
        '<div class="tcell' + (r.is_sample ? " clickable" : "") + '" data-i="' + i + '" title="' + esc(VERDICTS[r.verdict] || r.verdict) + '">' +
        '<div class="n">' + (r.is_sample ? "Sample " : "Test ") + (r.idx + 1) + "</div>" +
        '<span class="badge v-' + esc(r.verdict) + '">' + esc(r.verdict) + '</span> <span class="muted">' + r.time_ms + "ms</span></div>").join("") + "</div>";
      if (s.results.length < s.total) html += '<div class="muted small">Hidden test details are not shown.</div>';
      html += '<div id="testDetail"></div>';
    }
    pane.innerHTML = html;
    pane.querySelectorAll(".tcell.clickable").forEach((c) => c.onclick = () => {
      pane.querySelectorAll(".tcell").forEach((x) => x.classList.remove("sel"));
      c.classList.add("sel");
      const r = s.results[+c.dataset.i];
      $("testDetail").innerHTML = '<div class="detail-grid"><div><h4>Input</h4><pre>' + esc(r.input) + "</pre></div>" +
        "<div><h4>Expected output</h4><pre>" + esc(r.expected) + "</pre></div><div><h4>Your output</h4><pre>" + esc(r.stdout) + "</pre></div></div>" +
        (r.stderr ? '<h4 class="muted small">Errors</h4><pre class="stderr">' + esc(r.stderr) + "</pre>" : "");
    });
    const firstBad = pane.querySelector(".tcell.clickable");
    if (s.status === "done" && firstBad) {
      const bad = Array.from(pane.querySelectorAll(".tcell.clickable")).find((c) => s.results[+c.dataset.i].verdict !== "AC");
      (bad || firstBad).click();
    }
  }

  async function loadSubmissions() {
    if (!state.problem) return;
    const pane = $("subsPane");
    let subs;
    try { subs = await api("GET", "/api/submissions?problem_id=" + encodeURIComponent(state.problem.id)); }
    catch (e) { return; }
    if (!subs.length) { pane.innerHTML = '<div class="empty">No submissions yet for this problem.</div>'; return; }
    pane.innerHTML = '<table class="grid"><thead><tr><th>#</th><th>When</th><th>Language</th><th>Verdict</th><th class="num">Score</th><th class="num">Time</th><th></th></tr></thead><tbody>' +
      subs.map((s) => '<tr class="click" data-id="' + s.id + '"><td>' + s.id + "</td><td>" + ago(s.created_at) + "</td><td>" +
        esc((state.langs.find((l) => l.id === s.language) || {}).name || s.language) + "</td><td>" + verdictBadge(s) + '</td><td class="num">' +
        (s.status === "done" ? s.score + "/" + s.max_score : "") + '</td><td class="num">' + (s.time_ms || "") + ' ms</td>' +
        '<td><button class="sm" data-load="' + s.id + '">Load code</button></td></tr>').join("") + "</tbody></table>";
    pane.querySelectorAll("tr.click").forEach((tr) => tr.onclick = (e) => {
      if (e.target.dataset.load) return;
      showTab("result"); watchSubmission(+tr.dataset.id);
    });
    pane.querySelectorAll("[data-load]").forEach((b) => b.onclick = async () => {
      const s = await api("GET", "/api/submissions/" + b.dataset.load);
      if (!confirm("Replace the code in the editor with submission #" + s.id + "?")) return;
      if (s.language !== state.lang && Array.from($("langSel").options).some((o) => o.value === s.language)) {
        $("langSel").value = s.language; state.lang = s.language;
        await setEditorFor(state.problem.id, s.language);
      }
      state.editor.setValue(s.code);
    });
  }

  boot();
})();
