"""SQLite storage (stdlib sqlite3). One shared connection guarded by a lock."""

import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS problems (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    statement TEXT NOT NULL DEFAULT '',
    difficulty TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    time_limit_ms INTEGER NOT NULL DEFAULT 2000,
    memory_limit_mb INTEGER NOT NULL DEFAULT 256,
    languages TEXT NOT NULL DEFAULT '[]',
    starter_code TEXT NOT NULL DEFAULT '{}',
    checker TEXT NOT NULL DEFAULT 'tokens',
    published INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id TEXT NOT NULL REFERENCES problems(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    input TEXT NOT NULL DEFAULT '',
    output TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    points INTEGER NOT NULL DEFAULT 1,
    explanation TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS tests_problem ON tests(problem_id, idx);
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pin_hash TEXT NOT NULL DEFAULT '',
    pin_salt TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    student_id INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id TEXT NOT NULL,
    student_id INTEGER NOT NULL,
    language TEXT NOT NULL,
    code TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    verdict TEXT NOT NULL DEFAULT '',
    score INTEGER NOT NULL DEFAULT 0,
    max_score INTEGER NOT NULL DEFAULT 0,
    passed INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    time_ms INTEGER NOT NULL DEFAULT 0,
    memory_kb INTEGER NOT NULL DEFAULT 0,
    compile_output TEXT NOT NULL DEFAULT '',
    results TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    judged_at REAL
);
CREATE INDEX IF NOT EXISTS subs_problem ON submissions(problem_id);
CREATE INDEX IF NOT EXISTS subs_student ON submissions(student_id);
"""

JSON_FIELDS = {"tags", "languages", "starter_code", "results"}


class DB:
    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "classjudge.db")
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript(SCHEMA)
            # submissions interrupted by a shutdown go back to the queue
            self.conn.execute("UPDATE submissions SET status='queued' WHERE status='running'")

    @staticmethod
    def _row(row):
        if row is None:
            return None
        d = dict(row)
        for k in JSON_FIELDS:
            if k in d and isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except ValueError:
                    pass
        return d

    def query(self, sql, args=()):
        with self.lock:
            return [self._row(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        with self.lock:
            return self._row(self.conn.execute(sql, args).fetchone())

    def execute(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid

    def transaction(self):
        return _Tx(self)

    # ---- sessions -------------------------------------------------------
    def create_session(self, token, role, student_id=None):
        self.execute("INSERT INTO sessions(token, role, student_id, created_at) VALUES (?,?,?,?)",
                     (token, role, student_id, time.time()))

    def get_session(self, token):
        return self.one("SELECT * FROM sessions WHERE token=?", (token,))

    def delete_session(self, token):
        self.execute("DELETE FROM sessions WHERE token=?", (token,))


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.lock.acquire()
        self.db.conn.execute("BEGIN")
        return self.db.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.db.lock.release()
        return False
