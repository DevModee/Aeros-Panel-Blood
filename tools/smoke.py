"""Exercise Linux user services in a fresh private OpenRC workspace."""
import getpass
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import runpy
import secrets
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


def expect_version(version):
    for _ in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:17084/", timeout=1) as resp:
                assert resp.read().decode() == version
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("test service did not start")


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
    getpass.getpass = lambda *_: password
    sys.argv = ["setup.py", str(root)]
    runpy.run_path(str(Path(__file__).with_name("setup.py")))
    os.environ.update(AEROS_HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
                      XDG_RUNTIME_DIR=str(root / "runtime"), AEROS_PORT="17083")
    run("git", "init", "-q", "-b", "main", origin)
    commit("first")
    app = root / "apps/demo"
    run("git", "clone", "-q", origin, app)
    panel = subprocess.Popen([binary])
    cookie = ""
    try:
        time.sleep(0.4)
        assert panel.poll() is None
        request("/manage", code=401)
        request("/api/status", code=404)
        request("/login", dict(username="admin", password=password), 403, {"Origin": "http://evil.example"})
        _, response = request("/login", dict(username="admin", password=password), 303)
        cookie = response.getheader("Set-Cookie").split(";")[0]
        assert "openrc-run" in action("preview", "python", 200)
        action("start", name="sshd", code=400)
        action("create", "python")
        action("env", "APP_X=$(id)", 409)
        action("env", "PORT=17084")
        action("enable")
        action("disable")
        action("start")
        expect_version("first")
        action("publish")
        assert json.loads(request("/api/status", auth=False)[0]) == [{"name": "demo", "state": "active"}]
        action("backup")
        action("daily")
        run("env", "AEROS_DAILY=1", binary)
        archives = list((root / "archives").glob("*.tar.gz"))
        assert len(archives) == 2
        with tarfile.open(archives[0]) as saved:
            assert "demo/server.py" in saved.getnames()
        action("pause")
        commit("second")
        action("deploy")
        expect_version("second")
        action("rollback")
        expect_version("first")
        key = secrets.token_hex(32)
        (root / "units/demo.key").write_text(key)
        action("hook")
        body = json.dumps({"ref": "refs/heads/main", "after": commit("third")}).encode()
        request("/hooks/demo", body, 403, auth=False)
        headers = {"X-Hub-Signature-256": "sha256=" + hmac.new(key.encode(), body, hashlib.sha256).hexdigest()}
        request("/hooks/demo", body, headers=headers, auth=False)
        expect_version("third")
        request("/hooks/demo", body, 409, headers, False)
        action("monitor", "http://127.0.0.1:17084/")
        assert "HEALTHY" in request("/monitor")[0]
        action("stop")
        action("remove", "demo")
        assert app.exists()
        request("/logout", {}, 303)
        request("/api/sensors", code=401)
        print("OpenRC operator smoke passed")
    finally:
        if (root / "config/rc/init.d/ab-demo").exists():
            subprocess.run(["rc-service", "--user", "ab-demo", "stop"])
        panel.terminate()
        panel.wait(5)
