"""HTTP(S) server: static web clients plus the JSON API for students and the teacher."""

import hashlib
import hmac
import json
import mimetypes
import os
import queue
import re
import secrets
import socket
import ssl
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__
from .db import DB
from .events import EventBus
from .judge import CHECKERS, VERDICT_NAMES, Judge, check_output
from .mcp import MCPHandler, MCPServer
from .problems import ProblemError, ProblemStore

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(APP_DIR, "web")
COOKIE = "cj_session"
ADMIN_COOKIE = "cj_admin"
KEEP = 4096

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("application/json", ".map")


class HTTPError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 100_000).hex()


def lan_addresses():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return ips


def local_hostname():
    try:
        import subprocess
        name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                              timeout=5).stdout.strip()
        if name:
            return name + ".local"
    except Exception:
        pass
    return socket.gethostname()


# ==========================================================================
# application state
# ==========================================================================
class App:
    def __init__(self, config, data_dir):
        self.config = config
        self.data_dir = data_dir
        self.db = DB(data_dir)
        self.events = EventBus()
        self.judge = Judge(self.db, config, data_dir, self.events)
        self.problems = ProblemStore(self.db, self.judge)
        self.mcp = MCPHandler(self)
        self.mcp_server = MCPServer(self)
        self.started = time.time()
        self.scheme = "https" if config.get("https") else "http"
        self.shutdown_cb = None
        self._submit_times = {}

    # ---- MCP toggle ----
    def apply_mcp(self):
        want = bool(self.config.get("mcp_enabled"))
        if want and not self.mcp_server.running:
            self.mcp_server.start(int(self.config.get("mcp_port")))
        elif not want and self.mcp_server.running:
            self.mcp_server.stop()

    # ---- queries shared by API and MCP ----
    def list_submissions(self, problem_id=None, student_id=None, student_name=None, limit=100, offset=0,
                         include_code=False):
        where, args = [], []
        if problem_id:
            where.append("s.problem_id=?")
            args.append(problem_id)
        if student_id:
            where.append("s.student_id=?")
            args.append(int(student_id))
        if student_name:
            where.append("st.name=? COLLATE NOCASE")
            args.append(student_name)
        cols = ("s.id, s.problem_id, p.title AS problem_title, s.student_id, st.name AS student, s.language, "
                "s.status, s.verdict, s.score, s.max_score, s.passed, s.total, s.time_ms, s.memory_kb, "
                "s.created_at, s.judged_at")
        if include_code:
            cols += ", s.code"
        sql = ("SELECT %s FROM submissions s LEFT JOIN students st ON st.id=s.student_id "
               "LEFT JOIN problems p ON p.id=s.problem_id" % cols)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY s.id DESC LIMIT ? OFFSET ?"
        args += [max(1, min(int(limit), 1000)), max(0, int(offset))]
        return self.db.query(sql, args)

    def get_submission(self, sid):
        return self.db.one(
            "SELECT s.*, st.name AS student, p.title AS problem_title FROM submissions s "
            "LEFT JOIN students st ON st.id=s.student_id LEFT JOIN problems p ON p.id=s.problem_id WHERE s.id=?",
            (sid,))

    def scoreboard(self):
        problems = [{"id": p["id"], "title": p["title"], "published": bool(p["published"])}
                    for p in self.problems.list()]
        students = self.db.query("SELECT id, name, last_seen FROM students ORDER BY name")
        rows = self.db.query(
            "SELECT student_id, problem_id, MAX(CASE WHEN max_score>0 THEN score*1.0/max_score ELSE 0 END) AS best, "
            "MAX(score) AS best_score, MAX(max_score) AS max_score, COUNT(*) AS attempts, "
            "MAX(verdict='AC') AS solved FROM submissions WHERE status='done' GROUP BY student_id, problem_id")
        cells = {}
        for r in rows:
            cells.setdefault(r["student_id"], {})[r["problem_id"]] = {
                "best_score": r["best_score"], "max_score": r["max_score"], "attempts": r["attempts"],
                "solved": bool(r["solved"]), "ratio": round(r["best"] or 0, 4)}
        out = []
        for s in students:
            c = cells.get(s["id"], {})
            out.append({"id": s["id"], "name": s["name"], "last_seen": s["last_seen"], "cells": c,
                        "solved": sum(1 for v in c.values() if v["solved"]),
                        "total": round(sum(v["ratio"] for v in c.values()), 2)})
        out.sort(key=lambda r: (-r["solved"], -r["total"], r["name"].lower()))
        return {"problems": problems, "students": out}

    def system_info(self):
        port = self.config.get("port")
        hosts = [local_hostname()] + lan_addresses()
        urls = ["%s://%s:%s/" % (self.scheme, h, port) for h in hosts]
        mcp_url = "http://127.0.0.1:%s/mcp" % self.config.get("mcp_port")
        token = self.config.get("mcp_token")
        stdio = os.path.join(APP_DIR, "mcp_stdio.py")
        return {
            "version": __version__,
            "student_urls": urls,
            "languages": self.judge.language_list(),
            "workers": self.judge.workers,
            "queue": self.judge.queue.qsize(),
            "mcp": {
                "enabled": bool(self.config.get("mcp_enabled")),
                "running": self.mcp_server.running,
                "url": mcp_url,
                "token": token,
                "claude_code": 'claude mcp add --transport http classjudge %s --header "Authorization: Bearer %s"'
                               % (mcp_url, token),
                "stdio_command": ["/usr/bin/python3", stdio],
                "desktop_json": json.dumps({"mcpServers": {"classjudge": dict(
                    {"command": "/usr/bin/python3", "args": [stdio]},
                    **({} if os.path.realpath(self.data_dir) == os.path.realpath(os.path.join(APP_DIR, "data"))
                       else {"env": {"CLASSJUDGE_DATA": self.data_dir}}))}}, indent=2),
                "http_json": json.dumps({"mcpServers": {"classjudge": {
                    "type": "http", "url": mcp_url, "headers": {"Authorization": "Bearer " + token}}}}, indent=2),
            },
        }


# ==========================================================================
# request handler
# ==========================================================================
ROUTES = []


def route(method, pattern, role=None):
    rx = re.compile("^" + pattern + "$")

    def deco(fn):
        ROUTES.append((method, rx, role, fn))
        return fn
    return deco


class Handler(BaseHTTPRequestHandler):
    server_version = "ClassJudge/" + __version__
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, fmt, *args):
        if os.environ.get("CLASSJUDGE_DEBUG"):
            super().log_message(fmt, *args)

    @property
    def app(self):
        return self.server.app

    # ---- plumbing ----
    def _session(self):
        if hasattr(self, "_sess"):
            return self._sess
        self._sess = None
        name = ADMIN_COOKIE if self.path.startswith("/api/admin/") else COOKIE
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name and v:
                self._sess = self.app.db.get_session(v)
                break
        return self._sess

    def _is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def send_json(self, data, code=200, headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def set_cookie_header(self, token, max_age=60 * 60 * 24 * 180, admin=False):
        attrs = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (ADMIN_COOKIE if admin else COOKIE, token, max_age)
        if self.app.scheme == "https":
            attrs += "; Secure"
        return {"Set-Cookie": attrs}

    def _read_raw(self):
        if not hasattr(self, "_raw"):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 16 * 1024 * 1024:
                self.close_connection = True
                raise HTTPError(413, "Request too large")
            self._raw = self.rfile.read(n) if n else b""
        return self._raw

    def body(self):
        raw = self._read_raw()
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise HTTPError(400, "Invalid JSON")
        if not isinstance(data, dict):
            raise HTTPError(400, "Expected a JSON object")
        return data

    def dispatch(self, method):
        # one handler instance serves every request on a keep-alive connection
        for attr in ("_sess", "_raw"):
            if hasattr(self, attr):
                delattr(self, attr)
        try:
            url = urlparse(self.path)
            self.query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            path = url.path
            if method in ("POST", "PUT", "DELETE"):
                self._read_raw()  # always drain the body so keep-alive connections stay in sync
            if path.startswith("/api/"):
                if method in ("POST", "PUT", "DELETE"):
                    ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
                    if ctype != "application/json":  # blocks cross-site form posts (CSRF)
                        raise HTTPError(415, "Content-Type must be application/json")
                for m, rx, role, fn in ROUTES:
                    if m != method:
                        continue
                    match = rx.match(path)
                    if not match:
                        continue
                    sess = self._session()
                    if role == "admin" and (not sess or sess["role"] != "admin"):
                        raise HTTPError(401, "Teacher login required")
                    if role == "student":
                        if not sess or sess["role"] != "student":
                            raise HTTPError(401, "Please join first")
                        self.app.db.execute("UPDATE students SET last_seen=? WHERE id=?",
                                            (time.time(), sess["student_id"]))
                    result = fn(self, *match.groups())
                    if result is not None:
                        self.send_json(result)
                    return
                raise HTTPError(404, "Not found")
            if method != "GET":
                raise HTTPError(405, "Method not allowed")
            self.serve_static(path)
        except HTTPError as e:
            self.send_json({"error": e.message}, e.code)
        except (ProblemError, ValueError) as e:
            self.send_json({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass
        except Exception as e:
            traceback.print_exc()
            try:
                self.send_json({"error": "Internal server error: %s" % e}, 500)
            except Exception:
                pass

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def serve_static(self, path):
        if path in ("/", "/index.html"):
            path = "/index.html"
        elif path in ("/admin", "/admin/"):
            path = "/admin.html"
        rel = os.path.normpath(path.lstrip("/"))
        if rel.startswith("..") or os.path.isabs(rel):
            raise HTTPError(404, "Not found")
        full = os.path.join(WEB_DIR, rel)
        if not os.path.isfile(full):
            raise HTTPError(404, "Not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        size = os.path.getsize(full)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        if rel.startswith("vendor" + os.sep):
            self.send_header("Cache-Control", "public, max-age=604800")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with open(full, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)


# ==========================================================================
# public / student API
# ==========================================================================
def _svp(p):
    d = {k: p[k] for k in ("id", "title", "statement", "difficulty", "tags", "time_limit_ms",
                           "memory_limit_mb", "languages", "starter_code", "checker") if k in p}
    d["samples"] = [{"input": t["input"], "output": t["output"], "explanation": t["explanation"]}
                    for t in p.get("tests", []) if t["is_sample"]]
    return d


@route("GET", "/api/info")
def api_info(h):
    sess = h._session()
    me = None
    if sess and sess["role"] == "student":
        st = h.app.db.one("SELECT id, name FROM students WHERE id=?", (sess["student_id"],))
        me = st
    return {"version": __version__, "class_code_required": bool(h.app.config.get("class_code")),
            "allow_join": bool(h.app.config.get("allow_join")), "me": me,
            "languages": h.app.judge.language_list(), "verdicts": VERDICT_NAMES}


@route("POST", "/api/join")
def api_join(h):
    d = h.body()
    app = h.app
    name = re.sub(r"\s+", " ", str(d.get("name", ""))).strip()
    pin = str(d.get("pin", "")).strip()
    if not 1 <= len(name) <= 40:
        raise HTTPError(400, "Name must be 1-40 characters")
    if not re.match(r"^[0-9A-Za-z]{4,12}$", pin):
        raise HTTPError(400, "PIN must be 4-12 letters or digits")
    code = app.config.get("class_code") or ""
    if code and not hmac.compare_digest(str(d.get("class_code", "")).strip(), code):
        time.sleep(0.5)
        raise HTTPError(403, "Wrong class code")
    st = app.db.one("SELECT * FROM students WHERE name=? COLLATE NOCASE", (name,))
    now = time.time()
    if st:
        if st["pin_hash"] and not hmac.compare_digest(_pin_hash(pin, st["pin_salt"]), st["pin_hash"]):
            time.sleep(0.5)
            raise HTTPError(403, "This name is taken and the PIN does not match. Ask your teacher to reset it.")
        if not st["pin_hash"]:  # teacher reset the PIN: the next join sets it
            salt = secrets.token_hex(8)
            app.db.execute("UPDATE students SET pin_hash=?, pin_salt=? WHERE id=?", (_pin_hash(pin, salt), salt, st["id"]))
        sid = st["id"]
    else:
        if not app.config.get("allow_join"):
            raise HTTPError(403, "New students cannot join right now")
        salt = secrets.token_hex(8)
        sid = app.db.execute("INSERT INTO students(name, pin_hash, pin_salt, created_at, last_seen) VALUES (?,?,?,?,?)",
                             (name, _pin_hash(pin, salt), salt, now, now))
        app.events.publish("students", {"id": sid})
    token = secrets.token_urlsafe(32)
    app.db.create_session(token, "student", sid)
    h.send_json({"ok": True, "me": {"id": sid, "name": name}}, headers=h.set_cookie_header(token))


@route("POST", "/api/logout")
def api_logout(h):
    sess = h._session()
    if sess:
        h.app.db.delete_session(sess["token"])
    h.send_json({"ok": True}, headers=h.set_cookie_header("", 0))


def _status_map(app, student_id):
    rows = app.db.query("SELECT problem_id, MAX(verdict='AC') AS solved, MAX(score) AS best, COUNT(*) AS n "
                        "FROM submissions WHERE student_id=? AND status='done' GROUP BY problem_id", (student_id,))
    return {r["problem_id"]: {"solved": bool(r["solved"]), "best": r["best"], "attempts": r["n"]} for r in rows}


@route("GET", "/api/problems", "student")
def api_problems(h):
    st = _status_map(h.app, h._session()["student_id"])
    return [{"id": p["id"], "title": p["title"], "difficulty": p["difficulty"], "tags": p["tags"],
             "status": st.get(p["id"])} for p in h.app.problems.list(published_only=True)]


def _published_problem(app, pid):
    p = app.problems.get(pid)
    if not p or not p["published"]:
        raise HTTPError(404, "Problem not found")
    return p


@route("GET", "/api/problems/([^/]+)", "student")
def api_problem(h, pid):
    return _svp(_published_problem(h.app, pid))


def _check_code(h, d):
    code = str(d.get("code", ""))
    if len(code.encode("utf-8")) > int(h.app.config.get("max_code_kb") or 128) * 1024:
        raise HTTPError(400, "Code is too long")
    if not code.strip():
        raise HTTPError(400, "Code is empty")
    lang = d.get("language")
    if lang not in h.app.judge.languages or not h.app.judge.languages[lang].available:
        raise HTTPError(400, "Language not available")
    return code, lang


def _throttle(h, key, seconds):
    now = time.time()
    last = h.app._submit_times.get(key, 0)
    if now - last < seconds:
        raise HTTPError(429, "Slow down a little - try again in a second")
    h.app._submit_times[key] = now


@route("POST", "/api/run", "student")
def api_run(h):
    d = h.body()
    code, lang = _check_code(h, d)
    _throttle(h, ("run", h._session()["student_id"]), 1.5)
    tl, mem = 5000, 256
    if d.get("problem_id"):
        p = _published_problem(h.app, d["problem_id"])
        tl, mem = p["time_limit_ms"], p["memory_limit_mb"]
    stdin = str(d.get("input", ""))[:1 << 20]
    r = h.app.judge.run_custom(lang, code, stdin, tl, mem)
    if d.get("problem_id") and r["verdict"] == "OK":
        p = _published_problem(h.app, d["problem_id"])
        for t in p["tests"]:
            if t["is_sample"] and t["input"].strip() == stdin.strip():
                r["expected"] = t["output"]
                r["matches"] = check_output(t["output"], r["stdout"], p["checker"])
                break
    return r


@route("POST", "/api/submit", "student")
def api_submit(h):
    d = h.body()
    code, lang = _check_code(h, d)
    p = _published_problem(h.app, d.get("problem_id"))
    if p["languages"] and lang not in p["languages"]:
        raise HTTPError(400, "This language is not allowed for this problem")
    sid = h._session()["student_id"]
    _throttle(h, ("submit", sid), 3)
    sub = h.app.db.execute("INSERT INTO submissions(problem_id, student_id, language, code, created_at) "
                           "VALUES (?,?,?,?,?)", (p["id"], sid, lang, code, time.time()))
    h.app.events.publish("submission", {"id": sub, "status": "queued"})
    h.app.judge.enqueue(sub)
    return {"id": sub}


def _student_submission(app, s):
    show_hidden = app.config.get("show_hidden_verdicts")
    res = []
    for r in s.get("results") or []:
        e = {"idx": r["idx"], "verdict": r["verdict"], "time_ms": r["time_ms"], "memory_kb": r["memory_kb"],
             "is_sample": r["is_sample"], "points": r["points"]}
        if r["is_sample"]:
            e["stdout"] = r.get("stdout", "")
            e["stderr"] = r.get("stderr", "")
        if r["is_sample"] or show_hidden:
            res.append(e)
    s = {k: s[k] for k in ("id", "problem_id", "language", "status", "verdict", "score", "max_score",
                           "passed", "total", "time_ms", "memory_kb", "compile_output", "created_at",
                           "code") if k in s}
    s["results"] = res
    return s


@route("GET", "/api/submissions", "student")
def api_my_submissions(h):
    sid = h._session()["student_id"]
    return h.app.list_submissions(problem_id=h.query.get("problem_id"), student_id=sid, limit=100)


@route("GET", r"/api/submissions/(\d+)", "student")
def api_my_submission(h, sub_id):
    s = h.app.get_submission(int(sub_id))
    if not s or s["student_id"] != h._session()["student_id"]:
        raise HTTPError(404, "Submission not found")
    s = _student_submission(h.app, s)
    if s["results"] or s["status"] == "done":
        p = h.app.problems.get(s["problem_id"])
        if p:
            tests = p["tests"]
            for r in s["results"]:
                if r["is_sample"] and r["idx"] < len(tests) and tests[r["idx"]]["is_sample"]:
                    r["input"] = tests[r["idx"]]["input"]
                    r["expected"] = tests[r["idx"]]["output"]
    return s


# ==========================================================================
# teacher API
# ==========================================================================
@route("GET", "/api/admin/state")
def api_admin_state(h):
    sess = h._session()
    return {"logged_in": bool(sess and sess["role"] == "admin"),
            "needs_setup": not h.app.config.has_password(), "is_local": h._is_local()}


@route("POST", "/api/admin/setup")
def api_admin_setup(h):
    if h.app.config.has_password():
        raise HTTPError(400, "Already set up")
    if not h._is_local():
        raise HTTPError(403, "Initial setup must be done on the server Mac (open https://localhost:%s/admin)"
                        % h.app.config.get("port"))
    pw = str(h.body().get("password", ""))
    if len(pw) < 6:
        raise HTTPError(400, "Password must be at least 6 characters")
    h.app.config.set_password(pw)
    token = secrets.token_urlsafe(32)
    h.app.db.create_session(token, "admin")
    h.send_json({"ok": True}, headers=h.set_cookie_header(token, 60 * 60 * 24 * 30, admin=True))


@route("POST", "/api/admin/login")
def api_admin_login(h):
    pw = str(h.body().get("password", ""))
    if not h.app.config.check_password(pw):
        time.sleep(1)
        raise HTTPError(403, "Wrong password")
    token = secrets.token_urlsafe(32)
    h.app.db.create_session(token, "admin")
    h.send_json({"ok": True}, headers=h.set_cookie_header(token, 60 * 60 * 24 * 30, admin=True))


@route("GET", "/api/admin/system", "admin")
def api_admin_system(h):
    return h.app.system_info()


@route("GET", "/api/admin/problems", "admin")
def api_admin_problems(h):
    out = []
    counts = {r["problem_id"]: r for r in h.app.db.query(
        "SELECT problem_id, COUNT(*) AS subs, COUNT(DISTINCT CASE WHEN verdict='AC' THEN student_id END) AS solvers "
        "FROM submissions GROUP BY problem_id")}
    for p in h.app.problems.list():
        c = counts.get(p["id"], {})
        out.append({"id": p["id"], "title": p["title"], "difficulty": p["difficulty"], "tags": p["tags"],
                    "published": bool(p["published"]), "test_count": p["test_count"],
                    "sort_order": p["sort_order"], "submissions": c.get("subs", 0), "solvers": c.get("solvers", 0),
                    "updated_at": p["updated_at"]})
    return out


@route("POST", "/api/admin/problems", "admin")
def api_admin_create(h):
    p = h.app.problems.create(h.body())
    h.app.events.publish("problems", {"id": p["id"]})
    return p


@route("GET", "/api/admin/problems/([^/]+)", "admin")
def api_admin_problem(h, pid):
    p = h.app.problems.get(pid)
    if not p:
        raise HTTPError(404, "Problem not found")
    return p


@route("PUT", "/api/admin/problems/([^/]+)", "admin")
def api_admin_update(h, pid):
    p = h.app.problems.update(pid, h.body())
    h.app.events.publish("problems", {"id": pid})
    return p


@route("DELETE", "/api/admin/problems/([^/]+)", "admin")
def api_admin_delete(h, pid):
    h.app.problems.delete(pid)
    h.app.events.publish("problems", {"id": pid})
    return {"ok": True}


@route("POST", "/api/admin/problems/([^/]+)/validate", "admin")
def api_admin_validate(h, pid):
    d = h.body()
    return h.app.problems.validate_solution(pid, d.get("language"), str(d.get("code", "")))


@route("POST", "/api/admin/generate-outputs", "admin")
def api_admin_generate(h):
    d = h.body()
    fake = {"time_limit_ms": int(d.get("time_limit_ms") or 2000), "memory_limit_mb": int(d.get("memory_limit_mb") or 256)}
    outs = h.app.judge.generate_outputs(fake, [str(x) for x in d.get("inputs", [])], d.get("language"),
                                        str(d.get("code", "")))
    return {"outputs": outs}


@route("POST", "/api/admin/run", "admin")
def api_admin_run(h):
    d = h.body()
    code, lang = _check_code(h, d)
    return h.app.judge.run_custom(lang, code, str(d.get("input", "")))


@route("GET", "/api/admin/export", "admin")
def api_admin_export(h):
    data = {"format": "classjudge-problems", "version": 1, "problems": h.app.problems.export(h.query.get("id"))}
    body = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Disposition", 'attachment; filename="classjudge-problems.json"')
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


@route("POST", "/api/admin/import", "admin")
def api_admin_import(h):
    d = h.body()
    probs = d.get("problems")
    if probs is None and "title" in d:
        probs = [d]
    if not isinstance(probs, list):
        raise HTTPError(400, "Expected {\"problems\": [...]}")
    created = []
    for p in probs:
        created.append(h.app.problems.create(p)["id"])
    h.app.events.publish("problems", {})
    return {"created": created}


@route("GET", "/api/admin/submissions", "admin")
def api_admin_submissions(h):
    q = h.query
    return h.app.list_submissions(problem_id=q.get("problem_id"), student_id=q.get("student_id"),
                                  limit=int(q.get("limit", 200)), offset=int(q.get("offset", 0)))


@route("GET", r"/api/admin/submissions/(\d+)", "admin")
def api_admin_submission(h, sid):
    s = h.app.get_submission(int(sid))
    if not s:
        raise HTTPError(404, "Submission not found")
    tests = h.app.problems.tests(s["problem_id"])
    for r in s.get("results") or []:
        if r["idx"] < len(tests):
            r["input"] = tests[r["idx"]]["input"][:KEEP]
            r["expected"] = tests[r["idx"]]["output"][:KEEP]
    return s


@route("POST", r"/api/admin/submissions/(\d+)/rejudge", "admin")
def api_admin_rejudge(h, sid):
    sid = int(sid)
    if not h.app.db.one("SELECT 1 FROM submissions WHERE id=?", (sid,)):
        raise HTTPError(404, "Submission not found")
    h.app.db.execute("UPDATE submissions SET status='queued', verdict='' WHERE id=?", (sid,))
    h.app.judge.enqueue(sid)
    h.app.events.publish("submission", {"id": sid, "status": "queued"})
    return {"ok": True}


@route("POST", r"/api/admin/problems/([^/]+)/rejudge", "admin")
def api_admin_rejudge_problem(h, pid):
    ids = [r["id"] for r in h.app.db.query("SELECT id FROM submissions WHERE problem_id=? ORDER BY id", (pid,))]
    h.app.db.execute("UPDATE submissions SET status='queued', verdict='' WHERE problem_id=?", (pid,))
    for i in ids:
        h.app.judge.enqueue(i)
    h.app.events.publish("submission", {})
    return {"queued": len(ids)}


@route("DELETE", r"/api/admin/submissions/(\d+)", "admin")
def api_admin_delete_submission(h, sid):
    h.app.db.execute("DELETE FROM submissions WHERE id=?", (int(sid),))
    h.app.events.publish("submission", {"id": int(sid)})
    return {"ok": True}


@route("GET", "/api/admin/students", "admin")
def api_admin_students(h):
    return h.app.db.query(
        "SELECT st.id, st.name, st.created_at, st.last_seen, (st.pin_hash != '') AS has_pin, "
        "(SELECT COUNT(*) FROM submissions s WHERE s.student_id=st.id) AS submissions, "
        "(SELECT COUNT(DISTINCT problem_id) FROM submissions s WHERE s.student_id=st.id AND s.verdict='AC') AS solved "
        "FROM students st ORDER BY st.name")


@route("POST", r"/api/admin/students/(\d+)/reset-pin", "admin")
def api_admin_reset_pin(h, sid):
    h.app.db.execute("UPDATE students SET pin_hash='', pin_salt='' WHERE id=?", (int(sid),))
    h.app.db.execute("DELETE FROM sessions WHERE role='student' AND student_id=?", (int(sid),))
    return {"ok": True}


@route("DELETE", r"/api/admin/students/(\d+)", "admin")
def api_admin_delete_student(h, sid):
    sid = int(sid)
    with h.app.db.transaction() as c:
        c.execute("DELETE FROM submissions WHERE student_id=?", (sid,))
        c.execute("DELETE FROM sessions WHERE student_id=?", (sid,))
        c.execute("DELETE FROM students WHERE id=?", (sid,))
    h.app.events.publish("students", {"id": sid})
    return {"ok": True}


@route("GET", "/api/admin/scoreboard", "admin")
def api_admin_scoreboard(h):
    return h.app.scoreboard()


@route("GET", "/api/admin/scoreboard.csv", "admin")
def api_admin_scoreboard_csv(h):
    import csv
    import io
    sb = h.app.scoreboard()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["student", "solved", "total"] + [p["title"] for p in sb["problems"]])
    for s in sb["students"]:
        row = [s["name"], s["solved"], s["total"]]
        for p in sb["problems"]:
            c = s["cells"].get(p["id"])
            row.append("%s/%s" % (c["best_score"], c["max_score"]) if c else "")
        w.writerow(row)
    body = buf.getvalue().encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "text/csv; charset=utf-8")
    h.send_header("Content-Disposition", 'attachment; filename="scoreboard.csv"')
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


SETTING_KEYS = {"class_code": str, "allow_join": bool, "mcp_enabled": bool, "mcp_port": int,
                "show_hidden_verdicts": bool, "time_multiplier": dict}


@route("GET", "/api/admin/settings", "admin")
def api_admin_settings(h):
    out = {k: h.app.config.get(k) for k in SETTING_KEYS}
    out["checkers"] = CHECKERS
    return out


@route("PUT", "/api/admin/settings", "admin")
def api_admin_put_settings(h):
    d = h.body()
    upd = {}
    for k, typ in SETTING_KEYS.items():
        if k in d:
            v = d[k]
            if typ is dict:
                if not isinstance(v, dict):
                    raise HTTPError(400, "%s must be an object" % k)
                v = {str(a): float(b) for a, b in v.items()}
            else:
                v = typ(v)
            upd[k] = v
    if "mcp_port" in upd and not 1024 <= upd["mcp_port"] <= 65535:
        raise HTTPError(400, "MCP port must be 1024-65535")
    if d.get("regenerate_mcp_token"):
        upd["mcp_token"] = secrets.token_urlsafe(24)
    if d.get("new_password"):
        if len(d["new_password"]) < 6:
            raise HTTPError(400, "Password must be at least 6 characters")
        h.app.config.set_password(d["new_password"])
    restart_mcp = "mcp_port" in upd and upd["mcp_port"] != h.app.config.get("mcp_port")
    h.app.config.update(**upd)
    if restart_mcp and h.app.mcp_server.running:
        h.app.mcp_server.stop()
    try:
        h.app.apply_mcp()
    except OSError as e:
        h.app.config.update(mcp_enabled=False)
        raise HTTPError(400, "Could not start MCP server: %s" % e)
    return api_admin_settings(h)


@route("GET", "/api/admin/events", "admin")
def api_admin_events(h):
    q = h.app.events.subscribe()
    try:
        h.connection.settimeout(None)
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Cache-Control", "no-store")
        h.send_header("Connection", "close")
        h.end_headers()
        h.wfile.write(b"event: hello\ndata: {}\n\n")
        h.wfile.flush()
        while True:
            try:
                msg = q.get(timeout=15)
            except queue.Empty:
                msg = ": ping\n\n"
            h.wfile.write(msg.encode("utf-8"))
            h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError, ssl.SSLError):
        pass
    finally:
        h.app.events.unsubscribe(q)
        h.close_connection = True


@route("POST", "/api/admin/logout", "admin")
def api_admin_logout(h):
    h.app.db.delete_session(h._session()["token"])
    h.send_json({"ok": True}, headers=h.set_cookie_header("", 0, admin=True))


@route("POST", "/api/admin/shutdown", "admin")
def api_admin_shutdown(h):
    h.send_json({"ok": True})
    if h.app.shutdown_cb:
        threading.Thread(target=h.app.shutdown_cb, daemon=True).start()


# ==========================================================================
# server with lazy TLS (handshake in the worker thread, HTTP->HTTPS redirect)
# ==========================================================================
class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, addr, app, ssl_ctx=None):
        self.app = app
        self.ssl_ctx = ssl_ctx
        super().__init__(addr, Handler)

    def finish_request(self, request, client_address):
        if self.ssl_ctx is None:
            return super().finish_request(request, client_address)
        request.settimeout(15)
        try:
            first = request.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        if not first:
            return
        if first != b"\x16":  # plain HTTP on the HTTPS port: redirect
            self._redirect_plain(request)
            return
        try:
            tls = self.ssl_ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        try:
            self.RequestHandlerClass(tls, client_address, self)
        finally:
            try:
                tls.close()
            except OSError:
                pass

    def _redirect_plain(self, request):
        try:
            data = request.recv(8192).decode("latin-1", errors="replace")
            m = re.search(r"^Host:\s*([^\r\n]+)", data, re.M | re.I)
            path = data.split(" ")[1] if data.count(" ") >= 2 else "/"
            host = m.group(1).strip() if m else "localhost:%s" % self.server_address[1]
            loc = "https://%s%s" % (host, path if path.startswith("/") else "/")
            body = ("<a href=\"%s\">Use HTTPS: %s</a>" % (loc, loc)).encode()
            request.sendall(("HTTP/1.1 301 Moved Permanently\r\nLocation: %s\r\nContent-Type: text/html\r\n"
                             "Content-Length: %d\r\nConnection: close\r\n\r\n" % (loc, len(body))).encode() + body)
        except OSError:
            pass

    def handle_error(self, request, client_address):
        pass
