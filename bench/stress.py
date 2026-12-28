"""Run a fresh Linux operator per concurrency level. No production credentials needed."""
import argparse
import concurrent.futures
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time

from bench import memory_kb, sign_in, start, status, stop


def high_water(pid):
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    raise RuntimeError("VmHWM unavailable")


def measure(binary, port, clients, count):
    os.environ["AEROS_PORT"] = str(port)
    proc, startup = start([binary], port, "/api/health")
    done = threading.Event()
    samples = []
    errors = []
    sampler = None
    try:
        time.sleep(2)
        idle = memory_kb(proc.pid)[0]
        cookie = sign_in(port)
        after_login_peak = high_water(proc.pid)
        gate = threading.Barrier(clients + 1, timeout=15)

        def sample():
            try:
                while not done.is_set():
                    with open(f"/proc/{proc.pid}/smaps_rollup") as file:
                        samples.append(next(int(row.split()[1]) for row in file if row.startswith("Rss:")))
                    done.wait(.01)
            except Exception as exc:
                errors.append(exc)

        def client(i):
            times = []
            gate.wait()
            for _ in range(i, count, clients):
                before = time.perf_counter()
                try:
                    ok = status(port, "/api/sensors", cookie) == 200
                except OSError:
                    ok = False
                if ok:
                    times.append((time.perf_counter() - before) * 1000)
            return times

        with concurrent.futures.ThreadPoolExecutor(max_workers=clients) as pool:
            futures = [pool.submit(client, i) for i in range(clients)]
            sampler = threading.Thread(target=sample)
            sampler.start()
            before = time.perf_counter()
            gate.wait()
            times = [t for f in futures for t in f.result()]
            seconds = time.perf_counter() - before
        done.set()
        sampler.join()
        if errors:
            raise errors[0]
        times.sort()

        def percentile(q):
            return round(times[math.ceil(len(times) * q) - 1], 2) if times else None

        return dict(clients=clients, requests=count, errors=count - len(times),
                    success_per_sec=round(len(times) / seconds, 1), elapsed_s=round(seconds, 3),
                    p50_ms=percentile(.5), p95_ms=percentile(.95), p99_ms=percentile(.99),
                    idle_kib=idle, login_hwm_kib=after_login_peak, lifetime_hwm_kib=high_water(proc.pid),
                    sensor_sample_peak_kib=max(samples), samples=len(samples),
                    final_kib=memory_kb(proc.pid)[0], start_ms=round(startup, 2))
    finally:
        done.set()
        if sampler is not None and sampler.is_alive():
            sampler.join()
        stop(proc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--clients", type=int, nargs="+", default=[1, 8, 32, 64])
    parser.add_argument("--requests", type=int, default=2000)
    parser.add_argument("--port", type=int, default=17089)
    args = parser.parse_args()
    if not 1 <= min(args.clients) <= max(args.clients) <= min(128, args.requests):
        parser.error("Use 1..128 clients and at least one request per client")
    binary = args.binary.resolve(strict=True)
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "panel"
        password = secrets.token_hex(24)
        for name in list(os.environ):
            if name.startswith("AEROS_"):
                del os.environ[name]
        os.environ["AEROS_HOME"] = str(root)
        if not Path("/run/systemd/system").exists():
            os.environ.update(XDG_CONFIG_HOME=str(root / "config"), XDG_RUNTIME_DIR=str(root / "runtime"))
        subprocess.run([binary, "init", "--stdin"], input=password.encode(), check=True)
        os.environ["BENCH_LOGIN"] = "admin:" + password
        failed = False
        for offset, clients in enumerate(args.clients):
            result = measure(binary, args.port + offset, clients, args.requests)
            print(json.dumps(result), flush=True)
            failed |= bool(result["errors"])
        return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
