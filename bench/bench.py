#!/usr/bin/env python3
"""Measures one HTTP server: time to its first 200, idle memory, and the cost of a request.

    python3 bench.py NAME PORT HEALTH_PATH WORK_PATH RUNS -- COMMAND [ARG...]

HEALTH_PATH is polled until it answers 200. WORK_PATH is the request whose latency and CPU time
are measured. Set BENCH_LOGIN=user:password to sign in to AerosPanel first.

Linux only, standard library only. Settings for COMMAND come from the environment.
Memory is read from /proc for the whole process tree, so a wrapper cannot hide a child.
"""
import json, os, signal, socket, statistics, subprocess, sys, time

SETTLE_S = 10
REQUESTS = 1000
TICKS = os.sysconf("SC_CLK_TCK")


def request(port, path, method="GET", body="", headers=""):
    head = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n{headers}"
    if body:
        head += f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
    with socket.create_connection(("127.0.0.1", port), 5) as s:
        s.sendall(f"{head}\r\n{body}".encode())
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    return data


def status(port, path, headers=""):
    try:
        return int(request(port, path, headers=headers).split(b" ", 2)[1])
    except (ConnectionError, IndexError):
        return 0


def sign_in(port):
    if "BENCH_LOGIN" not in os.environ:
        return ""
    user, password = os.environ["BENCH_LOGIN"].split(":", 1)
    body = json.dumps({"username": user, "password": password})
    for line in request(port, "/api/auth/login", "POST", body).split(b"\r\n"):
        if line.lower().startswith(b"set-cookie:"):
            return "Cookie: " + line[11:].split(b";")[0].strip().decode() + "\r\n"
    sys.exit("sign in failed")


def tree(root):
    parents = {}
    for name in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{name}/stat") as f:
                parents[int(name)] = int(f.read().rpartition(")")[2].split()[1])
        except OSError:
            pass
    found = [root]
    for pid in found:
        found += [p for p, parent in parents.items() if parent == pid]
    return found


def memory_kb(root):
    rss = pss = anonymous = 0
    for pid in tree(root):
        with open(f"/proc/{pid}/smaps_rollup") as f:
            for line in f:
                if line.startswith("Rss:"): rss += int(line.split()[1])
                if line.startswith("Pss:"): pss += int(line.split()[1])
                if line.startswith("Anonymous:"): anonymous += int(line.split()[1])
    return rss, pss, anonymous


def threads(root):
    return sum(len(os.listdir(f"/proc/{pid}/task")) for pid in tree(root))


def cpu_ticks(root):
    total = 0
    for pid in tree(root):
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rpartition(")")[2].split()
        # Own time plus that of children already waited for, such as a command run per request.
        total += sum(int(n) for n in fields[11:15])
    return total


def start(command, port, path):
    if status(port, path):
        sys.exit(f"port {port} is already in use")
    began = time.perf_counter()
    env = os.environ.copy()
    env.pop("BENCH_LOGIN", None)
    child = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while status(port, path) != 200:
            if child.poll() is not None or time.perf_counter() - began > 30:
                sys.exit("the server did not answer 200")
            time.sleep(0.0005)
    except BaseException:
        stop(child)
        raise
    return child, (time.perf_counter() - began) * 1000


def stop(child):
    child.send_signal(signal.SIGTERM)
    try:
        child.wait(5)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def main():
    name, port, path, work, runs = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5])
    command = sys.argv[sys.argv.index("--") + 1:]
    times = []
    for _ in range(runs):
        child, ms = start(command, port, path)
        times.append(ms)
        stop(child)
        time.sleep(0.05)
    child, _ = start(command, port, path)
    try:
        time.sleep(SETTLE_S)
        rss, pss, anonymous = memory_kb(child.pid)
        idle_threads = threads(child.pid)
        before = cpu_ticks(child.pid)
        time.sleep(SETTLE_S)
        idle_cpu = (cpu_ticks(child.pid) - before) / TICKS / SETTLE_S * 100

        headers = sign_in(port)
        login_rss, _, _ = memory_kb(child.pid)
        before = cpu_ticks(child.pid)
        took = []
        for _ in range(REQUESTS):
            began = time.perf_counter()
            if status(port, work, headers) != 200:
                sys.exit(f"{work} did not answer 200")
            took.append((time.perf_counter() - began) * 1000)
        work_cpu = (cpu_ticks(child.pid) - before) / TICKS * 1000 / REQUESTS
        after_rss, after_pss, after_anonymous = memory_kb(child.pid)
    finally:
        stop(child)
    took.sort()
    print(json.dumps({
        "name": name, "runs": runs,
        "start_ms_median": round(statistics.median(times), 1),
        "start_ms_min": round(min(times), 1), "start_ms_max": round(max(times), 1),
        "idle_rss_kb": rss, "idle_pss_kb": pss, "idle_anonymous_kb": anonymous,
        "rss_kb_after_login": login_rss, "idle_threads": idle_threads, "idle_cpu_percent": round(idle_cpu, 2),
        "work": work, "requests": REQUESTS,
        "work_ms_median": round(statistics.median(took), 2), "work_ms_p99": round(took[int(REQUESTS * 0.99)], 2),
        "work_cpu_ms_per_request": round(work_cpu, 2),
        "rss_kb_after_work": after_rss, "pss_kb_after_work": after_pss, "anonymous_kb_after_work": after_anonymous,
    }))


if __name__ == "__main__":
    main()
