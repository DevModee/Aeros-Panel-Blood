"""Measure Linux operator RSS after real requests and time the next SQLite read."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import time

from bench import memory_kb, request, sign_in, start, status, stop, SETTLE_S


def exercise(binary, port, cycles):
    password = secrets.token_hex(24)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "panel"
        for key in list(os.environ):
            if key.startswith("AEROS_") or key == "BENCH_LOGIN":
                del os.environ[key]
        os.environ.update(AEROS_HOME=str(root), AEROS_PORT=str(port), AEROS_TERMINAL="1")
        if not Path("/run/systemd/system").exists():
            os.environ.update(XDG_CONFIG_HOME=str(root / "config"), XDG_RUNTIME_DIR=str(root / "runtime"))
        subprocess.run([binary, "init", "--stdin"], input=password.encode(), check=True)
        # A known status prevents a failed database read from passing as an empty job.
        with sqlite3.connect(root / "panel.db") as db:
            db.execute("INSERT OR REPLACE INTO state VALUES ('release','demo:backup:succeeded')")
        db.close()
        os.environ["BENCH_LOGIN"] = "admin:" + password
        child, _ = start([binary], port, "/api/health")
        try:
            headers = sign_in(port)
            for cycle in range(cycles):
                for path in ("/", "/manage", "/xterm.js", "/projects", "/monitor", "/api/sensors"):
                    if status(port, path, headers) != 200:
                        raise RuntimeError(f"failed to load {path}")
                busy = memory_kb(child.pid)
                time.sleep(SETTLE_S)
                rss, pss, anon = memory_kb(child.pid)
                before = time.perf_counter_ns()
                response = request(port, "/api/job", headers=headers)
                elapsed = (time.perf_counter_ns() - before) / 1e6
                if not response.endswith(b"demo / backup / succeeded"):
                    raise RuntimeError("session or SQLite state lost after idle")
                print(json.dumps(dict(cycle=cycle + 1, active_rss_kib=busy[0],
                                      active_anon_kib=busy[2], idle_s=SETTLE_S,
                                      idle_rss_kib=rss, idle_pss_kib=pss, idle_anon_kib=anon,
                                      resume_ms=round(elapsed, 3),
                                      resumed_rss_kib=memory_kb(child.pid)[0])), flush=True)
        finally:
            stop(child)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--port", type=int, default=17140)
    parser.add_argument("--cycles", type=int, default=3)
    args = parser.parse_args()
    if args.cycles < 1 or os.getuid() == 0:
        parser.error("Run at least one cycle as an unprivileged user")
    os.umask(0o077)
    exercise(args.binary.resolve(strict=True), args.port, args.cycles)
