"""Entry point: ``python3 -m classjudge`` (or ./start.command)."""

import argparse
import os
import signal
import ssl
import subprocess
import sys
import threading
import webbrowser

from . import __version__, vendor
from .config import Config
from .server import App, Server, lan_addresses, local_hostname

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def ensure_cert(data_dir, hosts):
    cert = os.path.join(data_dir, "cert.pem")
    key = os.path.join(data_dir, "key.pem")
    sans_file = os.path.join(data_dir, "cert.sans")
    names = ["DNS:localhost", "IP:127.0.0.1"]
    for h in hosts:
        entry = ("IP:" if h.replace(".", "").isdigit() else "DNS:") + h
        if entry not in names:
            names.append(entry)
    if os.path.exists(cert) and os.path.exists(key):
        if not os.path.exists(sans_file):
            return cert, key  # user-provided certificate: leave it alone
        old = set(filter(None, open(sans_file).read().strip().split(",")))
        if set(names) <= old:
            return cert, key
        names = sorted(old | set(names))  # a new network address: regenerate
    san = ",".join(names)
    print("Creating self-signed HTTPS certificate for: %s" % san)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
                    "-keyout", key, "-out", cert, "-days", "3650",
                    "-subj", "/CN=ClassJudge self-signed/O=ClassJudge",
                    "-addext", "subjectAltName=" + san,
                    "-addext", "basicConstraints=critical,CA:FALSE",
                    "-addext", "extendedKeyUsage=serverAuth"],
                   check=True, capture_output=True)
    os.chmod(key, 0o600)
    with open(sans_file, "w") as f:
        f.write(san)
    return cert, key


def main(argv=None):
    ap = argparse.ArgumentParser(prog="classjudge", description="ClassJudge coding classroom server")
    ap.add_argument("--data", default=os.environ.get("CLASSJUDGE_DATA", os.path.join(APP_DIR, "data")),
                    help="data directory (default: ./data)")
    ap.add_argument("--port", type=int, help="port for students (default 8443, saved)")
    ap.add_argument("--host", help="address to listen on (default 0.0.0.0, saved)")
    ap.add_argument("--http", action="store_true", help="serve plain HTTP instead of HTTPS (saved)")
    ap.add_argument("--https", action="store_true", help="serve HTTPS (default, saved)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the teacher dashboard")
    ap.add_argument("--reset-password", action="store_true", help="clear the teacher password")
    args = ap.parse_args(argv)

    data_dir = os.path.abspath(os.path.expanduser(args.data))
    os.makedirs(data_dir, exist_ok=True)
    os.chmod(data_dir, 0o700)
    config = Config(data_dir)
    if args.port:
        config.update(port=args.port)
    if args.host:
        config.update(host=args.host)
    if args.http:
        config.update(https=False)
    if args.https:
        config.update(https=True)
    if args.reset_password:
        config.update(admin_password_hash="", admin_password_salt="")
        print("Teacher password cleared; set a new one at https://localhost:%s/admin" % config.get("port"))

    print("ClassJudge %s" % __version__)
    if vendor.missing():
        print("Fetching open-source editor libraries (one time)...")
        try:
            vendor.install()
        except Exception as e:
            print("  could not download (%s). Students' browsers will load them from a CDN instead." % e)

    print("Detecting compilers...")
    app = App(config, data_dir)
    for l in app.judge.language_list():
        mark = "ok " if l["available"] else "-- "
        print("  %s %-10s %s %s" % (mark, l["name"], l["version"] if l["id"].startswith("cpp") else "", l["note"]))

    marker = os.path.join(data_dir, ".examples_imported")
    if not os.path.exists(marker):
        if not app.problems.list():
            import json
            try:
                with open(os.path.join(APP_DIR, "examples", "problems", "starter-pack.json"), encoding="utf-8") as f:
                    for p in json.load(f)["problems"]:
                        p["published"] = False  # teacher decides what students see
                        app.problems.create(p)
                print("Added example problems (see Problems in the teacher dashboard).")
            except (OSError, ValueError) as e:
                print("Could not add example problems: %s" % e)
        open(marker, "w").close()

    host, port = config.get("host"), int(config.get("port"))
    hostname = local_hostname()
    ips = lan_addresses()
    ctx = None
    if config.get("https"):
        cert, key = ensure_cert(data_dir, [hostname] + ips)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key)
    try:
        httpd = Server((host, port), app, ctx)
    except OSError as e:
        print("Cannot listen on port %d: %s\nIs ClassJudge already running? Or try another port: --port %d" % (port, e, port + 1))
        return 1
    try:
        app.apply_mcp()
    except OSError as e:
        print("MCP server could not start on port %s: %s" % (config.get("mcp_port"), e))

    def shutdown():
        httpd.shutdown()

    app.shutdown_cb = shutdown
    signal.signal(signal.SIGTERM, lambda *a: threading.Thread(target=shutdown, daemon=True).start())

    scheme = "https" if ctx else "http"
    print("")
    print("=" * 64)
    print(" Teacher dashboard:  %s://localhost:%d/admin" % (scheme, port))
    print(" Students open:")
    for h in [hostname] + ips:
        print("     %s://%s:%d/" % (scheme, h, port))
    if app.mcp_server.running:
        print(" MCP (AI tools):     http://127.0.0.1:%s/mcp" % config.get("mcp_port"))
    if ctx:
        print(" (Self-signed certificate: browsers show a warning the first time;")
        print("  choose 'Advanced' -> 'Proceed' / 'Visit this website'.)")
    print(" Use 'Stop Server' in the app to stop." if os.environ.get("CLASSJUDGE_GUI") else " Press Ctrl+C to stop.")
    print("=" * 64)
    sys.stdout.flush()

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open("%s://localhost:%d/admin" % (scheme, port))).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nStopping...")
        app.mcp_server.stop()
        httpd.server_close()
        app.judge.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
