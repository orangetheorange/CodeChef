#!/usr/bin/env python3
"""stdio <-> HTTP bridge for MCP clients that only launch local commands
(e.g. Claude Desktop). It forwards JSON-RPC messages to the ClassJudge MCP
endpoint, reading the port and token from ClassJudge's config.json.

Claude Desktop config (claude_desktop_config.json):
  {"mcpServers": {"classjudge": {"command": "/usr/bin/python3",
                                 "args": ["/path/to/classjudge/mcp_stdio.py"]}}}
Set CLASSJUDGE_DATA if you started ClassJudge with a custom --data folder.
"""
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP_SUPPORT = os.path.expanduser("~/Library/Application Support/ClassJudge")
DATA = os.environ.get("CLASSJUDGE_DATA") or (
    os.path.join(HERE, "data") if os.path.isdir(os.path.join(HERE, "data")) else APP_SUPPORT)


def load_config():
    with open(os.path.join(DATA, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def reply_error(mid, message):
    if mid is None:
        return
    out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": message}}
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid = msg.get("id") if isinstance(msg, dict) else None
        try:
            cfg = load_config()
        except OSError:
            reply_error(mid, "ClassJudge data not found at %s. Start ClassJudge first." % DATA)
            continue
        url = "http://127.0.0.1:%s/mcp" % cfg.get("mcp_port", 8765)
        req = urllib.request.Request(url, data=line.encode("utf-8"), method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer %s" % cfg.get("mcp_token", "")})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                body = r.read().decode("utf-8")
            if body.strip():
                sys.stdout.write(json.dumps(json.loads(body)) + "\n")
                sys.stdout.flush()
        except urllib.error.HTTPError as e:
            reply_error(mid, "ClassJudge MCP error %s: %s" % (e.code, e.read().decode("utf-8", "replace")))
        except (urllib.error.URLError, OSError):
            reply_error(mid, "ClassJudge MCP server is not reachable. Start ClassJudge and turn on "
                             "'AI tools (MCP)' in the teacher dashboard Settings.")


if __name__ == "__main__":
    main()
