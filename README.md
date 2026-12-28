<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img src="docs/logo-light.svg" alt="" width="96" height="96">
</picture>

# AerosPanel Blood

A slice of [AerosPanel](https://github.com/DevModee/Aeros-Panel) rewritten in [Blood](https://github.com/anomalyco/blood).
**0.8 MB of memory** at idle, where the Node.js panel takes 89 MB on the same machine.

![Dashboard with live data from an Alpine server](docs/dashboard.png)

</div>

This is an experiment, not a replacement. AerosPanel in Node.js deploys apps, takes backups and has a login. This slice reads a server and shows it: services, sensors, logs, the machine itself and one health check. It exists to measure what that part costs in a language without a garbage collector.

## Compared with the Node.js panel

Same machine, same script, one server at a time: Intel Celeron J3160 at 1.60 GHz, 8 GB of RAM, Alpine 3.25.0 (Linux 7.3.8, OpenRC), Node.js v26.15.0, Blood 0.0.25. Taken on 2026-12-27.

| | AerosPanel Blood | AerosPanel (Node.js) | Difference |
| :--- | ---: | ---: | ---: |
| Idle memory, RSS | **0.81 MB** | 89.0 MB | 110x less |
| Idle memory of its own (anonymous) | **0.11 MB** | 32.6 MB | 288x less |
| RSS after 1000 requests | **0.86 MB** | 94.2 MB | 110x less |
| Start to first HTTP 200, median | **4.4 ms** | 1335 ms | 303x faster |
| Read the sensors, median | **1.35 ms** | 4.67 ms | 3.5x faster |
| Read the sensors, CPU time | **0.76 ms** | 4.05 ms | 5.3x less |
| Threads | **1** | 11 | |
| On disk | **0.73 MB** | 93.0 MB (`node` 61.3, app 31.8) | 128x less |
| First page load, uncompressed | **13.6 KB**, no JavaScript | 338 KB | 25x less |
| Idle CPU over 10 s | 0% | 0% | same |

Read it with these in mind:

- **The two panels do not do the same work.** The Node.js one has accounts, SQLite, WebSockets, deployments and backups. This one has none of that.
- **Much of the difference is the runtime.** A bare `node:http` server that answers one fixed line takes 69.6 MB of RSS, starts in 361 ms and has 7 threads on this machine.
- **The sensor request is close, not equal.** The Node.js route also checks the session, and caches its reading for one second. This panel reads everything each time and has no session to check.
- **RSS counts the pages of the `node` binary**, which Node.js processes share. The anonymous row leaves them out.
- **The 27.1 MB in the AerosPanel README is another metric on another machine**: cgroup memory on a Celeron N3060 with Debian 13. This server has no cgroup accounting, so do not compare it with this table.
- Files were already in the page cache. A start right after boot is slower for both.

### From 2.1 MB to 0.8 MB

The first version was already small, but almost all of its memory was its own binary.

| | 0.1.0 | 0.2.0 |
| :--- | ---: | ---: |
| Binary | 2.36 MB | **0.73 MB** |
| Idle RSS | 2.11 MB | **0.81 MB** |
| Read the sensors, median | 3.12 ms | **1.35 ms** |
| Read the sensors, CPU time | 2.55 ms | **0.76 ms** |

1. **A small loopback client.** The app monitor used the full HTTP client, which brings TLS, X.509, AES and DNS to talk in plain text to `127.0.0.1`. [`src/probe.blood`](src/probe.blood) does that one request.
2. **`statvfs` in place of `df`.** Every sensor read started a process to learn the size of a disk. Now it is one call.
3. **`--opt z --lto full`.** Smaller code means fewer pages in memory.

The 0.2.0 version also does more: it added the SERVER_INFO view.

<details>
<summary>Commands</summary>

Raw results are in [`bench/results-2026-12-27.jsonl`](bench/results-2026-12-27.jsonl). On the Linux machine, with Python 3:

```sh
AEROS_SERVICES=samba,crond \
  python3 bench/bench.py blood 7080 /api/health /api/sensors 20 -- dist/aeros-linux-x64

PW="$(openssl rand -hex 16)"
PORT=7081 HOST=127.0.0.1 AEROS_DB_PATH=/tmp/bench.db AEROS_ADMIN_USER=bench AEROS_ADMIN_PASSWORD="$PW" BENCH_LOGIN="bench:$PW" \
  python3 bench/bench.py aerospanel-node 7081 /api/health /api/system/metrics 10 -- node /opt/aeros-panel/backend/dist/index.js

PORT=7082 python3 bench/bench.py node-floor 7082 / / 10 -- node bench/node-floor.mjs
```

Memory is in units of 1024 KB. Disk and page sizes are decimal. The page is the dashboard: HTML, CSS, logo and icon here; HTML, CSS, JavaScript and logo there.

</details>

## What it does

| View | Data |
| :--- | :--- |
| Dashboard | CPU, memory, disk, temperature, battery and uptime, from `/proc`, `/sys` and `statvfs`. State of each service. |
| Projects | State, memory and CPU time of each service. Its last 1000 log lines, 100 at a time. |
| Monitor | One request to a health URL on this machine: latency, HTTP status, app and database status. |
| Server info | System, hardware and network, with addresses hidden until you ask. Memory, threads and size of the panel itself. |

It works with systemd (`systemctl show`, `journalctl`) and with OpenRC (`/run/openrc`, `/var/log`). Nothing runs between requests. The pages are HTML and CSS from the server, with no JavaScript.

![Services and logs](docs/projects.png)

![App monitor](docs/monitor.png)

![Server identity and panel footprint](docs/server.png)

There is a JSON API with the same data: `GET /api/health`, `/api/services`, `/api/services/{name}/logs?page=0`, `/api/sensors`, `/api/server` and `POST /api/monitor` with `{"url": "http://127.0.0.1:3000/health"}`.

## Run

Build it (next section), copy the binary to the server and start it:

```sh
AEROS_SERVICES=nginx,postgresql ./aeros-linux-x64
```

| Variable | Meaning | Default |
| :--- | :--- | :--- |
| `AEROS_SERVICES` | Services to show, separated by commas | none |
| `AEROS_MONITOR_URL` | Health URL checked by the Monitor view | none |
| `AEROS_PORT` | Port on `127.0.0.1` | `7080` |
| `AEROS_DEMO` | `1` shows sample data | off |

Then open `http://127.0.0.1:7080`. From another computer, use a tunnel: `ssh -L 7080:127.0.0.1:7080 you@server`.

The user that runs it needs read access to the logs: group `systemd-journal` on systemd, `wheel` or `adm` for `/var/log/messages` on others.

On Windows there is no init system to read, so the panel starts in `DEMO` mode. It says so on every page, and services, sensors and logs are sample data. The monitor is real.

## Build

You need [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25) and Clang with LLD.

```sh
blood check
blood lint
blood test
blood build --opt z --lto full -o dist/aeros

# Static Linux binary, from any system. "generic" keeps it running on CPUs without AVX, such as old Celerons.
BLOOD_CPU=generic blood build --target x86_64-unknown-linux-musl --opt z --lto full -o dist/aeros-linux-x64
```

<details>
<summary>Building on Windows without installing Visual Studio components</summary>

This is the setup the published numbers were built with:

- `blood-windows-x64` 0.0.25 from the release page, checked against its `SHA256SUMS`.
- LLVM 22.1.8 unpacked with 7-Zip, not installed. `BLOOD_CC` points to its `clang.exe`.
- For `aeros.exe`: a Windows SDK in `LIB` and `INCLUDE`.
- For the Linux binary: a musl sysroot in `BLOOD_MUSL_SYSROOT`, made from the Alpine 3.22 packages `musl-dev` and `gcc` (for `crtbeginT.o`, `crtend.o`, `libgcc.a` and `libgcc_eh.a`). Debug sections were removed with `llvm-strip --strip-debug`, because this LLD build has no zlib.

</details>

## Security

- Listens on `127.0.0.1` only. **There is no login**, so do not publish it through a proxy.
- Answers only when `Host` is `localhost` or a loopback address, which stops DNS rebinding.
- A POST from another origin is refused.
- Service names go through the same rules as AerosPanel and must be on the configured list.
- The monitor accepts `http://127.0.0.1` and `http://localhost`, builds the request itself and does not follow redirects. The address it connects to is fixed to `127.0.0.1` in the code.
- Read only: it cannot start, stop or change a service.

## Limits

- Blood is a pre-alpha. Its Windows support is experimental and its formatter does not exist yet.
- The systemd path is covered by tests on recorded output. The run on a real server was on OpenRC.
- OpenRC has no memory accounting, so memory is the RSS of the service's process tree. Services without a pidfile show `N/A`.
- It serves one request at a time, and shows only one battery and one temperature.

## License

[MIT](LICENSE)
