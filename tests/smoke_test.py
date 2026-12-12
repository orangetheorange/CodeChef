#!/usr/bin/env python3
"""End-to-end smoke test: starts a real ClassJudge server on a temporary data
directory and exercises the student API, the teacher API and the MCP server.

    /usr/bin/python3 tests/smoke_test.py
"""
import http.cookiejar
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX),
                                                  urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None, expect=200, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        h = {"Content-Type": "application/json"} if data is not None else {}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=120) as r:
                code, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, raw = e.code, e.read()
        assert code == expect, "%s %s -> %s (wanted %s): %s" % (method, path, code, expect, raw[:500])
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return raw


def wait_done(c, sid, admin=False):
    path = ("/api/admin/submissions/%d" if admin else "/api/submissions/%d") % sid
    for _ in range(300):
        s = c.call("GET", path)
        if s["status"] == "done":
            return s
        time.sleep(0.2)
    raise AssertionError("submission %d not judged" % sid)


SOLUTIONS = {
    "python3": "a,b=map(int,input().split())\nprint(a+b)\n",
    "java_old": "import java.util.*;\npublic class Main{public static void main(String[] x){Scanner s=new Scanner(System.in);System.out.println(s.nextLong()+s.nextLong());}}",
    "java_new": "void main(){var s=new java.util.Scanner(System.in);IO.println(s.nextLong()+s.nextLong());}",
    "cpp17": "#include <bits/stdc++.h>\nusing namespace std;int main(){long long a,b;cin>>a>>b;cout<<a+b<<endl;}",
    "cpp_new": "#include <bits/stdc++.h>\nint main(){long long a,b;std::cin>>a>>b;std::cout<<a+b<<'\\n';}",
}


def main():
    data = tempfile.mkdtemp(prefix="cj-test-")
    port, mcp_port = free_port(), free_port()
    proc = subprocess.Popen([sys.executable, "-m", "classjudge", "--data", data, "--port", str(port), "--no-browser"],
                            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = "https://127.0.0.1:%d" % port
    ok = False
    try:
        for _ in range(200):
            try:
                urllib.request.urlopen(base + "/api/info", context=CTX, timeout=2)
                break
            except Exception:
                if proc.poll() is not None:
                    raise AssertionError("server exited:\n" + proc.stdout.read())
                time.sleep(0.2)
        # plain http on the https port redirects
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=5)
        except urllib.error.HTTPError as e:
            assert e.code == 301
        except urllib.error.URLError:
            pass  # redirect target is https with self-signed cert
        print("server up")

        t = Client(base)
        t.call("GET", "/api/admin/problems", expect=401)
        t.call("POST", "/api/admin/setup", {"password": "secret123"})
        t.call("POST", "/api/admin/setup", {"password": "x"}, expect=400)
        probs = t.call("GET", "/api/admin/problems")
        assert {p["id"] for p in probs} >= {"a-plus-b", "reverse-words", "count-primes"}, probs
        assert not any(p["published"] for p in probs)
        t.call("PUT", "/api/admin/problems/a-plus-b", {"published": True})
        print("teacher setup ok, example problems:", [p["id"] for p in probs])
        langs = {l["id"]: l for l in t.call("GET", "/api/admin/system")["languages"]}

        s = Client(base)
        s.call("GET", "/api/problems", expect=401)
        s.call("POST", "/api/join", {"name": "Ada", "pin": "1234"})
        s.call("POST", "/api/join", {"name": "ada", "pin": "9999"}, expect=403)
        assert any(p["id"] == "a-plus-b" for p in s.call("GET", "/api/problems"))
        p = s.call("GET", "/api/problems/a-plus-b")
        assert len(p["samples"]) == 2 and "tests" not in p
        s.call("POST", "/api/join", {"name": "Bob", "pin": "abcd"}, expect=200)  # switch session to Bob
        s2 = Client(base)
        s2.call("POST", "/api/join", {"name": "Ada", "pin": "1234"})
        r = s2.call("POST", "/api/run", {"problem_id": "a-plus-b", "language": "python3",
                                         "code": SOLUTIONS["python3"], "input": "2 3\n"})
        assert r["verdict"] == "OK" and r["stdout"].strip() == "5" and r["matches"] is True, r
        print("run ok")

        for lid, code in SOLUTIONS.items():
            if not langs[lid]["available"]:
                print("skip", lid)
                continue
            time.sleep(3.1)  # submit throttle
            sid = s2.call("POST", "/api/submit", {"problem_id": "a-plus-b", "language": lid, "code": code})["id"]
            sub = wait_done(s2, sid)
            assert sub["verdict"] == "AC", (lid, sub)
            assert all("input" in x for x in sub["results"] if x["is_sample"])
            assert all("stdout" not in x for x in sub["results"] if not x["is_sample"])
            print("submit %-8s AC  %d/%d  %dms" % (lid, sub["score"], sub["max_score"], sub["time_ms"]))

        time.sleep(3.1)
        sid = s2.call("POST", "/api/submit", {"problem_id": "a-plus-b", "language": "cpp17",
                                              "code": "#include <iostream>\nint main(){long long a,b;std::cin>>a>>b;std::cout<<(a==0||a==-7?a+b:a-b);}"})["id"]
        sub = wait_done(s2, sid)
        assert sub["verdict"] == "WA" and 0 < sub["score"] < sub["max_score"], sub
        print("wrong solution -> WA with partial score %d/%d" % (sub["score"], sub["max_score"]))

        full = t.call("GET", "/api/admin/submissions/%d" % sid)
        assert full["code"] and all("expected" in x for x in full["results"])
        sb = t.call("GET", "/api/admin/scoreboard")
        assert sb["students"][0]["name"] == "Ada" and sb["students"][0]["solved"] == 1
        t.call("POST", "/api/admin/submissions/%d/rejudge" % sid, {})
        assert wait_done(t, sid, admin=True)["verdict"] == "WA"
        print("teacher views, scoreboard, rejudge ok")

        # validation of the example problems with reference solutions
        sieve = ("import sys\nn=int(sys.stdin.readline())\ns=bytearray([1])*(n+1)\ns[0]=0\nif n>=1:s[1]=0\n"
                 "i=2\nwhile i*i<=n:\n    if s[i]:s[i*i::i]=bytearray(len(range(i*i,n+1,i)))\n    i+=1\nprint(sum(s))\n")
        r = t.call("POST", "/api/admin/problems/count-primes/validate", {"language": "python3", "code": sieve})
        assert r["verdict"] == "AC", r
        r = t.call("POST", "/api/admin/problems/reverse-words/validate",
                   {"language": "python3", "code": "print(' '.join(input().split()[::-1]))"})
        assert r["verdict"] == "AC", r
        print("example problems validate with reference solutions")

        # MCP
        t.call("PUT", "/api/admin/settings", {"mcp_enabled": True, "mcp_port": mcp_port})
        token = json.load(open(os.path.join(data, "config.json")))["mcp_token"]
        m = Client("http://127.0.0.1:%d" % mcp_port)
        m.call("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, expect=401)
        auth = {"Authorization": "Bearer " + token}
        init = m.call("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}, headers=auth)
        assert init["result"]["serverInfo"]["name"] == "classjudge"
        m.call("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, expect=202, headers=auth)
        tools = m.call("POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=auth)["result"]["tools"]
        assert {"create_problem", "test_solution", "list_submissions"} <= {x["name"] for x in tools}
        res = m.call("POST", "/mcp", {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "create_problem", "arguments": {
                "title": "Max of N", "statement": "Print the maximum.", "difficulty": "Easy",
                "tests": [{"input": "3\n1 5 2\n", "is_sample": True}, {"input": "1\n-4\n"}, {"input": "4\n9 9 1 0\n"}],
                "reference_solution": {"language": "python3", "code": "input()\nprint(max(map(int,input().split())))"}}}}, headers=auth)
        payload = json.loads(res["result"]["content"][0]["text"])
        assert not res["result"]["isError"] and payload["tests"] == 3 and payload["outputs_generated_for_tests"] == [1, 2, 3], res
        got = t.call("GET", "/api/admin/problems/" + payload["id"])
        assert [x["output"].strip() for x in got["tests"]] == ["5", "-4", "9"] and not got["published"]
        res = m.call("POST", "/mcp", {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "test_solution", "arguments": {"id": payload["id"], "language": "cpp_new",
                                                   "code": "#include <bits/stdc++.h>\nint main(){int n;std::cin>>n;int m=-1e9,x;while(n--){std::cin>>x;m=std::max(m,x);}std::cout<<m;}"}}}, headers=auth)
        assert json.loads(res["result"]["content"][0]["text"])["verdict"] == "AC", res
        # stdio bridge
        bridge = subprocess.run([sys.executable, os.path.join(ROOT, "mcp_stdio.py")], input=json.dumps(
            {"jsonrpc": "2.0", "id": 9, "method": "tools/list"}) + "\n", capture_output=True, text=True,
            env=dict(os.environ, CLASSJUDGE_DATA=data), timeout=30)
        assert '"create_problem"' in bridge.stdout, bridge
        print("MCP http + stdio bridge ok")

        t.call("PUT", "/api/admin/settings", {"mcp_enabled": False})
        ok = True
        print("\nALL TESTS PASSED")
    finally:
        proc.terminate()
        try:
            out, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
        if not ok:
            print("---- server output ----\n" + out)
        shutil.rmtree(data, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
