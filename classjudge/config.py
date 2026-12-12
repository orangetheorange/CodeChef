"""Persistent settings stored as JSON in the data directory."""

import copy
import hashlib
import hmac
import json
import os
import secrets
import threading

DEFAULTS = {
    "host": "0.0.0.0",
    "port": 8443,
    "https": True,
    "class_code": "",            # empty = anyone may join
    "allow_join": True,          # students may create new names
    "mcp_enabled": False,
    "mcp_port": 8765,
    "mcp_token": "",
    "workers": 0,                # 0 = auto (half the CPU cores)
    "admin_password_hash": "",
    "admin_password_salt": "",
    "show_hidden_verdicts": True,  # students see per-test verdicts (never data) of hidden tests
    "max_code_kb": 128,
    "max_output_kb": 8192,
    "time_multiplier": {"python3": 2.0, "java_old": 1.5, "java_new": 1.5, "cpp17": 1.0, "cpp_new": 1.0},
    "languages": {},             # per-language overrides, see judge.py
}


class Config:
    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "config.json")
        self._lock = threading.Lock()
        self._data = copy.deepcopy(DEFAULTS)
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                stored = json.load(f)
            for k, v in stored.items():
                self._data[k] = v
        if not self._data.get("mcp_token"):
            self._data["mcp_token"] = secrets.token_urlsafe(24)
        self.save()

    def get(self, key, default=None):
        with self._lock:
            return copy.deepcopy(self._data.get(key, default))

    def update(self, **kwargs):
        with self._lock:
            self._data.update(kwargs)
        self.save()

    def save(self):
        with self._lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2)
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)

    # ---- admin password -------------------------------------------------
    @staticmethod
    def _hash(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()

    def has_password(self):
        return bool(self.get("admin_password_hash"))

    def set_password(self, password):
        salt = secrets.token_hex(16)
        self.update(admin_password_salt=salt, admin_password_hash=self._hash(password, salt))

    def check_password(self, password):
        h, salt = self.get("admin_password_hash"), self.get("admin_password_salt")
        if not h or not salt:
            return False
        return hmac.compare_digest(h, self._hash(password, salt))
