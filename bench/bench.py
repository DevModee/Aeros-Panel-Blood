#!/usr/bin/env python3
"""Measures one HTTP server: time to its first 200, idle memory and idle CPU.

    python3 bench.py NAME PORT PATH RUNS -- COMMAND [ARG...]

Linux only, standard library only. Settings for COMMAND come from the environment.
Memory is read from /proc for the whole process tree, so a wrapper cannot hide a child.
"""
import json, os, signal, socket, statistics, subprocess, sys, time

SETTLE_S = 10
TICKS = os.sysconf("SC_CLK_TCK")


def status(port, path):
    try:
        with socket.create_connection(("127.0.0.1", port), 5) as s:
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode())
            data = b""
            while chunk := s.recv(65536):
                data += chunk
        return int(data.split(b" ", 2)[1])
    except (ConnectionError, IndexError):
        return 0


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
    rss = pss = 0
    for pid in tree(root):
        with open(f"/proc/{pid}/smaps_rollup") as f:
            for line in f:
                if line.startswith("Rss:"): rss += int(line.split()[1])
                if line.startswith("Pss:"): pss += int(line.split()[1])
    return rss, pss


def cpu_ticks(root):
    total = 0
    for pid in tree(root):
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rpartition(")")[2].split()
        total += int(fields[11]) + int(fields[12])
    return total


def start(command, port, path):
    if status(port, path):
        sys.exit(f"port {port} is already in use")
    began = time.perf_counter()
    child = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while status(port, path) != 200:
        if child.poll() is not None or time.perf_counter() - began > 30:
            sys.exit("the server did not answer 200")
        time.sleep(0.0005)
    return child, (time.perf_counter() - began) * 1000


def stop(child):
    child.send_signal(signal.SIGTERM)
    try:
        child.wait(5)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def main():
    name, port, path, runs = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
    command = sys.argv[sys.argv.index("--") + 1:]
    times = []
    for _ in range(runs):
        child, ms = start(command, port, path)
        times.append(ms)
        stop(child)
        time.sleep(0.05)
    child, _ = start(command, port, path)
    time.sleep(SETTLE_S)
    rss, pss = memory_kb(child.pid)
    before = cpu_ticks(child.pid)
    time.sleep(SETTLE_S)
    idle_cpu = (cpu_ticks(child.pid) - before) / TICKS / SETTLE_S * 100
    for _ in range(500):
        status(port, path)
    after_rss, after_pss = memory_kb(child.pid)
    stop(child)
    print(json.dumps({
        "name": name, "runs": runs,
        "start_ms_median": round(statistics.median(times), 1),
        "start_ms_min": round(min(times), 1), "start_ms_max": round(max(times), 1),
        "idle_rss_kb": rss, "idle_pss_kb": pss, "idle_cpu_percent": round(idle_cpu, 2),
        "rss_kb_after_500_requests": after_rss, "pss_kb_after_500_requests": after_pss,
    }))


main()
