"""Problem CRUD shared by the teacher dashboard API and the MCP server."""

import json
import re
import time

from .judge import CHECKERS

LANG_IDS = ["python3", "java_old", "java_new", "cpp17", "cpp_new"]
MAX_TEST_BYTES = 8 * 1024 * 1024


class ProblemError(ValueError):
    pass


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60] or "problem"


def _clean(data, existing=None):
    """Validate a (partial) problem dict and return normalized fields."""
    base = existing or {}
    out = {}

    def pick(key, default):
        return data[key] if key in data and data[key] is not None else base.get(key, default)

    out["title"] = str(pick("title", "")).strip()
    if not out["title"]:
        raise ProblemError("title is required")
    out["statement"] = str(pick("statement", ""))
    out["difficulty"] = str(pick("difficulty", "")).strip()[:30]
    tags = pick("tags", [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    out["tags"] = [str(t)[:40] for t in tags][:20]
    try:
        out["time_limit_ms"] = int(pick("time_limit_ms", 2000))
        out["memory_limit_mb"] = int(pick("memory_limit_mb", 256))
    except (TypeError, ValueError):
        raise ProblemError("time_limit_ms and memory_limit_mb must be integers")
    if not 100 <= out["time_limit_ms"] <= 60000:
        raise ProblemError("time_limit_ms must be between 100 and 60000")
    if not 16 <= out["memory_limit_mb"] <= 4096:
        raise ProblemError("memory_limit_mb must be between 16 and 4096")
    langs = pick("languages", [])
    bad = [l for l in langs if l not in LANG_IDS]
    if bad:
        raise ProblemError("unknown languages %s; valid ids are %s" % (bad, LANG_IDS))
    out["languages"] = list(langs)
    starter = pick("starter_code", {}) or {}
    if not isinstance(starter, dict) or any(k not in LANG_IDS for k in starter):
        raise ProblemError("starter_code must map language ids %s to code" % LANG_IDS)
    out["starter_code"] = {k: str(v) for k, v in starter.items() if v}
    checker = str(pick("checker", "tokens"))
    if checker not in CHECKERS and not re.match(r"^float:\d+(\.\d+)?(e-?\d+)?$", checker):
        raise ProblemError("checker must be one of %s (or float:<tolerance>)" % CHECKERS)
    out["checker"] = checker
    out["published"] = 1 if pick("published", False) else 0
    out["sort_order"] = int(pick("sort_order", 0) or 0)
    return out


def _clean_tests(tests):
    if not isinstance(tests, list):
        raise ProblemError("tests must be a list")
    clean, size = [], 0
    for i, t in enumerate(tests):
        if not isinstance(t, dict):
            raise ProblemError("test %d must be an object" % (i + 1))
        inp = str(t.get("input", "") or "")
        outp = t.get("output")
        outp = "" if outp is None else str(outp)
        size += len(inp) + len(outp)
        try:
            pts = int(t.get("points", 1))
        except (TypeError, ValueError):
            raise ProblemError("test %d: points must be an integer" % (i + 1))
        clean.append({"input": inp, "output": outp, "is_sample": 1 if t.get("is_sample") else 0,
                      "points": max(0, pts), "explanation": str(t.get("explanation", "") or "")})
    if size > MAX_TEST_BYTES:
        raise ProblemError("tests are too large (max 8 MB total)")
    return clean


class ProblemStore:
    def __init__(self, db, judge):
        self.db = db
        self.judge = judge

    # ---- reading ----
    def list(self, published_only=False):
        sql = ("SELECT p.*, (SELECT COUNT(*) FROM tests t WHERE t.problem_id=p.id) AS test_count "
               "FROM problems p")
        if published_only:
            sql += " WHERE p.published=1"
        return self.db.query(sql + " ORDER BY p.sort_order, p.created_at")

    def get(self, pid, include_tests=True, samples_only=False):
        p = self.db.one("SELECT * FROM problems WHERE id=?", (pid,))
        if p is None:
            return None
        if include_tests:
            sql = "SELECT input, output, is_sample, points, explanation FROM tests WHERE problem_id=?"
            if samples_only:
                sql += " AND is_sample=1"
            p["tests"] = self.db.query(sql + " ORDER BY idx", (pid,))
            for t in p["tests"]:
                t["is_sample"] = bool(t["is_sample"])
        p["published"] = bool(p["published"])
        return p

    def tests(self, pid):
        return self.db.query("SELECT * FROM tests WHERE problem_id=? ORDER BY idx", (pid,))

    # ---- writing ----
    def _unique_id(self, wanted):
        base = slugify(wanted)
        pid, n = base, 2
        while self.db.one("SELECT 1 FROM problems WHERE id=?", (pid,)):
            pid = "%s-%d" % (base, n)
            n += 1
        return pid

    def _fill_outputs(self, fields, tests, reference):
        """Compute missing expected outputs with a reference solution."""
        if not reference:
            missing = [i + 1 for i, t in enumerate(tests) if t["output"] == "" and t["input"] != ""]
            if missing and len(missing) == len(tests):
                raise ProblemError("tests have no expected output; give outputs or a reference_solution")
            return []
        lang, code = reference.get("language"), reference.get("code")
        if not lang or not code:
            raise ProblemError("reference_solution needs language and code")
        todo = [i for i, t in enumerate(tests) if reference.get("overwrite") or t["output"] == ""]
        outs = self.judge.generate_outputs(fields, [tests[i]["input"] for i in todo], lang, code)
        for i, o in zip(todo, outs):
            tests[i]["output"] = o
        return todo

    def create(self, data):
        fields = _clean(data)
        tests = _clean_tests(data.get("tests", []))
        filled = self._fill_outputs(fields, tests, data.get("reference_solution"))
        now = time.time()
        with self.db.transaction() as c:
            pid = self._unique_id(data.get("id") or fields["title"])
            if not fields["sort_order"]:
                row = c.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM problems").fetchone()
                fields["sort_order"] = row[0]
            c.execute("INSERT INTO problems(id,title,statement,difficulty,tags,time_limit_ms,memory_limit_mb,"
                      "languages,starter_code,checker,published,sort_order,created_at,updated_at) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (pid, fields["title"], fields["statement"], fields["difficulty"], json.dumps(fields["tags"]),
                       fields["time_limit_ms"], fields["memory_limit_mb"], json.dumps(fields["languages"]),
                       json.dumps(fields["starter_code"]), fields["checker"], fields["published"],
                       fields["sort_order"], now, now))
            self._write_tests(c, pid, tests)
        p = self.get(pid)
        p["outputs_generated_for"] = [i + 1 for i in filled]
        return p

    def update(self, pid, data):
        existing = self.get(pid, include_tests=False)
        if existing is None:
            raise ProblemError("no problem with id %r" % pid)
        fields = _clean(data, existing)
        tests = None
        filled = []
        if "tests" in data and data["tests"] is not None:
            tests = _clean_tests(data["tests"])
            filled = self._fill_outputs(fields, tests, data.get("reference_solution"))
        elif data.get("reference_solution"):
            tests = _clean_tests(self.get(pid)["tests"])
            filled = self._fill_outputs(fields, tests, data["reference_solution"])
        with self.db.transaction() as c:
            c.execute("UPDATE problems SET title=?,statement=?,difficulty=?,tags=?,time_limit_ms=?,memory_limit_mb=?,"
                      "languages=?,starter_code=?,checker=?,published=?,sort_order=?,updated_at=? WHERE id=?",
                      (fields["title"], fields["statement"], fields["difficulty"], json.dumps(fields["tags"]),
                       fields["time_limit_ms"], fields["memory_limit_mb"], json.dumps(fields["languages"]),
                       json.dumps(fields["starter_code"]), fields["checker"], fields["published"],
                       fields["sort_order"], time.time(), pid))
            if tests is not None:
                c.execute("DELETE FROM tests WHERE problem_id=?", (pid,))
                self._write_tests(c, pid, tests)
        p = self.get(pid)
        p["outputs_generated_for"] = [i + 1 for i in filled]
        return p

    def add_tests(self, pid, new_tests, reference=None):
        p = self.get(pid)
        if p is None:
            raise ProblemError("no problem with id %r" % pid)
        tests = _clean_tests(p["tests"]) + _clean_tests(new_tests)
        if reference:
            reference = dict(reference, overwrite=False)
        return self.update(pid, {"tests": tests, "reference_solution": reference})

    @staticmethod
    def _write_tests(c, pid, tests):
        for i, t in enumerate(tests):
            c.execute("INSERT INTO tests(problem_id,idx,input,output,is_sample,points,explanation) "
                      "VALUES (?,?,?,?,?,?,?)",
                      (pid, i, t["input"], t["output"], t["is_sample"], t["points"], t["explanation"]))

    def delete(self, pid):
        if not self.db.one("SELECT 1 FROM problems WHERE id=?", (pid,)):
            raise ProblemError("no problem with id %r" % pid)
        with self.db.transaction() as c:
            c.execute("DELETE FROM tests WHERE problem_id=?", (pid,))
            c.execute("DELETE FROM problems WHERE id=?", (pid,))
            c.execute("DELETE FROM submissions WHERE problem_id=?", (pid,))

    def export(self, pid=None):
        ids = [pid] if pid else [p["id"] for p in self.list()]
        out = []
        for i in ids:
            p = self.get(i)
            if p:
                for k in ("created_at", "updated_at"):
                    p.pop(k, None)
                out.append(p)
        return out

    def validate_solution(self, pid, lang, code):
        p = self.get(pid, include_tests=False)
        if p is None:
            raise ProblemError("no problem with id %r" % pid)
        return self.judge.evaluate(p, self.tests(pid), lang, code)


def problem_schema_doc():
    return {
        "id": "optional url-friendly id (derived from title if omitted)",
        "title": "string, required",
        "statement": "Markdown. Use $...$ / $$...$$ for math. Describe input & output format, constraints.",
        "difficulty": "e.g. Easy / Medium / Hard",
        "tags": ["strings", "loops"],
        "time_limit_ms": 2000,
        "memory_limit_mb": 256,
        "languages": "list of allowed language ids, empty = all of %s" % LANG_IDS,
        "starter_code": {"python3": "# optional template", "cpp17": "..."},
        "checker": "how output is compared: %s" % CHECKERS,
        "published": "bool; students only see published problems",
        "tests": [{"input": "1 2\n", "output": "3\n", "is_sample": True, "points": 1,
                   "explanation": "optional, shown to students for samples"}],
        "reference_solution": {"language": "python3", "code": "...",
                               "overwrite": "bool; regenerate outputs that are already filled"},
    }
