"""Exercise Linux user services in a fresh private OpenRC or systemd workspace."""
import hashlib
import hmac
import http.client
import http.server
import ssl
import base64
import socket
import struct
import sqlite3
import threading
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request


def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)


def request(path, fields=None, code=200, headers=None, auth=True):
    conn = http.client.HTTPConnection("127.0.0.1", 17083, timeout=15)
    headers = dict(headers or {})
    if auth:
        headers["Cookie"] = cookie
    body = None
    if isinstance(fields, dict):
        body = urllib.parse.urlencode(fields)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif fields is not None:
        body = fields
    conn.request("POST" if body is not None else "GET", path, body, headers)
    response = conn.getresponse()
    html = response.read().decode()
    assert response.status == code, (path, response.status, code)
    conn.close()
    return html, response


def action(op, value="", code=303, name="demo"):
    return request("/manage", dict(action=op, name=name, name2=name, value=value), code)[0]


def check_browser():
    from playwright.sync_api import sync_playwright, expect

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(base_url="http://127.0.0.1:17083")
        page.set_default_timeout(8000)
        errors = []
        def http_status(response):
            if response.status >= 400:
                errors.append((response.status, urllib.parse.urlsplit(response.url).path))

        page.on("response", http_status)
        page.on("pageerror", lambda _: errors.append("script"))
        page.on("console", lambda msg: errors.append(("console", urllib.parse.urlsplit(msg.location["url"]).path, msg.text[:90] if msg.text.startswith("Failed to load resource") else "script")) if msg.type == "error" else None)
        page.goto("/")
        page.locator("[name=username]").fill("admin")
        page.locator("[name=password]").fill(password)
        page.locator("button").click()
        expect(page.locator("h2")).to_contain_text("DASHBOARD")
        page.goto("/projects?service=ab-demo")
        page.locator("#follow").click()
        with (root / "units/demo.log").open("a") as log:
            log.write("live <b>output</b>\n")
        expect(page.locator(".out pre")).to_contain_text("live <b>output</b>")
        assert not page.locator(".out pre b").count()
        page.locator("#follow").click()
        expect(page.locator("#follow")).to_have_text("LIVE")
        page.goto("/manage")
        page.locator("#shell summary").click()
        page.locator("#unlock input").fill(password)
        page.locator("#unlock button").click()
        expect(page.locator("#screen .xterm")).to_be_visible()
        page.locator("#screen .xterm").click()
        page.keyboard.type("n=42")
        page.keyboard.press("Enter")
        page.keyboard.type('echo "result=$n"')
        page.keyboard.press("Enter")
        expect(page.locator("#screen .xterm-rows")).to_contain_text("result=42")
        page.keyboard.type("vi browser-check.txt")
        page.keyboard.press("Enter")
        page.wait_for_timeout(600)
        page.keyboard.type("iEdited through Chrome", delay=50)
        page.keyboard.press("Escape")
        page.wait_for_timeout(1100)
        page.keyboard.type(":wq", delay=50)
        page.keyboard.press("Enter")
        for _ in range(40):
            if (root / "browser-check.txt").exists():
                break
            page.wait_for_timeout(100)
        assert (root / "browser-check.txt").read_text().strip() == "Edited through Chrome"
        page.locator("#disconnect").click()
        expect(page.locator("#unlock")).to_be_visible()
        page.get_by_role("button", name="Sign out").click()
        expect(page.locator("[name=password]")).to_be_visible()
        browser.close()
        assert not errors, errors
        print("Chrome login, live logs, shell state and logout passed")


def websocket(path, token=None):
    sock = socket.create_connection(("127.0.0.1", 17083), timeout=5)
    stream = sock.makefile("rb")
    key = base64.b64encode(os.urandom(16)).decode()
    protocols = f"Sec-WebSocket-Protocol: aeros, {token}\r\n" if token else ""
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:17083\r\nCookie: {cookie}\r\n"
                  "Origin: http://127.0.0.1:17083\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{protocols}\r\n").encode())
    resp = stream.readline()
    assert b" 101 " in resp, (path, resp[:40])
    while stream.readline() not in (b"\r\n", b""):
        pass
    return sock, stream


def read_until(stream, text):
    data = b""
    for _ in range(128):
        frame = stream.read(2)
        assert len(frame) == 2 and frame[0] == 130, frame
        size = frame[1]
        if size == 126:
            size = int.from_bytes(stream.read(2), "big")
        data += stream.read(size)
        if text in data:
            return
    raise RuntimeError("expected output missing")


def send_packet(sock, packet):
    mask = os.urandom(4)
    assert len(packet) < 126
    sock.sendall(bytes((130, 128 | len(packet))) + mask + bytes(b ^ mask[i%4] for i, b in enumerate(packet)))


def check_terminal():
    headers = {"Origin": "http://127.0.0.1:17083", "X-Aeros-Terminal": "open"}
    path = "/api/terminal"
    request(path, dict(action="open"), 403)
    request(path, dict(action="open"), 403, headers)
    request(path, dict(action="open"), 403, dict(headers, Origin="http://example.org"))
    headers["X-Aeros-Terminal"] = request(path, dict(action="open", value=password), headers=headers)[0]
    request(path, dict(action="read"), 403, {"Origin": headers["Origin"]})
    request(path, dict(action="line", value="echo bad\nnext"), 400, headers)
    request(path, dict(action="line", value="a=hello"), 204, headers)
    request(path, dict(action="line", value='echo "$a world"'), 204, headers)
    for _ in range(30):
        if "hello world" in request(path, dict(action="read"), headers=headers)[0]:
            break
        time.sleep(.1)
    else:
        raise RuntimeError("no terminal output")
    sock, stream = websocket("/ws/terminal", headers["X-Aeros-Terminal"])
    with sock, stream:
        read_until(stream, b"hello world")
        send_packet(sock, struct.pack(">BHH", 1, 90, 25))
        send_packet(sock, b"\0echo pty-$a\r")
        read_until(stream, b"pty-hello")
        send_packet(sock, b"\0vi editor-check.txt\r")
        time.sleep(.6)
        for byte in b"iAeros editor\x1b:wq\r":
            send_packet(sock, bytes([0, byte]))
            time.sleep(.08 if byte != 27 else 1.4)
        for _ in range(50):
            if (root / "editor-check.txt").exists():
                break
            time.sleep(.1)
        assert (root / "editor-check.txt").read_text().strip() == "Aeros editor"
    request(path, dict(action="interrupt"), 204, headers)
    request(path, dict(action="close"), 204, headers)
    request(path, dict(action="read"), 403, headers)
    print("Interactive terminal and origin checks passed")


def database_open():
    for fd in Path(f"/proc/{panel.pid}/fd").iterdir():
        try:
            if fd.readlink() == root / "panel.db":
                return True
        except FileNotFoundError:
            continue
    return False


def check_resume():
    # Exercise the idle transition after both interactive streams and a real job.
    assert database_open()
    for _ in range(80):
        time.sleep(.1)
        if not database_open() and len(list(Path(f"/proc/{panel.pid}/task").iterdir())) == 1:
            break
    else:
        raise RuntimeError("idle cleanup did not finish")
    rss = next(row for row in Path(f"/proc/{panel.pid}/smaps_rollup").read_text().splitlines()
               if row.startswith("Rss:"))
    assert request("/api/job")[0] == "demo / backup / succeeded"
    assert database_open()
    print("Resumed authenticated SQLite access after idle,", rss)


def wait_job(expected="succeeded"):
    for _ in range(160):
        state = request("/api/job")[0]
        if not state.endswith(" / running"):
            assert state.endswith(" / " + expected), state
            return
        time.sleep(0.1)
    raise RuntimeError("release did not finish")


def expect_version(version):
    for _ in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:17084/", timeout=1) as resp:
                assert resp.read().decode() == version
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("test service did not start")


def check_alerts(root):
    received = []

    class Receiver(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    cert = root / "cert.pem"
    key = root / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "1",
                    "-keyout", key, "-out", cert, "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1"], check=True, stderr=subprocess.DEVNULL)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    with http.server.HTTPServer(("127.0.0.1", 17088), Receiver) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            (root / "alert.curl").write_text(f'url = "https://127.0.0.1:17088/"\ncacert = "{cert}"\n')
            action("test-alert")
            action("alerts")
            action("domain", "broken", 409)
            action("mute")
            assert [event["event"] for event in received] == ["test", "operation-failed"]
            print("Local HTTPS notifications passed")
        finally:
            server.shutdown()


def commit(version):
    (origin / "server.py").write_text("""
import http.server, os
class Server(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'%s')
http.server.HTTPServer(('127.0.0.1', int(os.environ['PORT'])), Server).serve_forever()
""" % version)
    run("git", "-C", origin, "add", "server.py")
    run("git", "-C", origin, "-c", "user.name=Lab", "-c", "user.email=lab@example.org", "commit", "-qm", version)
    return subprocess.check_output(["git", "-C", origin, "rev-parse", "HEAD"]).decode().strip()


if os.getuid() == 0:
    sys.exit("Run as an unprivileged user")
binary = Path(sys.argv[1]).resolve()
os.umask(0o077)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / "panel"
    origin = Path(tmp) / "origin"
    password = secrets.token_hex(24)
    os.environ.update(AEROS_HOME=str(root), AEROS_PORT="17083")
    subprocess.run([binary, "init", "--stdin"], input=password.encode(), check=True)
    assert root.stat().st_mode & 0o777 == 0o700
    assert subprocess.run([binary, "init", "--stdin"], input=b"cannot-overwrite").returncode != 0
    assert (root / "panel.db").stat().st_mode & 0o077 == 0
    if binary.name != "aeros-linux-386":
        # Simulate a 0.4 workspace using the private verifier just provisioned.
        with sqlite3.connect(root / "panel.db") as db:
            verifier = db.execute("SELECT value FROM state WHERE key='admin'").fetchone()[0]
        db.close()
        (root / "admin").write_text(verifier)
        (root / "units/demo.daily").write_text("off")
        (root / "panel.db").unlink()
    systemd = Path("/run/systemd/system").exists()
    if systemd:
        run("systemctl", "--user", "show-environment")
        if subprocess.run(["systemctl", "--user", "cat", "ab-demo.service"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            sys.exit("ab-demo.service is already registered")
    else:
        os.environ.update(XDG_CONFIG_HOME=str(root / "config"), XDG_RUNTIME_DIR=str(root / "runtime"))
    run("git", "init", "-q", "-b", "main", origin)
    commit("first")
    app = root / "apps/demo"
    run("git", "clone", "-q", origin, app)
    if shutil.which("tmux"):
        os.environ["AEROS_TERMINAL"] = "1"
    # Hold tar until we have verified that HTTP still responds.
    tools = Path(tmp) / "bin"
    tools.mkdir()
    tar = tools / "tar"
    tar.write_text(f'#!/bin/sh\ntouch "{root}/started"\nwhile test -e "{root}/hold"; do sleep .1; done\nexec {shutil.which("tar")} "$@"\n')
    tar.chmod(0o700)
    panel = subprocess.Popen([binary], env=dict(os.environ, PATH=str(tools)+":"+os.environ["PATH"]))
    cookie = ""
    try:
        time.sleep(0.4)
        assert panel.poll() is None
        request("/manage", code=401)
        request("/api/status", code=404)
        request("/login", dict(username="admin", password=password), 403, {"Origin": "http://evil.example"})
        _, response = request("/login", dict(username="admin", password=password), 303)
        cookie = response.getheader("Set-Cookie").split(";")[0]
        assert ("[Service]" if systemd else "openrc-run") in action("preview", "python", 200)
        if shutil.which("tmux"):
            check_terminal()
        request("/ws/logs/ab-demo", code=403)
        request("/ws/logs/ab-demo", code=403, headers={"Origin": "http://example.org"})
        request("/ws/terminal", code=403, headers={"Origin": "http://127.0.0.1:17083"})
        action("start", name="sshd", code=400)
        action("create", "python")
        action("env", "APP_X=$(id)", 409)
        action("env", "PORT=17084")
        action("enable")
        action("disable")
        action("start")
        expect_version("first")
        sock, stream = websocket("/ws/logs/ab-demo")
        with sock, stream:
            read_until(stream, b"GET /")
            if binary.name != "aeros-linux-386":
                request("/api/job")
                time.sleep(6)
                assert database_open(), "closed SQLite while following logs"
            with (root / "units/demo.log").open("a") as log:
                log.write("appended line\n")
            read_until(stream, b"appended line")
        print("Live log socket passed")
        if shutil.which("caddy"):
            (root / "Caddyfile").write_text(
                "{\n admin 127.0.0.1:17085\n default_bind 127.0.0.1\n auto_https off\n http_port 17086\n https_port 17087\n}\n"
                "http://localhost:17086 {\n respond ok\n}\nimport domains/*.caddy\n")
            proxy = subprocess.Popen(["caddy", "run", "--config", root / "Caddyfile"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     env=dict(os.environ, XDG_DATA_HOME=str(root / "data")))
            try:
                time.sleep(1)
                assert proxy.poll() is None
                request("/manage", dict(action="domain", name="demo", value="app.example.org", port=17084), 303)
                config = urllib.request.urlopen("http://127.0.0.1:17085/config/").read()
                assert b"127.0.0.1:17084" in config
                action("unlink")
                assert b"127.0.0.1:17084" not in urllib.request.urlopen("http://127.0.0.1:17085/config/").read()
                print("Caddy reload and removal passed")
            finally:
                proxy.terminate()
                proxy.wait(10)
        check_alerts(root)
        action("publish")
        assert json.loads(request("/api/status", auth=False)[0]) == [{"name": "demo", "state": "active"}]
        hold = root / "hold"
        hold.touch()
        try:
            action("backup")
            for _ in range(50):
                if (root / "started").exists():
                    break
                time.sleep(.1)
            assert (root / "started").exists()
            assert request("/api/job")[0] == "demo / backup / running"
            request("/api/sensors")
            action("deploy", code=409)
        finally:
            hold.unlink()
        wait_job()
        with sqlite3.connect(root / "panel.db") as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            saved = dict(db.execute("SELECT key,value FROM state"))
            if (root / "admin").exists():
                assert saved["units/demo.daily"] == "off"
                assert (root / "admin").read_text() == saved["admin"]
            assert saved["release"] == "demo:backup:succeeded"
            assert saved["public"] == "on" and saved["admin"].startswith("admin:")
            assert password not in (root / "panel.db").read_bytes().decode(errors="ignore")
        if binary.name != "aeros-linux-386":
            check_resume()
        action("daily")
        run("env", "AEROS_DAILY=1", binary)
        archives = list((root / "archives").glob("*.tar.gz"))
        assert len(archives) == 2
        with tarfile.open(archives[0]) as saved:
            assert "demo/server.py" in saved.getnames()
        action("pause")
        build = root / "units/demo.build"
        commit("second")
        build.write_text('#!/bin/sh\nexit 1\n')
        build.chmod(0o700)
        action("deploy")
        wait_job("failed")
        expect_version("first")
        build.write_text('#!/bin/sh\nsleep 2\ntouch "$1/../built"\n')
        started = time.monotonic()
        action("deploy")
        assert request("/api/job")[0].endswith(" / running")
        request("/api/sensors")
        action("deploy", code=409)
        assert time.monotonic() - started < 2
        wait_job()
        expect_version("second")
        assert (app.parent / "built").exists()
        action("rollback")
        wait_job()
        expect_version("first")
        key = secrets.token_hex(32)
        (root / "units/demo.key").write_text(key)
        action("hook")
        body = json.dumps({"ref": "refs/heads/main", "after": commit("third"), "repository": {"name": "demo"}}).encode()
        request("/hooks/demo", body, 403, auth=False)
        headers = {"X-Hub-Signature-256": "sha256=" + hmac.new(key.encode(), body, hashlib.sha256).hexdigest()}
        request("/hooks/demo", body, 202, headers=headers, auth=False)
        wait_job()
        expect_version("third")
        request("/hooks/demo", body, 409, headers, False)
        action("monitor", "http://127.0.0.1:17084/")
        view = request("/monitor")[0]
        assert "HEALTHY" in view and "Recent checks" in view
        assert "GET /" in request("/projects")[0]
        snapshot = root / "units/snapshot"
        snapshot.write_text('#!/bin/sh\necho "[]" > "$1/catalog.json"\n')
        snapshot.chmod(0o700)
        action("snapshot")
        assert (root / "fallback/catalog.json").exists()
        assert "GET /" in request("/api/services/ab-demo/logs")[0]
        action("force")
        assert json.loads((root / "fallback/override.json").read_text())["forced"]
        action("auto")
        if os.getenv("AEROS_BROWSER_TEST") == "1":
            check_browser()
            request("/api/sensors", code=401)
            _, response = request("/login", dict(username="admin", password=password), 303)
            cookie = response.getheader("Set-Cookie").split(";")[0]
        action("stop")
        action("remove", "demo")
        assert app.exists()
        request("/logout", {}, 303)
        request("/api/sensors", code=401)
        print("systemd operator smoke passed" if systemd else "OpenRC operator smoke passed")
    finally:
        if systemd and (root / "units/ab-demo.service").exists():
            subprocess.run(["systemctl", "--user", "disable", "--now", "ab-demo.service"])
        if not systemd and (root / "config/rc/init.d/ab-demo").exists():
            subprocess.run(["rc-service", "--user", "ab-demo", "stop"])
        panel.terminate()
        panel.wait(5)
