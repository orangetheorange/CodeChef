"""Compiling, running and grading submissions.

Every compile and run happens in a fresh temporary directory under macOS
``sandbox-exec`` with a profile that denies network access, denies writes
outside the work directory and denies reads of the user's home folder (where
the ClassJudge data with hidden tests lives). CPU time and output size are
capped with ``ulimit``; wall time and resident memory are watched by the judge.
"""

import ctypes
import glob
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INCLUDE_DIR = os.path.join(APP_DIR, "include")

VERDICT_NAMES = {
    "AC": "Accepted",
    "WA": "Wrong Answer",
    "TLE": "Time Limit Exceeded",
    "MLE": "Memory Limit Exceeded",
    "RE": "Runtime Error",
    "CE": "Compilation Error",
    "OLE": "Output Limit Exceeded",
    "SE": "System Error",
    "OK": "Ran successfully",
}

COMPILE_TIMEOUT_S = 30
KEEP_OUTPUT = 4096  # bytes of output stored per test case


# --------------------------------------------------------------------------
# memory probing via libproc (no subprocess spawn per probe)
# --------------------------------------------------------------------------
class _TaskInfo(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in (
        "virtual_size", "resident_size", "total_user", "total_system",
        "threads_user", "threads_system")] + [(n, ctypes.c_int32) for n in (
            "policy", "faults", "pageins", "cow_faults", "messages_sent",
            "messages_received", "syscalls_mach", "syscalls_unix", "csw",
            "threadnum", "numrunning", "priority")]


try:
    _libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
except OSError:  # pragma: no cover - not macOS
    _libproc = None


def resident_kb(pid):
    if _libproc is None:
        return 0
    info = _TaskInfo()
    n = _libproc.proc_pidinfo(pid, 4, ctypes.c_uint64(0), ctypes.byref(info), ctypes.sizeof(info))
    if n != ctypes.sizeof(info):
        return 0
    return info.resident_size // 1024


# --------------------------------------------------------------------------
# toolchain detection
# --------------------------------------------------------------------------
def _run_quiet(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return -1, str(e)


def _java_major(version):
    parts = re.split(r"[._+-]", version)
    if parts and parts[0] == "1" and len(parts) > 1:
        return int(parts[1])
    try:
        return int(parts[0])
    except ValueError:
        return 0


def find_jdks():
    """Return {major: java_home} for all JDKs found on this Mac."""
    homes = set()
    if os.path.exists("/usr/libexec/java_home"):
        _, out = _run_quiet(["/usr/libexec/java_home", "-V"])
        for line in out.splitlines():
            m = re.search(r"\s(/\S.*/Contents/Home)\s*$", line)
            if m:
                homes.add(m.group(1))
    for pattern in ("/Library/Java/JavaVirtualMachines/*/Contents/Home",
                    os.path.expanduser("~/Library/Java/JavaVirtualMachines/*/Contents/Home"),
                    "/opt/homebrew/opt/openjdk*/libexec/openjdk.jdk/Contents/Home",
                    "/usr/local/opt/openjdk*/libexec/openjdk.jdk/Contents/Home"):
        homes.update(glob.glob(pattern))
    if os.environ.get("JAVA_HOME"):
        homes.add(os.environ["JAVA_HOME"])
    jdks = {}
    for home in sorted(homes):
        javac = os.path.join(home, "bin", "javac")
        if not os.path.exists(javac):
            continue
        version = ""
        release = os.path.join(home, "release")
        if os.path.exists(release):
            with open(release, encoding="utf-8", errors="replace") as f:
                m = re.search(r'JAVA_VERSION="([^"]+)"', f.read())
                if m:
                    version = m.group(1)
        if not version:
            _, out = _run_quiet([javac, "-version"])
            m = re.search(r"javac ([\d._]+)", out)
            version = m.group(1) if m else ""
        major = _java_major(version)
        if major and major not in jdks:
            jdks[major] = os.path.realpath(home)
    return jdks


def find_pythons():
    """Return a list of (version_tuple, path) for Python 3 interpreters, newest first."""
    cands = set()
    for pattern in ("/opt/homebrew/bin/python3*", "/usr/local/bin/python3*",
                    "/Library/Frameworks/Python.framework/Versions/3*/bin/python3",
                    "/usr/bin/python3"):
        cands.update(glob.glob(pattern))
    found = {}
    for c in cands:
        if not re.search(r"python3(\.\d+)?$", c):
            continue
        rc, out = _run_quiet([c, "-c", "import sys;print(sys.version_info[0],sys.version_info[1],sys.executable)"])
        if rc != 0:
            continue
        parts = out.split()
        if len(parts) < 3:
            continue
        ver = (int(parts[0]), int(parts[1]))
        exe = os.path.realpath(" ".join(parts[2:]))
        found.setdefault(exe, ver)
    return sorted(((v, p) for p, v in found.items()), reverse=True)


def _cxx_supports(compiler, std):
    src = "int main(){return 0;}\n"
    try:
        p = subprocess.run([compiler, "-std=" + std, "-x", "c++", "-fsyntax-only", "-"],
                           input=src, capture_output=True, text=True, timeout=30)
        return p.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class Language:
    def __init__(self, lid, name, monaco, available=True, note="", version=""):
        self.id = lid
        self.name = name
        self.monaco = monaco
        self.available = available
        self.note = note
        self.version = version
        self.toolchain_dirs = []

    def to_json(self):
        return {"id": self.id, "name": self.name, "monaco": self.monaco,
                "available": self.available, "note": self.note, "version": self.version}

    # subclasses implement source_name / compile_cmd / run_cmd
    def prepare(self, code):
        """Return (filename, extra) for the code."""
        raise NotImplementedError

    def compile_cmd(self, src, extra):
        return None

    def run_cmd(self, src, extra, mem_mb):
        raise NotImplementedError

    def rss_limit_kb(self, mem_mb):
        return mem_mb * 1024


class Python(Language):
    def __init__(self, exe, version):
        super().__init__("python3", "Python %d.%d" % version, "python", version="%d.%d" % version)
        self.exe = exe
        self.toolchain_dirs = [os.path.dirname(os.path.dirname(exe))]

    def prepare(self, code):
        return "main.py", None

    def compile_cmd(self, src, extra):
        # syntax check so errors are reported as compilation errors
        return [self.exe, "-B", "-c", "import sys,ast;ast.parse(open(sys.argv[1],encoding='utf-8').read(),sys.argv[1])", src]

    def run_cmd(self, src, extra, mem_mb):
        return [self.exe, "-B", src]


class Java(Language):
    CLASS_RE = re.compile(r"public\s+(?:(?:final|abstract|strictfp)\s+)*class\s+([A-Za-z_$][\w$]*)")

    def __init__(self, lid, name, home, release=None, version=""):
        super().__init__(lid, name, "java", version=version)
        self.home = home
        self.release = release
        self.toolchain_dirs = [home]

    def prepare(self, code):
        m = self.CLASS_RE.search(code)
        cls = m.group(1) if m else "Main"
        return cls + ".java", cls

    def compile_cmd(self, src, cls):
        cmd = [os.path.join(self.home, "bin", "javac"), "-encoding", "UTF-8", "-J-Xshare:auto", "-nowarn"]
        if self.release:
            cmd += ["--release", str(self.release), "-Xlint:-options"]
        return cmd + [src]

    def run_cmd(self, src, cls, mem_mb):
        return [os.path.join(self.home, "bin", "java"), "-Xmx%dm" % mem_mb, "-Xss64m",
                "-XX:+UseSerialGC", "-Dfile.encoding=UTF-8", "-cp", ".", cls]

    def rss_limit_kb(self, mem_mb):
        # the JVM itself needs room; the heap is capped with -Xmx
        return (mem_mb * 2 + 512) * 1024


class Cpp(Language):
    def __init__(self, lid, name, compiler, std, version=""):
        super().__init__(lid, name, "cpp", version=version)
        self.compiler = compiler
        self.std = std

    def prepare(self, code):
        return "main.cpp", None

    def compile_cmd(self, src, extra):
        return [self.compiler, "-std=" + self.std, "-O2", "-pipe", "-I", INCLUDE_DIR,
                "-DONLINE_JUDGE", src, "-o", "main"]

    def run_cmd(self, src, extra, mem_mb):
        return ["./main"]


def detect_languages(config):
    over = config.get("languages") or {}
    langs = {}

    # ---- Python ----
    py = over.get("python3", {})
    if py.get("path"):
        rc, out = _run_quiet([py["path"], "-c", "import sys;print(sys.version_info[0],sys.version_info[1],sys.executable)"])
        parts = out.split()
        if rc == 0 and len(parts) >= 3:
            langs["python3"] = Python(os.path.realpath(" ".join(parts[2:])), (int(parts[0]), int(parts[1])))
    if "python3" not in langs:
        pys = find_pythons()
        if pys:
            ver, exe = pys[0]
            langs["python3"] = Python(exe, ver)
        else:
            langs["python3"] = Language("python3", "Python 3", "python", False, "No python3 found")

    # ---- Java ----
    jdks = find_jdks()
    jn = over.get("java_new", {})
    jo = over.get("java_old", {})
    if jn.get("jdk_home"):
        home = jn["jdk_home"]
        new_major = max([m for m, h in jdks.items() if h == os.path.realpath(home)] or [0])
    else:
        new_major = max(jdks) if jdks else 0
        home = jdks.get(new_major)
    if home:
        langs["java_new"] = Java("java_new", "Java %d" % new_major, home, version=str(new_major))
    else:
        langs["java_new"] = Language("java_new", "Java 25", "java", False,
                                     "No JDK found. Install one, e.g. Temurin 25 from adoptium.net")
    old_release = int(jo.get("release", 17))
    if jo.get("jdk_home"):
        langs["java_old"] = Java("java_old", "Java %d" % old_release, jo["jdk_home"], version=str(old_release))
    elif old_release in jdks and old_release != new_major:
        langs["java_old"] = Java("java_old", "Java %d" % old_release, jdks[old_release], version=str(old_release))
    elif home and new_major > old_release:
        j = Java("java_old", "Java %d" % old_release, home, release=old_release, version=str(old_release))
        j.note = "Compiled with JDK %d using --release %d" % (new_major, old_release)
        langs["java_old"] = j
    else:
        langs["java_old"] = Language("java_old", "Java %d" % old_release, "java", False,
                                     "No suitable JDK found")

    # ---- C++ ----
    for lid, default_std, label in (("cpp17", "c++17", "C++17"), ("cpp_new", None, None)):
        o = over.get(lid, {})
        compiler = o.get("compiler") or shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            langs[lid] = Language(lid, label or "C++ (latest)", "cpp", False,
                                  "No C++ compiler. Run: xcode-select --install")
            continue
        std = o.get("std") or default_std
        if not std:
            for cand in ("c++26", "c++2c", "c++23", "c++2b", "c++20"):
                if _cxx_supports(compiler, cand):
                    std = cand
                    break
            std = std or "c++17"
        nice = {"c++2c": "C++26", "c++2b": "C++23", "c++2a": "C++20"}.get(std, std.upper())
        rc, out = _run_quiet([compiler, "--version"])
        ver = out.splitlines()[0] if out else ""
        lang = Cpp(lid, nice if lid == "cpp_new" else label, compiler, std, version=ver)
        langs[lid] = lang
    return langs


# --------------------------------------------------------------------------
# sandboxed execution
# --------------------------------------------------------------------------
def _sb_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_profile(box, deny_read, allow_read, allow_fork):
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        "(deny file-write*)",
        "(allow file-write* (subpath %s) (subpath \"/private/var/folders\")"
        " (literal \"/dev/null\") (literal \"/dev/zero\") (literal \"/dev/tty\")"
        " (literal \"/dev/dtracehelper\") (regex #\"^/dev/fd/\"))" % _sb_str(box),
    ]
    for d in deny_read:
        lines.append("(deny file-read* (subpath %s))" % _sb_str(d))
    for d in allow_read:
        lines.append("(allow file-read* (subpath %s))" % _sb_str(d))
    lines.append("(allow file-read* (subpath %s))" % _sb_str(box))
    if not allow_fork:
        lines.append("(deny process-fork)")
    return "\n".join(lines) + "\n"


class RunResult(dict):
    pass


def run_sandboxed(cmd, box, stdin_data, time_limit_s, rss_limit_kb, output_limit,
                  deny_read, allow_read, allow_fork=False, env_extra=None):
    """Run cmd inside box. Returns a RunResult with status in
    OK / TLE / MLE / RE / OLE plus timings, outputs and exit information."""
    profile = os.path.join(box, ".sandbox.sb")
    with open(profile, "w") as f:
        f.write(build_profile(box, deny_read, allow_read, allow_fork))
    in_path = os.path.join(box, ".stdin")
    out_path = os.path.join(box, ".stdout")
    err_path = os.path.join(box, ".stderr")
    with open(in_path, "wb") as f:
        f.write(stdin_data if isinstance(stdin_data, bytes) else stdin_data.encode("utf-8"))

    cpu_limit = int(time_limit_s) + 2
    fsize_blocks = output_limit // 512 + 8
    shell = 'ulimit -c 0; ulimit -t %d; ulimit -f %d; exec "$@"' % (cpu_limit, fsize_blocks)
    full = ["/bin/sh", "-c", shell, "sh", "/usr/bin/sandbox-exec", "-f", profile] + cmd

    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": box, "TMPDIR": box + "/",
           "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "PYTHONIOENCODING": "utf-8",
           "PYTHONDONTWRITEBYTECODE": "1"}
    if env_extra:
        env.update(env_extra)

    res = RunResult(status="OK", exit_code=0, signal=0, time_ms=0, memory_kb=0, stdout="", stderr="")
    with open(in_path, "rb") as fin, open(out_path, "wb") as fout, open(err_path, "wb") as ferr:
        start = time.monotonic()
        try:
            p = subprocess.Popen(full, cwd=box, stdin=fin, stdout=fout, stderr=ferr,
                                 env=env, start_new_session=True, close_fds=True)
        except OSError as e:
            res.update(status="SE", stderr=str(e))
            return res
        waited = {}
        done = threading.Event()

        def waiter():
            try:
                _, status, ru = os.wait4(p.pid, 0)
                waited.update(status=status, ru=ru, end=time.monotonic())
            finally:
                done.set()

        threading.Thread(target=waiter, daemon=True).start()
        hard_wall = time_limit_s * 1.0 + 0.5
        killed_for = None
        peak = 0
        while not done.wait(0.03):
            elapsed = time.monotonic() - start
            rss = resident_kb(p.pid)
            peak = max(peak, rss)
            if elapsed > hard_wall:
                killed_for = "TLE"
            elif rss_limit_kb and rss > rss_limit_kb:
                killed_for = "MLE"
            if killed_for:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
                done.wait(5)
                break
        p.returncode = 0  # reaped by our waiter; keep Popen from waiting again
        end = waited.get("end", time.monotonic())
        status = waited.get("status", 0)
        ru = waited.get("ru")
        try:  # clean up anything the program left running in its process group
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass

    wall_ms = int((end - start) * 1000)
    maxrss_kb = (ru.ru_maxrss // 1024) if ru else peak  # macOS reports bytes
    res["time_ms"] = wall_ms
    res["memory_kb"] = max(maxrss_kb, peak)
    if os.WIFSIGNALED(status):
        res["signal"] = os.WTERMSIG(status)
        res["exit_code"] = -res["signal"]
    else:
        res["exit_code"] = os.WEXITSTATUS(status)

    with open(out_path, "rb") as f:
        out = f.read(output_limit + 1)
    with open(err_path, "rb") as f:
        err = f.read(65536)
    res["stdout"] = out[:output_limit].decode("utf-8", errors="replace")
    res["stderr"] = err.decode("utf-8", errors="replace")

    sig = res["signal"]
    if killed_for == "TLE" or wall_ms > time_limit_s * 1000 or sig == signal.SIGXCPU:
        res["status"] = "TLE"
    elif killed_for == "MLE" or (rss_limit_kb and res["memory_kb"] > rss_limit_kb) \
            or "java.lang.OutOfMemoryError" in res["stderr"] or "MemoryError" in res["stderr"][-400:]:
        res["status"] = "MLE"
    elif sig == signal.SIGXFSZ or len(out) > output_limit:
        res["status"] = "OLE"
    elif res["exit_code"] != 0:
        res["status"] = "RE"
        if sig:
            name = signal.Signals(sig).name if sig in signal.Signals._value2member_map_ else str(sig)
            res["stderr"] = (res["stderr"] + "\n[terminated by signal %s]" % name).strip()
        else:
            res["stderr"] = (res["stderr"] + "\n[exit code %d]" % res["exit_code"]).strip()
    return res


# --------------------------------------------------------------------------
# output checking
# --------------------------------------------------------------------------
def _norm(s):
    return s.replace("\r\n", "\n").replace("\r", "\n")


def check_output(expected, actual, mode="tokens"):
    expected, actual = _norm(expected), _norm(actual)
    mode = (mode or "tokens").strip()
    if mode == "exact":
        return expected == actual
    if mode == "lines":
        def lines(s):
            ls = [l.rstrip() for l in s.split("\n")]
            while ls and not ls[-1]:
                ls.pop()
            return ls
        return lines(expected) == lines(actual)
    if mode == "tokens_ci":
        return expected.lower().split() == actual.lower().split()
    if mode.startswith("float"):
        tol = 1e-6
        if ":" in mode:
            try:
                tol = float(mode.split(":", 1)[1])
            except ValueError:
                pass
        a, b = expected.split(), actual.split()
        if len(a) != len(b):
            return False
        for x, y in zip(a, b):
            if x == y:
                continue
            try:
                fx, fy = float(x), float(y)
            except ValueError:
                return False
            if abs(fx - fy) > tol and abs(fx - fy) > tol * abs(fx):
                return False
        return True
    return expected.split() == actual.split()


CHECKERS = ["tokens", "lines", "exact", "tokens_ci", "float:1e-6", "float:1e-4", "float:1e-9"]


# --------------------------------------------------------------------------
# the judge
# --------------------------------------------------------------------------
class Judge:
    def __init__(self, db, config, data_dir, events):
        self.db = db
        self.config = config
        self.data_dir = os.path.realpath(data_dir)
        self.events = events
        self.languages = detect_languages(config)
        self.box_root = os.path.realpath(tempfile.mkdtemp(prefix="classjudge-"))
        n = int(config.get("workers") or 0) or max(1, (os.cpu_count() or 2) // 2)
        self.workers = n
        self.queue = queue.Queue()
        self.run_slots = threading.BoundedSemaphore(max(2, n))
        for i in range(n):
            threading.Thread(target=self._worker, name="judge-%d" % i, daemon=True).start()
        for row in db.query("SELECT id FROM submissions WHERE status='queued' ORDER BY id"):
            self.queue.put(row["id"])

    # ---- language helpers ----
    def language_list(self):
        order = ["python3", "java_old", "java_new", "cpp17", "cpp_new"]
        return [self.languages[k].to_json() for k in order if k in self.languages]

    def lang(self, lid):
        lang = self.languages.get(lid)
        if lang is None or not lang.available:
            raise ValueError("Language not available: %s" % lid)
        return lang

    def _sandbox_paths(self, lang):
        home = os.path.realpath(os.path.expanduser("~"))
        deny = [home, self.data_dir]
        allow = [d for d in lang.toolchain_dirs if d.startswith(home + os.sep)]
        return deny, allow

    def _time_limit_s(self, lang, time_limit_ms):
        mult = (self.config.get("time_multiplier") or {}).get(lang.id, 1.0)
        return max(0.1, time_limit_ms / 1000.0 * float(mult))

    # ---- compile ----
    def _compile(self, lang, code):
        box = tempfile.mkdtemp(prefix="box-", dir=self.box_root)
        src, extra = lang.prepare(code)
        with open(os.path.join(box, src), "w", encoding="utf-8") as f:
            f.write(code)
        cmd = lang.compile_cmd(src, extra)
        if cmd:
            deny, allow = self._sandbox_paths(lang)
            r = run_sandboxed(cmd, box, b"", COMPILE_TIMEOUT_S, 0, 1 << 20, deny, allow + [INCLUDE_DIR],
                              allow_fork=True)
            if r["status"] != "OK":
                msg = (r["stderr"] + "\n" + r["stdout"]).strip()
                if r["status"] == "TLE":
                    msg = "Compilation timed out.\n" + msg
                msg = msg.replace(box + "/", "")
                return box, src, extra, msg[:20000] or "Compilation failed"
        return box, src, extra, None

    def _run(self, lang, box, src, extra, stdin, time_limit_ms, mem_mb):
        deny, allow = self._sandbox_paths(lang)
        out_limit = int(self.config.get("max_output_kb") or 8192) * 1024
        r = run_sandboxed(lang.run_cmd(src, extra, mem_mb), box, stdin,
                          self._time_limit_s(lang, time_limit_ms), lang.rss_limit_kb(mem_mb),
                          out_limit, deny, allow, allow_fork=False)
        r["stderr"] = r["stderr"].replace(box + "/", "").replace(box.replace("/private/var/", "/var/", 1) + "/", "")
        return r

    # ---- custom run (the "Run" button) ----
    def run_custom(self, lid, code, stdin, time_limit_ms=5000, mem_mb=256):
        lang = self.lang(lid)
        with self.run_slots:
            box, src, extra, err = self._compile(lang, code)
            try:
                if err is not None:
                    return {"verdict": "CE", "compile_output": err, "stdout": "", "stderr": "",
                            "time_ms": 0, "memory_kb": 0}
                r = self._run(lang, box, src, extra, stdin, time_limit_ms, mem_mb)
                return {"verdict": r["status"], "compile_output": "", "stdout": r["stdout"][:65536],
                        "stderr": r["stderr"][:16384], "time_ms": r["time_ms"], "memory_kb": r["memory_kb"]}
            finally:
                shutil.rmtree(box, ignore_errors=True)

    # ---- full evaluation against tests ----
    def evaluate(self, problem, tests, lid, code, keep_outputs=True):
        lang = self.lang(lid)
        max_score = sum(int(t.get("points", 1)) for t in tests)
        result = {"verdict": "AC", "score": 0, "max_score": max_score, "passed": 0, "total": len(tests),
                  "time_ms": 0, "memory_kb": 0, "compile_output": "", "results": []}
        box, src, extra, err = self._compile(lang, code)
        try:
            if err is not None:
                result.update(verdict="CE", compile_output=err)
                return result
            for i, t in enumerate(tests):
                r = self._run(lang, box, src, extra, t.get("input", ""),
                              problem["time_limit_ms"], problem["memory_limit_mb"])
                v = r["status"]
                if v == "OK":
                    v = "AC" if check_output(t.get("output", ""), r["stdout"], problem.get("checker")) else "WA"
                entry = {"idx": i, "verdict": v, "time_ms": r["time_ms"], "memory_kb": r["memory_kb"],
                         "points": int(t.get("points", 1)), "is_sample": bool(t.get("is_sample"))}
                if keep_outputs:
                    entry["stdout"] = r["stdout"][:KEEP_OUTPUT]
                    entry["stderr"] = r["stderr"][:KEEP_OUTPUT]
                result["results"].append(entry)
                result["time_ms"] = max(result["time_ms"], r["time_ms"])
                result["memory_kb"] = max(result["memory_kb"], r["memory_kb"])
                if v == "AC":
                    result["passed"] += 1
                    result["score"] += entry["points"]
                elif result["verdict"] == "AC":
                    result["verdict"] = v
            if not tests:
                result["verdict"] = "AC"
            return result
        finally:
            shutil.rmtree(box, ignore_errors=True)

    def generate_outputs(self, problem, inputs, lid, code):
        """Run a reference solution over inputs; returns list of outputs or raises ValueError."""
        lang = self.lang(lid)
        with self.run_slots:
            box, src, extra, err = self._compile(lang, code)
            try:
                if err is not None:
                    raise ValueError("Reference solution failed to compile:\n" + err)
                outs = []
                for i, inp in enumerate(inputs):
                    r = self._run(lang, box, src, extra, inp, problem["time_limit_ms"], problem["memory_limit_mb"])
                    if r["status"] != "OK":
                        raise ValueError("Reference solution got %s on test %d:\n%s" % (
                            r["status"], i + 1, r["stderr"][:2000]))
                    outs.append(r["stdout"])
                return outs
            finally:
                shutil.rmtree(box, ignore_errors=True)

    # ---- submission queue ----
    def enqueue(self, sub_id):
        self.queue.put(sub_id)

    def _worker(self):
        while True:
            sid = self.queue.get()
            try:
                self.judge_submission(sid)
            except Exception as e:  # never let a worker die
                self.db.execute("UPDATE submissions SET status='done', verdict='SE', compile_output=?, judged_at=? "
                                "WHERE id=?", ("Internal error: %s" % e, time.time(), sid))
                self.events.publish("submission", {"id": sid})

    def judge_submission(self, sid):
        sub = self.db.one("SELECT * FROM submissions WHERE id=?", (sid,))
        if not sub:
            return
        problem = self.db.one("SELECT * FROM problems WHERE id=?", (sub["problem_id"],))
        if not problem:
            self.db.execute("UPDATE submissions SET status='done', verdict='SE', compile_output='Problem deleted', "
                            "judged_at=? WHERE id=?", (time.time(), sid))
            return
        tests = self.db.query("SELECT * FROM tests WHERE problem_id=? ORDER BY idx", (problem["id"],))
        self.db.execute("UPDATE submissions SET status='running' WHERE id=?", (sid,))
        self.events.publish("submission", {"id": sid, "status": "running"})
        try:
            r = self.evaluate(problem, tests, sub["language"], sub["code"])
        except ValueError as e:
            r = {"verdict": "SE", "score": 0, "max_score": 0, "passed": 0, "total": len(tests),
                 "time_ms": 0, "memory_kb": 0, "compile_output": str(e), "results": []}
        self.db.execute(
            "UPDATE submissions SET status='done', verdict=?, score=?, max_score=?, passed=?, total=?, "
            "time_ms=?, memory_kb=?, compile_output=?, results=?, judged_at=? WHERE id=?",
            (r["verdict"], r["score"], r["max_score"], r["passed"], r["total"], r["time_ms"],
             r["memory_kb"], r["compile_output"], json.dumps(r["results"]), time.time(), sid))
        self.events.publish("submission", {"id": sid, "status": "done", "verdict": r["verdict"]})

    def cleanup(self):
        shutil.rmtree(self.box_root, ignore_errors=True)
