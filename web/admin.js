/* Teacher dashboard. */
(function () {
  "use strict";
  const { api, esc, renderMarkdown, toast, verdictBadge, VERDICTS, ago, clock, mem, theme, loadLibs, loadMonaco, copyText, modal, DEFAULT_TEMPLATES } = window.CJ;
  const $ = (id) => document.getElementById(id);
  const view = (name) => document.querySelector('.view[data-view="' + name + '"]');

  const S = { sys: null, langs: [], problems: [], students: [], filters: { problem_id: "", student_id: "" }, current: null, editors: [], es: null };
  const langName = (id) => (S.langs.find((l) => l.id === id) || {}).name || id;

  // ================================================================ auth
  async function boot() {
    $("themeBtn").onclick = () => theme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
    $("logoutBtn").onclick = async () => { await api("POST", "/api/admin/logout", {}); location.reload(); };
    loadLibs();
    const st = await api("GET", "/api/admin/state");
    if (st.logged_in) return enter();
    $("loginView").classList.remove("hidden");
    if (st.needs_setup) {
      $("loginTitle").textContent = "Welcome to ClassJudge";
      $("loginHint").textContent = st.is_local ? "Choose a teacher password to protect the dashboard." :
        "Open this page on the server Mac (https://localhost:…/admin) to finish setup.";
      $("pw2Field").classList.remove("hidden");
      $("loginBtn").textContent = "Set password";
      $("loginPw").autocomplete = "new-password";
    }
    $("loginForm").onsubmit = async (e) => {
      e.preventDefault();
      $("loginErr").textContent = "";
      try {
        if (st.needs_setup) {
          if ($("loginPw").value !== $("loginPw2").value) throw new Error("Passwords do not match");
          await api("POST", "/api/admin/setup", { password: $("loginPw").value });
        } else {
          await api("POST", "/api/admin/login", { password: $("loginPw").value });
        }
        $("loginView").classList.add("hidden");
        enter();
      } catch (err) { $("loginErr").textContent = err.message; }
    };
  }

  async function enter() {
    $("nav").classList.remove("hidden");
    $("logoutBtn").classList.remove("hidden");
    $("app").classList.remove("hidden");
    document.querySelectorAll("#nav button").forEach((b) => b.onclick = () => { location.hash = b.dataset.view; });
    S.sys = await api("GET", "/api/admin/system");
    S.langs = S.sys.languages;
    connectEvents();
    document.addEventListener("keydown", saveShortcut);
    window.addEventListener("hashchange", route);
    route();
  }

  function connectEvents() {
    if (S.es) S.es.close();
    const es = new EventSource("/api/admin/events");
    S.es = es;
    let timer = null;
    es.addEventListener("hello", () => $("liveDot").classList.remove("hidden"));
    es.onerror = () => $("liveDot").classList.add("hidden");
    const refresh = (kind) => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const v = currentView();
        if (v === "live") loadLive(false);
        else if (v === "scoreboard") renderScoreboard();
        else if (v === "problems" && kind !== "submission") renderProblems();
        else if (v === "students" && kind === "students") renderStudents();
      }, 400);
    };
    es.addEventListener("submission", () => refresh("submission"));
    es.addEventListener("students", () => refresh("students"));
    es.addEventListener("problems", () => refresh("problems"));
  }

  // ================================================================ routing
  function currentView() { return (location.hash.slice(1) || "live").split("/")[0]; }
  function route() {
    const [name, arg] = (location.hash.slice(1) || "live").split("/");
    const map = { live: renderLive, problems: renderProblems, edit: () => renderEditor(decodeURIComponent(arg || "")), new: () => renderEditor(null),
      students: renderStudents, scoreboard: renderScoreboard, settings: renderSettings };
    const fn = map[name] || renderLive;
    const vname = name === "edit" || name === "new" ? "editor" : (map[name] ? name : "live");
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.dataset.view === vname));
    document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === (vname === "editor" ? "problems" : vname)));
    if (vname !== "editor") disposeEditors();
    fn();
  }
  function disposeEditors() { S.editors.forEach((e) => { try { e.dispose(); } catch (x) { /* ignore */ } }); S.editors = []; }

  // ================================================================ live
  async function renderLive() {
    const v = view("live");
    const urls = S.sys.student_urls.map((u) => '<span class="url" data-copy="' + esc(u) + '" title="Click to copy">' + esc(u) + "</span>").join("");
    v.innerHTML = '<div class="page-h"><h1>Live submissions</h1><span class="spacer"></span></div>' +
      '<div class="card" style="margin-bottom:16px"><div class="card-b"><div class="row wrap"><b>Students open:</b><div class="urlbox">' + urls + "</div></div>" +
      '<div class="muted small" style="margin-top:6px">Students must be on the same network. With the self-signed certificate their browser shows a warning once — they choose “Advanced → Proceed”.</div></div></div>' +
      '<div class="cols3" style="margin-bottom:16px" id="stats"></div>' +
      '<div class="card"><div class="card-h"><div class="filters"><select id="fProblem"><option value="">All problems</option></select>' +
      '<select id="fStudent"><option value="">All students</option></select></div><span class="spacer"></span><span class="muted small" id="liveCount"></span></div>' +
      '<div class="table-wrap" id="liveTable"></div></div>';
    v.querySelectorAll("[data-copy]").forEach((el) => el.onclick = () => copyText(el.dataset.copy).then(() => toast("Copied")));
    const [probs, studs] = await Promise.all([api("GET", "/api/admin/problems"), api("GET", "/api/admin/students")]);
    S.problems = probs; S.students = studs;
    $("fProblem").innerHTML += probs.map((p) => '<option value="' + esc(p.id) + '">' + esc(p.title) + "</option>").join("");
    $("fStudent").innerHTML += studs.map((s) => '<option value="' + s.id + '">' + esc(s.name) + "</option>").join("");
    $("fProblem").value = S.filters.problem_id; $("fStudent").value = S.filters.student_id;
    $("fProblem").onchange = () => { S.filters.problem_id = $("fProblem").value; loadLive(false); };
    $("fStudent").onchange = () => { S.filters.student_id = $("fStudent").value; loadLive(false); };
    loadLive(true);
  }

  async function loadLive() {
    if (!$("liveTable")) return;
    const q = new URLSearchParams({ limit: 300 });
    if (S.filters.problem_id) q.set("problem_id", S.filters.problem_id);
    if (S.filters.student_id) q.set("student_id", S.filters.student_id);
    const [subs, sys, studs] = await Promise.all([api("GET", "/api/admin/submissions?" + q), api("GET", "/api/admin/system"), api("GET", "/api/admin/students")]);
    S.sys = sys;
    const online = studs.filter((s) => Date.now() / 1000 - s.last_seen < 180).length;
    const ac = subs.filter((s) => s.verdict === "AC").length;
    $("stats").innerHTML = '<div class="card stat"><div class="n">' + online + " / " + studs.length + '</div><div class="l">Students online (last 3 min) / joined</div></div>' +
      '<div class="card stat"><div class="n">' + subs.length + (subs.length >= 300 ? "+" : "") + '</div><div class="l">Submissions shown · ' + ac + ' accepted</div></div>' +
      '<div class="card stat"><div class="n">' + sys.queue + '</div><div class="l">Waiting in judge queue · ' + sys.workers + " parallel workers</div></div>";
    $("liveCount").textContent = subs.length + " shown";
    if (!subs.length) { $("liveTable").innerHTML = '<div class="empty">No submissions yet.</div>'; return; }
    $("liveTable").innerHTML = subsTable(subs);
    bindSubsTable($("liveTable"));
  }

  function subsTable(subs) {
    return '<table class="grid"><thead><tr><th>#</th><th>When</th><th>Student</th><th>Problem</th><th>Language</th><th>Verdict</th>' +
      '<th class="num">Score</th><th class="num">Tests</th><th class="num">Time</th><th class="num">Memory</th></tr></thead><tbody>' +
      subs.map((s) => '<tr class="click" data-id="' + s.id + '"><td>' + s.id + '</td><td title="' + esc(clock(s.created_at)) + '">' + ago(s.created_at) +
        "</td><td>" + esc(s.student || "?") + "</td><td>" + esc(s.problem_title || s.problem_id) + "</td><td>" + esc(langName(s.language)) +
        "</td><td>" + verdictBadge(s) + '</td><td class="num">' + (s.status === "done" ? s.score + "/" + s.max_score : "") +
        '</td><td class="num">' + (s.status === "done" ? s.passed + "/" + s.total : "") + '</td><td class="num">' + (s.time_ms ? s.time_ms + " ms" : "") +
        '</td><td class="num">' + mem(s.memory_kb) + "</td></tr>").join("") + "</tbody></table>";
  }
  function bindSubsTable(el) { el.querySelectorAll("tr.click").forEach((tr) => tr.onclick = () => openSubmission(+tr.dataset.id)); }

  async function openSubmission(id) {
    const s = await api("GET", "/api/admin/submissions/" + id);
    const m = modal("Submission #" + s.id + " — " + (s.student || "?") + " · " + (s.problem_title || s.problem_id),
      '<div class="row wrap" style="margin-bottom:10px">' + verdictBadge(s, true) +
      (s.status === "done" ? "<span>Score <b>" + s.score + "/" + s.max_score + "</b></span><span>Passed <b>" + s.passed + "/" + s.total + "</b></span>" : "") +
      '<span class="muted">' + esc(langName(s.language)) + " · " + esc(clock(s.created_at)) + " · " + (s.time_ms || 0) + " ms · " + mem(s.memory_kb) + "</span></div>" +
      '<div class="code-view" id="subCode"></div>' +
      (s.compile_output ? '<h4>Compiler / system output</h4><pre>' + esc(s.compile_output) + "</pre>" : "") +
      '<h4>Tests</h4><div id="subTests"></div>');
    m.actions.innerHTML = '<button class="sm" id="rejudgeBtn">Rejudge</button> <button class="sm danger" id="delSubBtn">Delete</button>';
    $("rejudgeBtn").onclick = async () => { await api("POST", "/api/admin/submissions/" + id + "/rejudge", {}); toast("Queued for rejudge"); m.close(); };
    $("delSubBtn").onclick = async () => { if (!confirm("Delete this submission?")) return; await api("DELETE", "/api/admin/submissions/" + id, {}); m.close(); loadLive(); };
    const res = s.results || [];
    $("subTests").innerHTML = res.length ? res.map((r, i) =>
      '<div class="tres"><b>#' + (r.idx + 1) + '</b><span class="muted small">' + (r.is_sample ? "sample" : "hidden") + "</span>" +
      '<span class="badge v-' + esc(r.verdict) + '">' + esc(r.verdict) + '</span><span class="muted small">' + r.time_ms + " ms · " + mem(r.memory_kb) +
      '</span><span><button class="sm ghost" data-t="' + i + '">Show details</button></span>' +
      '<div class="tres-detail hidden" id="td' + i + '"><div><h4>Input</h4><pre>' + esc(r.input) + "</pre></div><div><h4>Expected</h4><pre>" + esc(r.expected) +
      "</pre></div><div><h4>Output</h4><pre>" + esc(r.stdout) + "</pre></div>" + (r.stderr ? '<div style="grid-column:1/-1"><h4>stderr</h4><pre>' + esc(r.stderr) + "</pre></div>" : "") + "</div></div>").join("")
      : '<div class="muted">No test results.</div>';
    $("subTests").querySelectorAll("[data-t]").forEach((b) => b.onclick = () => $("td" + b.dataset.t).classList.toggle("hidden"));
    const monaco = await loadMonaco();
    const lang = S.langs.find((l) => l.id === s.language);
    const ed = monaco.editor.create($("subCode"), { value: s.code, language: lang ? lang.monaco : "plaintext", readOnly: true, automaticLayout: true,
      minimap: { enabled: false }, scrollBeyondLastLine: false, theme: document.documentElement.dataset.theme === "dark" ? "vs-dark" : "vs" });
    const oldClose = m.close;
    m.el.querySelector(".close").onclick = () => { ed.dispose(); oldClose(); };
  }

  // ================================================================ problems
  async function renderProblems() {
    const v = view("problems");
    v.innerHTML = '<div class="page-h"><h1>Problems</h1><span class="spacer"></span>' +
      '<button id="importBtn">Import JSON</button><a class="btn" href="/api/admin/export" download>Export all</a>' +
      '<button class="primary" id="newBtn">+ New problem</button></div><div class="card"><div class="table-wrap" id="probTable"></div></div>' +
      '<input type="file" id="importFile" accept=".json,application/json" class="hidden">' +
      '<p class="muted small">Tip: turn on <b>AI tools (MCP)</b> in Settings and ask your AI assistant to “create a ClassJudge problem about …”. New problems start hidden until you publish them.</p>';
    $("newBtn").onclick = () => { location.hash = "new"; };
    $("importBtn").onclick = () => $("importFile").click();
    $("importFile").onchange = async () => {
      const f = $("importFile").files[0];
      if (!f) return;
      try {
        const data = JSON.parse(await f.text());
        const r = await api("POST", "/api/admin/import", Array.isArray(data) ? { problems: data } : data);
        toast("Imported " + r.created.length + " problem(s)");
        renderProblems();
      } catch (e) { toast(e.message, "error"); }
    };
    S.problems = await api("GET", "/api/admin/problems");
    if (!S.problems.length) { $("probTable").innerHTML = '<div class="empty">No problems yet. Create one, import a JSON file, or let your AI assistant write some.</div>'; return; }
    $("probTable").innerHTML = '<table class="grid"><thead><tr><th>Title</th><th>ID</th><th>Difficulty</th><th>Visible to students</th><th class="num">Tests</th>' +
      '<th class="num">Solved by</th><th class="num">Submissions</th><th>Updated</th><th></th></tr></thead><tbody>' +
      S.problems.map((p) => '<tr class="click" data-id="' + esc(p.id) + '"><td><b>' + esc(p.title) + "</b>" + (p.tags.length ? ' <span class="muted small">' + esc(p.tags.join(", ")) + "</span>" : "") +
        '</td><td class="mono small">' + esc(p.id) + '</td><td class="diff-' + esc(p.difficulty) + '">' + esc(p.difficulty) +
        '</td><td><label class="switch" title="Publish / hide"><input type="checkbox" data-pub="' + esc(p.id) + '"' + (p.published ? " checked" : "") + '><span></span></label></td>' +
        '<td class="num">' + p.test_count + '</td><td class="num">' + p.solvers + '</td><td class="num">' + p.submissions + "</td><td>" + ago(p.updated_at) +
        '</td><td><button class="sm ghost" data-up="' + esc(p.id) + '" title="Move up">↑</button><button class="sm ghost" data-down="' + esc(p.id) + '" title="Move down">↓</button></td></tr>').join("") + "</tbody></table>";
    $("probTable").querySelectorAll("tr.click").forEach((tr) => tr.onclick = (e) => {
      if (e.target.closest(".switch") || e.target.closest("button")) return;
      location.hash = "edit/" + encodeURIComponent(tr.dataset.id);
    });
    $("probTable").querySelectorAll("[data-pub]").forEach((cb) => cb.onchange = async () => {
      try { await api("PUT", "/api/admin/problems/" + encodeURIComponent(cb.dataset.pub), { published: cb.checked }); toast(cb.checked ? "Published" : "Hidden"); }
      catch (e) { toast(e.message, "error"); cb.checked = !cb.checked; }
    });
    const move = async (id, dir) => {
      const list = S.problems.slice();
      const i = list.findIndex((p) => p.id === id), j = i + dir;
      if (j < 0 || j >= list.length) return;
      [list[i], list[j]] = [list[j], list[i]];
      await Promise.all(list.map((p, k) => api("PUT", "/api/admin/problems/" + encodeURIComponent(p.id), { sort_order: k + 1 })));
      renderProblems();
    };
    $("probTable").querySelectorAll("[data-up]").forEach((b) => b.onclick = () => move(b.dataset.up, -1));
    $("probTable").querySelectorAll("[data-down]").forEach((b) => b.onclick = () => move(b.dataset.down, 1));
  }

  // ================================================================ problem editor
  const NEW_STATEMENT = "Describe the task here. You can use **Markdown** and math like $1 \\le n \\le 10^5$.\n\n## Input\n\nThe first line contains ...\n\n## Output\n\nPrint ...\n\n## Constraints\n\n- $1 \\le n \\le 1000$\n";

  async function renderEditor(id) {
    disposeEditors();
    const v = view("editor");
    v.innerHTML = '<div class="empty"><span class="spinner"></span></div>';
    let p;
    if (id) {
      try { p = await api("GET", "/api/admin/problems/" + encodeURIComponent(id)); }
      catch (e) { v.innerHTML = '<div class="empty">' + esc(e.message) + "</div>"; return; }
    } else {
      p = { id: "", title: "", statement: NEW_STATEMENT, difficulty: "Easy", tags: [], time_limit_ms: 2000, memory_limit_mb: 256, languages: [],
        starter_code: {}, checker: "tokens", published: false, tests: [{ input: "", output: "", is_sample: true, points: 1, explanation: "" }] };
    }
    S.current = { p, isNew: !id, starterLang: "python3", models: {} };
    const settings = await api("GET", "/api/admin/settings");
    const checkers = settings.checkers;
    const langChecks = S.langs.map((l) => '<label class="check"><input type="checkbox" data-lang="' + l.id + '"' + (p.languages.includes(l.id) ? " checked" : "") + "> " + esc(l.name) + "</label>").join("");
    v.innerHTML = '<div class="page-h"><a href="#problems">← Problems</a><h1>' + (id ? esc(p.title) : "New problem") + '</h1><span class="spacer"></span>' +
      (id ? '<a class="btn" href="/api/admin/export?id=' + encodeURIComponent(id) + '" download>Export</a><button id="viewSubsBtn">Submissions</button><button id="rejudgeAllBtn">Rejudge all</button><button class="danger" id="delBtn">Delete</button>' : "") +
      '<button class="primary" id="saveBtn">Save</button></div>' +
      '<div class="ed-grid"><div class="stack">' +
      '<div class="card"><h3>Statement</h3><div class="card-b"><div class="form-grid">' +
      '<label class="field full">Title<input type="text" id="fTitle" value="' + esc(p.title) + '"></label></div>' +
      '<div class="md-split" style="margin-top:12px"><textarea id="fStatement" class="mono" spellcheck="false">' + esc(p.statement) + '</textarea><div class="preview md" id="mdPreview"></div></div>' +
      '<div class="muted small" style="margin-top:6px">Markdown with $inline$ and $$display$$ math (KaTeX). Sample tests are shown below the statement automatically.</div></div></div>' +
      '<div class="card"><h3>Test cases <span class="muted small" id="testSummary"></span><span class="spacer"></span><button class="sm" id="addTest">+ Add test</button></h3><div class="card-b" id="tests"></div></div>' +
      '<div class="card"><h3>Reference solution <span class="muted small">— computes expected outputs and checks your tests</span></h3><div class="card-b">' +
      '<div class="row wrap" style="margin-bottom:8px"><select id="refLang">' + S.langs.filter((l) => l.available).map((l) => '<option value="' + l.id + '">' + esc(l.name) + "</option>").join("") + '</select>' +
      '<span class="spacer"></span><button id="genMissing">Fill empty outputs</button><button id="genAll">Regenerate all outputs</button><button class="primary" id="validateBtn">Test against all tests</button></div>' +
      '<div class="mini-editor" id="refEditor"></div><div id="refResult" style="margin-top:10px"></div></div></div>' +
      '<div class="card"><h3>Starter code <span class="muted small">— optional template students start with</span></h3><div class="card-b">' +
      '<div class="lang-tabs" id="starterTabs">' + S.langs.map((l) => '<button class="sm" data-st="' + l.id + '">' + esc(l.name) + "</button>").join("") + "</div>" +
      '<div class="mini-editor" id="starterEditor"></div><div class="muted small" style="margin-top:6px">Leave empty to use the default template. <button class="sm ghost" id="clearStarter">Clear this language</button></div></div></div>' +
      '</div><div class="ed-side">' +
      '<div class="card"><h3>Settings</h3><div class="card-b stack" style="gap:12px">' +
      '<label class="check"><span class="switch"><input type="checkbox" id="fPublished"' + (p.published ? " checked" : "") + '><span></span></span> Visible to students</label>' +
      '<label class="field">ID (used in URLs)<input type="text" id="fId" value="' + esc(p.id) + '"' + (id ? " disabled" : ' placeholder="from title"') + "></label>" +
      '<label class="field">Difficulty<select id="fDifficulty">' + ["", "Easy", "Medium", "Hard"].map((d) => "<option" + (p.difficulty === d ? " selected" : "") + ">" + d + "</option>").join("") + "</select></label>" +
      '<label class="field">Tags (comma separated)<input type="text" id="fTags" value="' + esc(p.tags.join(", ")) + '"></label>' +
      '<div class="row"><label class="field grow">Time limit (ms)<input type="number" id="fTime" min="100" max="60000" step="100" value="' + p.time_limit_ms + '"></label>' +
      '<label class="field grow">Memory (MB)<input type="number" id="fMem" min="16" max="4096" value="' + p.memory_limit_mb + '"></label></div>' +
      '<label class="field">Output checking<select id="fChecker">' + checkers.map((c) => '<option value="' + c + '"' + (p.checker === c ? " selected" : "") + ">" + checkerLabel(c) + "</option>").join("") +
      (checkers.includes(p.checker) ? "" : '<option selected value="' + esc(p.checker) + '">' + esc(p.checker) + "</option>") + "</select></label>" +
      '<div class="field"><span class="muted small" style="font-weight:500">Allowed languages (none checked = all)</span><div class="langs-check">' + langChecks + "</div></div>" +
      '<div class="muted small">Time limits are multiplied per language (Settings → Time multipliers) so Python and Java get extra time.</div>' +
      "</div></div></div></div>";

    // statement preview
    await loadLibs();
    const upd = () => renderMarkdown($("mdPreview"), $("fStatement").value);
    let t = null;
    $("fStatement").addEventListener("input", () => { clearTimeout(t); t = setTimeout(upd, 200); });
    upd();
    renderTests();
    $("addTest").onclick = () => { collectTests(); S.current.p.tests.push({ input: "", output: "", is_sample: false, points: 1, explanation: "" }); renderTests(); };
    $("saveBtn").onclick = save;
    if (id) {
      $("delBtn").onclick = async () => {
        if (!confirm("Delete “" + p.title + "”, all its tests and all submissions? This cannot be undone.")) return;
        await api("DELETE", "/api/admin/problems/" + encodeURIComponent(id), {});
        toast("Deleted"); location.hash = "problems";
      };
      $("viewSubsBtn").onclick = () => { S.filters = { problem_id: id, student_id: "" }; location.hash = "live"; };
      $("rejudgeAllBtn").onclick = async () => {
        if (!confirm("Rejudge every submission for this problem with the current tests?")) return;
        const r = await api("POST", "/api/admin/problems/" + encodeURIComponent(id) + "/rejudge", {});
        toast(r.queued + " submissions queued");
      };
    }
    // Monaco editors
    const monaco = await loadMonaco();
    if (currentView() !== "edit" && currentView() !== "new") return;
    const opts = { automaticLayout: true, minimap: { enabled: false }, scrollBeyondLastLine: false, fontSize: 13,
      theme: document.documentElement.dataset.theme === "dark" ? "vs-dark" : "vs" };
    const starterEd = monaco.editor.create($("starterEditor"), opts);
    const refEd = monaco.editor.create($("refEditor"), opts);
    S.editors.push(starterEd, refEd);
    S.current.starterEd = starterEd; S.current.refEd = refEd;
    const models = S.current.models;
    S.langs.forEach((l) => { models[l.id] = monaco.editor.createModel(p.starter_code[l.id] || "", l.monaco); });
    S.editors.push(...Object.values(models));
    const pickStarter = (lid) => {
      S.current.starterLang = lid;
      starterEd.setModel(models[lid]);
      document.querySelectorAll("#starterTabs button").forEach((b) => b.classList.toggle("active", b.dataset.st === lid));
    };
    document.querySelectorAll("#starterTabs button").forEach((b) => b.onclick = () => pickStarter(b.dataset.st));
    $("clearStarter").onclick = () => models[S.current.starterLang].setValue("");
    pickStarter("python3");
    // reference solution remembered per problem in this browser
    const refKey = "cj:ref:" + (id || "_new");
    const savedRef = JSON.parse(localStorage.getItem(refKey) || "null");
    const refLang = (savedRef && savedRef.language) || (S.langs.find((l) => l.available) || {}).id;
    $("refLang").value = refLang;
    const refModel = monaco.editor.createModel((savedRef && savedRef.code) || DEFAULT_TEMPLATES[refLang] || "", langMonaco(refLang));
    S.editors.push(refModel);
    refEd.setModel(refModel);
    $("refLang").onchange = () => { monaco.editor.setModelLanguage(refModel, langMonaco($("refLang").value)); saveRef(); };
    refModel.onDidChangeContent(() => saveRef());
    function saveRef() { localStorage.setItem(refKey, JSON.stringify({ language: $("refLang").value, code: refModel.getValue() })); }
    $("genMissing").onclick = () => generate(false);
    $("genAll").onclick = () => generate(true);
    $("validateBtn").onclick = validate;
  }

  function langMonaco(id) { return (S.langs.find((l) => l.id === id) || {}).monaco || "plaintext"; }
  function checkerLabel(c) {
    return { tokens: "Ignore whitespace (recommended)", lines: "Line by line (ignore trailing spaces)", exact: "Exact match", tokens_ci: "Ignore whitespace and case",
      "float:1e-6": "Numbers with tolerance 1e-6", "float:1e-4": "Numbers with tolerance 1e-4", "float:1e-9": "Numbers with tolerance 1e-9" }[c] || c;
  }
  function saveShortcut(e) {
    if ((e.metaKey || e.ctrlKey) && e.key === "s" && (currentView() === "edit" || currentView() === "new")) { e.preventDefault(); save(); }
  }

  function renderTests() {
    const tests = S.current.p.tests;
    const samples = tests.filter((t) => t.is_sample).length;
    $("testSummary").textContent = "— " + tests.length + " total, " + samples + " sample" + (samples === 1 ? "" : "s") + " (visible), " + (tests.length - samples) + " hidden";
    $("tests").innerHTML = tests.length ? tests.map((t, i) =>
      '<div class="test-card' + (t.is_sample ? " sample" : "") + '" data-i="' + i + '"><div class="th"><b>Test ' + (i + 1) + "</b>" +
      '<label class="check"><input type="checkbox" class="tSample"' + (t.is_sample ? " checked" : "") + "> Sample (shown to students)</label>" +
      '<label class="check">Points <input type="number" class="tPoints" min="0" value="' + t.points + '"></label><span class="spacer"></span>' +
      '<button class="sm ghost tUp" title="Move up">↑</button><button class="sm ghost tDown" title="Move down">↓</button><button class="sm ghost danger tDel" title="Delete test">✕</button></div>' +
      '<div class="tb"><label class="field">Input<textarea class="tIn" spellcheck="false">' + esc(t.input) + "</textarea></label>" +
      '<label class="field">Expected output<textarea class="tOut" spellcheck="false">' + esc(t.output) + "</textarea></label>" +
      (t.is_sample ? '<label class="field expl">Explanation (optional, Markdown)<textarea class="tExpl" rows="2">' + esc(t.explanation || "") + "</textarea></label>" : "") +
      "</div></div>").join("") : '<div class="muted">No tests yet.</div>';
    $("tests").querySelectorAll(".test-card").forEach((card) => {
      const i = +card.dataset.i;
      card.querySelector(".tSample").onchange = () => { collectTests(); renderTests(); };
      card.querySelector(".tDel").onclick = () => { collectTests(); S.current.p.tests.splice(i, 1); renderTests(); };
      card.querySelector(".tUp").onclick = () => { collectTests(); if (i > 0) { const a = S.current.p.tests; [a[i - 1], a[i]] = [a[i], a[i - 1]]; } renderTests(); };
      card.querySelector(".tDown").onclick = () => { collectTests(); const a = S.current.p.tests; if (i < a.length - 1) { [a[i + 1], a[i]] = [a[i], a[i + 1]]; } renderTests(); };
    });
  }

  function collectTests() {
    const tests = [];
    $("tests").querySelectorAll(".test-card").forEach((card) => {
      const ex = card.querySelector(".tExpl");
      tests.push({ input: card.querySelector(".tIn").value, output: card.querySelector(".tOut").value,
        is_sample: card.querySelector(".tSample").checked, points: +card.querySelector(".tPoints").value || 0, explanation: ex ? ex.value : "" });
    });
    S.current.p.tests = tests;
    return tests;
  }

  function collect() {
    const c = S.current;
    const starter = {};
    Object.entries(c.models || {}).forEach(([k, m]) => { const v = m.getValue(); if (v.trim()) starter[k] = v; });
    const data = {
      title: $("fTitle").value.trim(), statement: $("fStatement").value, difficulty: $("fDifficulty").value,
      tags: $("fTags").value.split(",").map((s) => s.trim()).filter(Boolean), time_limit_ms: +$("fTime").value, memory_limit_mb: +$("fMem").value,
      checker: $("fChecker").value, published: $("fPublished").checked,
      languages: Array.from(document.querySelectorAll("[data-lang]")).filter((x) => x.checked).map((x) => x.dataset.lang),
      tests: collectTests(),
    };
    if (c.models && Object.keys(c.models).length) data.starter_code = starter;
    if (c.isNew && $("fId").value.trim()) data.id = $("fId").value.trim();
    return data;
  }

  async function save() {
    const c = S.current;
    const data = collect();
    if (!data.title) { toast("Please enter a title", "error"); return null; }
    const btn = $("saveBtn");
    btn.disabled = true;
    try {
      let p;
      if (c.isNew) {
        p = await api("POST", "/api/admin/problems", data);
        const ref = localStorage.getItem("cj:ref:_new");
        if (ref) { localStorage.setItem("cj:ref:" + p.id, ref); localStorage.removeItem("cj:ref:_new"); }
        toast("Created");
        location.hash = "edit/" + encodeURIComponent(p.id);
      } else {
        p = await api("PUT", "/api/admin/problems/" + encodeURIComponent(c.p.id), data);
        toast("Saved");
        c.p = Object.assign(c.p, p);
      }
      return p;
    } catch (e) { toast(e.message, "error"); return null; }
    finally { btn.disabled = false; }
  }

  async function generate(all) {
    const c = S.current;
    const tests = collectTests();
    const idx = tests.map((t, i) => i).filter((i) => all || tests[i].output === "");
    if (!idx.length) { toast("No empty outputs to fill"); return; }
    if (all && !confirm("Overwrite the expected output of all " + idx.length + " tests with the reference solution's output?")) return;
    $("refResult").innerHTML = '<span class="spinner"></span> Running reference solution on ' + idx.length + " test(s)…";
    try {
      const r = await api("POST", "/api/admin/generate-outputs", { language: $("refLang").value, code: c.refEd.getValue(),
        inputs: idx.map((i) => tests[i].input), time_limit_ms: +$("fTime").value, memory_limit_mb: +$("fMem").value });
      idx.forEach((i, k) => { tests[i].output = r.outputs[k]; });
      renderTests();
      $("refResult").innerHTML = '<span class="badge v-AC">Filled ' + idx.length + " output(s)</span> <span class=\"muted\">Remember to Save.</span>";
    } catch (e) { $("refResult").innerHTML = "<pre>" + esc(e.message) + "</pre>"; }
  }

  async function validate() {
    const c = S.current;
    const saved = await save();
    if (!saved) return;
    if (c.isNew) return; // page reloads into edit mode; user can run again
    $("refResult").innerHTML = '<span class="spinner"></span> Judging…';
    try {
      const r = await api("POST", "/api/admin/problems/" + encodeURIComponent(c.p.id) + "/validate", { language: $("refLang").value, code: c.refEd.getValue() });
      let html = '<div class="row wrap">' + verdictBadge(r, true) + "<span>Passed <b>" + r.passed + "/" + r.total + "</b></span><span>Score <b>" + r.score + "/" + r.max_score + "</b></span>" +
        '<span class="muted">max ' + r.time_ms + " ms · " + mem(r.memory_kb) + "</span></div>";
      if (r.compile_output) html += "<pre>" + esc(r.compile_output) + "</pre>";
      html += '<div class="row wrap" style="margin-top:8px">' + r.results.map((x) => '<span class="badge v-' + x.verdict + '" title="' + esc(VERDICTS[x.verdict]) + '">#' + (x.idx + 1) + " " + x.verdict + " " + x.time_ms + "ms</span>").join("") + "</div>";
      const bad = r.results.find((x) => x.verdict !== "AC");
      if (bad) html += '<div style="margin-top:8px"><b>First failing test #' + (bad.idx + 1) + "</b> — program output:<pre>" + esc(bad.stdout) + "</pre>" + (bad.stderr ? "<pre>" + esc(bad.stderr) + "</pre>" : "") + "</div>";
      $("refResult").innerHTML = html;
    } catch (e) { $("refResult").innerHTML = "<pre>" + esc(e.message) + "</pre>"; }
  }

  // ================================================================ students
  async function renderStudents() {
    const v = view("students");
    const studs = await api("GET", "/api/admin/students");
    const st = await api("GET", "/api/admin/settings");
    v.innerHTML = '<div class="page-h"><h1>Students</h1><span class="muted">' + studs.length + ' joined</span><span class="spacer"></span>' +
      '<span class="muted small">Class code: <b>' + (st.class_code ? esc(st.class_code) : "none (anyone can join)") + '</b> · <a href="#settings">change</a></span></div>' +
      '<div class="card"><div class="table-wrap">' + (studs.length ? '<table class="grid"><thead><tr><th>Name</th><th>Joined</th><th>Last active</th><th class="num">Submissions</th><th class="num">Solved</th><th>PIN</th><th></th></tr></thead><tbody>' +
      studs.map((s) => '<tr><td><b>' + esc(s.name) + "</b></td><td>" + ago(s.created_at) + "</td><td>" + (Date.now() / 1000 - s.last_seen < 180 ? '<span class="dot ok"></span> online' : ago(s.last_seen)) +
        '</td><td class="num">' + s.submissions + '</td><td class="num">' + s.solved + "</td><td>" + (s.has_pin ? "set" : '<span class="muted">not set (next join sets it)</span>') +
        '</td><td><button class="sm" data-subs="' + s.id + '">Submissions</button> <button class="sm" data-reset="' + s.id + '" data-name="' + esc(s.name) + '">Reset PIN</button> ' +
        '<button class="sm danger" data-del="' + s.id + '" data-name="' + esc(s.name) + '">Remove</button></td></tr>').join("") + "</tbody></table>"
        : '<div class="empty">No students yet. Share the address from the Live page.</div>') + "</div></div>";
    v.querySelectorAll("[data-subs]").forEach((b) => b.onclick = () => { S.filters = { problem_id: "", student_id: b.dataset.subs }; location.hash = "live"; });
    v.querySelectorAll("[data-reset]").forEach((b) => b.onclick = async () => {
      if (!confirm("Reset the PIN of " + b.dataset.name + "? They will choose a new PIN the next time they join.")) return;
      await api("POST", "/api/admin/students/" + b.dataset.reset + "/reset-pin", {}); toast("PIN reset"); renderStudents();
    });
    v.querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => {
      if (!confirm("Remove " + b.dataset.name + " and ALL their submissions?")) return;
      await api("DELETE", "/api/admin/students/" + b.dataset.del, {}); toast("Removed"); renderStudents();
    });
  }

  // ================================================================ scoreboard
  async function renderScoreboard() {
    const v = view("scoreboard");
    const sb = await api("GET", "/api/admin/scoreboard");
    if (currentView() !== "scoreboard") return;
    v.innerHTML = '<div class="page-h"><h1>Scoreboard</h1><span class="spacer"></span><a class="btn" href="/api/admin/scoreboard.csv" download>Download CSV</a></div>' +
      '<div class="card"><div class="table-wrap">' + (sb.students.length && sb.problems.length ? '<table class="grid sb"><thead><tr><th>#</th><th>Student</th><th class="num">Solved</th>' +
      sb.problems.map((p) => '<th class="pcol" title="' + esc(p.title) + '">' + esc(p.title) + (p.published ? "" : ' <span class="muted">(hidden)</span>') + "</th>").join("") + "</tr></thead><tbody>" +
      sb.students.map((s, i) => "<tr><td>" + (i + 1) + "</td><td><b>" + esc(s.name) + '</b></td><td class="num">' + s.solved + "</td>" +
        sb.problems.map((p) => {
          const c = s.cells[p.id];
          if (!c) return '<td class="cell"></td>';
          const cls = c.solved ? "solved" : c.best_score > 0 ? "partial" : "tried";
          return '<td class="cell ' + cls + '" title="' + c.attempts + ' attempt(s)" data-s="' + s.id + '" data-p="' + esc(p.id) + '" style="cursor:pointer">' + c.best_score + "/" + c.max_score +
            '<div class="muted" style="font-size:10px">' + c.attempts + " try</div></td>";
        }).join("") + "</tr>").join("") + "</tbody></table>" : '<div class="empty">Nothing to show yet.</div>') + "</div></div>";
    v.querySelectorAll("td[data-s]").forEach((td) => td.onclick = () => { S.filters = { problem_id: td.dataset.p, student_id: td.dataset.s }; location.hash = "live"; });
  }

  // ================================================================ settings
  async function renderSettings() {
    const v = view("settings");
    const [st, sys] = await Promise.all([api("GET", "/api/admin/settings"), api("GET", "/api/admin/system")]);
    S.sys = sys;
    const mcp = sys.mcp;
    const tm = st.time_multiplier || {};
    v.innerHTML = '<div class="page-h"><h1>Settings</h1></div><div class="cols2">' +
      '<div class="stack"><div class="card"><h3>Classroom</h3><div class="card-b">' +
      '<div class="setting"><div class="d"><b>Class code</b><span>Students must type this to join. Leave empty to let anyone on the network join.</span></div><input type="text" id="sCode" value="' + esc(st.class_code) + '" style="width:140px"></div>' +
      '<div class="setting"><div class="d"><b>Allow new students</b><span>Turn off to stop new names from joining (existing students can still sign in).</span></div><label class="switch"><input type="checkbox" id="sJoin"' + (st.allow_join ? " checked" : "") + "><span></span></label></div>" +
      '<div class="setting"><div class="d"><b>Show hidden-test verdicts</b><span>Students see pass/fail per hidden test (never the test data).</span></div><label class="switch"><input type="checkbox" id="sHidden"' + (st.show_hidden_verdicts ? " checked" : "") + "><span></span></label></div>" +
      '<div class="setting"><div class="d"><b>Time multipliers</b><span>Each problem’s time limit is multiplied by this per language.</span></div></div>' +
      '<div class="row wrap">' + S.langs.map((l) => '<label class="field" style="width:100px">' + esc(l.name) + '<input type="number" step="0.1" min="0.1" data-tm="' + l.id + '" value="' + (tm[l.id] || 1) + '"></label>').join("") + "</div>" +
      '<div class="row" style="margin-top:12px"><span class="spacer"></span><button class="primary" id="saveClass">Save</button></div></div></div>' +
      '<div class="card"><h3>Languages on this Mac</h3><div class="card-b"><table class="grid"><tbody>' +
      S.langs.map((l) => "<tr><td><b>" + esc(l.name) + "</b></td><td>" + (l.available ? '<span class="badge v-AC">ready</span>' : '<span class="badge v-WA">missing</span>') +
        '</td><td class="small muted">' + esc(l.note || l.version) + "</td></tr>").join("") + "</tbody></table>" +
      '<p class="muted small">Change toolchains in <code>data/config.json</code> under <code>"languages"</code> (e.g. <code>{"java_old": {"release": 11}}</code> or a specific JDK path) and restart. See README.</p></div></div>' +
      '<div class="card"><h3>Account & server</h3><div class="card-b"><div class="row"><input type="password" id="newPw" placeholder="New teacher password" class="grow"><button id="savePw">Change password</button></div>' +
      '<div class="row" style="margin-top:14px"><span class="muted small">Stopping the server ends all student sessions’ ability to submit.</span><span class="spacer"></span><button class="danger solid" id="shutdownBtn">Stop server</button></div></div></div></div>' +
      '<div class="stack"><div class="card"><h3>AI tools (MCP) <span class="spacer"></span><label class="switch"><input type="checkbox" id="sMcp"' + (mcp.enabled ? " checked" : "") + "><span></span></label></h3><div class=\"card-b\">" +
      '<p style="margin-top:0">Lets AI assistants on <b>this Mac</b> (Claude Code, Claude Desktop, Cursor, VS Code, …) create problems, generate tests with a reference solution, publish them and review submissions. ' +
      "It listens only on 127.0.0.1 and needs the token below — students cannot reach it.</p>" +
      '<div class="row wrap"><span>Status: ' + (mcp.running ? '<span class="badge v-AC">running</span>' : '<span class="badge">off</span>') + '</span><span class="spacer"></span>' +
      '<label class="check">Port <input type="number" id="sMcpPort" value="' + st.mcp_port + '" style="width:90px"></label></div>' +
      '<h4>Claude Code</h4><div class="snippet"><pre>' + esc(mcp.claude_code) + '</pre><button class="sm" data-copy="claude_code">Copy</button></div>' +
      '<h4>Claude Desktop / stdio clients</h4><div class="muted small">Add to <code>~/Library/Application Support/Claude/claude_desktop_config.json</code>:</div>' +
      '<div class="snippet"><pre>' + esc(mcp.desktop_json) + '</pre><button class="sm" data-copy="desktop_json">Copy</button></div>' +
      '<h4>Other clients (Streamable HTTP)</h4><div class="snippet"><pre>' + esc(mcp.http_json) + '</pre><button class="sm" data-copy="http_json">Copy</button></div>' +
      '<div class="row"><span class="muted small">Token: <code id="tok">••••••••</code> <button class="sm ghost" id="showTok">show</button></span><span class="spacer"></span><button class="sm" id="regenTok">New token</button></div>' +
      '<h4>Try asking your AI</h4><pre>Create a ClassJudge problem for beginners about reversing a string, with 2 samples and 8 hidden tests including edge cases. Use a Python reference solution to generate outputs, then test it.</pre>' +
      "</div></div></div></div>";
    v.querySelectorAll("[data-copy]").forEach((b) => b.onclick = () => copyText(mcp[b.dataset.copy]).then(() => toast("Copied")));
    $("showTok").onclick = () => { $("tok").textContent = mcp.token; };
    $("saveClass").onclick = async () => {
      const t = {};
      v.querySelectorAll("[data-tm]").forEach((i) => { t[i.dataset.tm] = +i.value || 1; });
      try {
        await api("PUT", "/api/admin/settings", { class_code: $("sCode").value.trim(), allow_join: $("sJoin").checked, show_hidden_verdicts: $("sHidden").checked, time_multiplier: t });
        toast("Saved");
      } catch (e) { toast(e.message, "error"); }
    };
    const mcpSave = async (extra) => {
      try {
        await api("PUT", "/api/admin/settings", Object.assign({ mcp_enabled: $("sMcp").checked, mcp_port: +$("sMcpPort").value }, extra || {}));
        toast($("sMcp").checked ? "MCP server on" : "MCP server off");
      } catch (e) { toast(e.message, "error"); }
      renderSettings();
    };
    $("sMcp").onchange = () => mcpSave();
    $("sMcpPort").onchange = () => mcpSave();
    $("regenTok").onclick = () => { if (confirm("Create a new token? AI clients configured with the old token stop working until updated.")) mcpSave({ regenerate_mcp_token: true }); };
    $("savePw").onclick = async () => {
      try { await api("PUT", "/api/admin/settings", { new_password: $("newPw").value }); $("newPw").value = ""; toast("Password changed"); }
      catch (e) { toast(e.message, "error"); }
    };
    $("shutdownBtn").onclick = async () => {
      if (!confirm("Stop the ClassJudge server?")) return;
      await api("POST", "/api/admin/shutdown", {});
      document.body.innerHTML = '<div class="empty">ClassJudge has stopped. Start it again from the ClassJudge app or start.command.</div>';
    };
  }

  boot();
})();
