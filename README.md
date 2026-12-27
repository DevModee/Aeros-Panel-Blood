<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img src="docs/logo-light.svg" alt="" width="96" height="96">
</picture>

# AerosPanel Blood

A slice of [AerosPanel](https://github.com/DevModee/Aeros-Panel) rewritten in [Blood](https://github.com/anomalyco/blood).
One static binary, 2.4 MB on disk, 2.1 MB of memory at idle.

![Dashboard with live data from an Alpine server](docs/dashboard.png)

</div>

This is an experiment, not a replacement. AerosPanel in Node.js deploys apps, takes backups and has a login. This slice reads a server and shows it: services, sensors, logs and one health check. It exists to measure what that part costs in a language without a garbage collector.

## Measured

Same machine, same script, one server at a time: Intel Celeron J3160 at 1.60 GHz, 8 GB of RAM, Alpine 3.25.0 (Linux 7.3.8, OpenRC), Node.js v26.15.0, Blood 0.0.25. Taken on 2026-12-27.

| | AerosPanel Blood | AerosPanel (Node.js) | Bare `node:http` server |
| :--- | ---: | ---: | ---: |
| Start to first HTTP 200, median | **4.4 ms** | 1240 ms | 356 ms |
| Idle memory, RSS | **2.1 MB** | 88.9 MB | 69.4 MB |
| Idle memory, PSS | **2.1 MB** | 51.3 MB | 36.5 MB |
| RSS after 500 requests | **2.1 MB** | 89.5 MB | 73.8 MB |
| Idle CPU over 10 s | 0% | 0% | 0% |
| On disk | **2.4 MB** | 61.3 MB of `node` + 31.8 MB of app | 61.3 MB of `node` |

Read it with these in mind:

- **The two panels do not do the same work.** The Node.js one loads Express, SQLite, WebSockets, accounts and deployments. The third column is there for that reason: a Node.js server that does nothing already takes 69.4 MB.
- **RSS counts the pages of the `node` binary.** Those pages are shared between Node.js processes. PSS splits them, and another Node.js process was running on this machine, so its PSS would be higher alone.
- **Memory is higher once pages have been served.** After the dashboard, projects and monitor views, Blood was at 2.4 MB of RSS, 0.2 MB of it private. The production Node.js panel on the same server, up for days, was at 80.7 MB, 24.4 MB of it private.
- **The 27.1 MB in the AerosPanel README is another metric on another machine**: cgroup memory on a Celeron N3060 with Debian 13. This server has no cgroup accounting, so the two numbers cannot be compared.
- Files were already in the page cache. A start right after boot is slower for both.

<details>
<summary>Raw results and commands</summary>

```json
{"name": "blood-slice-final", "runs": 20, "start_ms_median": 4.4, "start_ms_min": 3.6, "start_ms_max": 7.3, "idle_rss_kb": 2156, "idle_pss_kb": 2144, "idle_cpu_percent": 0.0, "rss_kb_after_500_requests": 2156, "pss_kb_after_500_requests": 2144}
{"name": "aerospanel-node", "runs": 10, "start_ms_median": 1240.5, "start_ms_min": 1179.4, "start_ms_max": 2257.2, "idle_rss_kb": 91052, "idle_pss_kb": 52495, "idle_cpu_percent": 0.0, "rss_kb_after_500_requests": 91648, "pss_kb_after_500_requests": 53050}
{"name": "node-floor", "runs": 10, "start_ms_median": 355.8, "start_ms_min": 347.2, "start_ms_max": 1336.6, "idle_rss_kb": 71072, "idle_pss_kb": 37351, "idle_cpu_percent": 0.0, "rss_kb_after_500_requests": 75520, "pss_kb_after_500_requests": 41586}
```

On the Linux machine, with Python 3:

```sh
AEROS_SERVICES=samba,crond \
  python3 bench/bench.py blood-slice 7080 /api/health 20 -- dist/aeros-linux-x64

PORT=7081 HOST=127.0.0.1 AEROS_DB_PATH=/tmp/bench.db AEROS_ADMIN_USER=bench AEROS_ADMIN_PASSWORD="$(openssl rand -base64 18)" \
  python3 bench/bench.py aerospanel-node 7081 /api/health 10 -- node /opt/aeros-panel/backend/dist/index.js

PORT=7082 python3 bench/bench.py node-floor 7082 / 10 -- node bench/node-floor.mjs
```

1 MB is 1024 KB for memory. Disk sizes are in decimal megabytes.

</details>

## What it does

| View | Data |
| :--- | :--- |
| Dashboard | CPU, memory, disk, temperature, battery and uptime, from `/proc`, `/sys` and `df`. State of each service. |
| Projects | State, memory and CPU time of each service. Its last 1000 log lines, 100 at a time. |
| Monitor | One request to a health URL on this machine: latency, HTTP status, app and database status. |

It works with systemd (`systemctl show`, `journalctl`) and with OpenRC (`/run/openrc`, `/var/log`). Nothing runs between requests. The pages are HTML and CSS from the server, with no JavaScript.

![Services and logs](docs/projects.png)

![App monitor](docs/monitor.png)

There is a JSON API with the same data: `GET /api/health`, `/api/services`, `/api/services/{name}/logs?page=0`, `/api/sensors` and `POST /api/monitor` with `{"url": "http://127.0.0.1:3000/health"}`.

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
blood build -o dist/aeros

# Static Linux binary, from any system. "generic" keeps it running on CPUs without AVX, such as old Celerons.
BLOOD_CPU=generic blood build --target x86_64-unknown-linux-musl -o dist/aeros-linux-x64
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
- The monitor accepts `http://127.0.0.1` and `http://localhost`, rebuilds the URL itself and does not follow redirects.
- Read only: it cannot start, stop or change a service.

## Limits

- Blood is a pre-alpha. Its Windows support is experimental and its formatter does not exist yet.
- The systemd path is covered by tests on recorded output. The run on a real server was on OpenRC.
- OpenRC has no memory accounting, so memory is the RSS of the service's process tree. Services without a pidfile show `N/A`.
- It serves one request at a time, and shows only one battery and one temperature.

## License

[MIT](LICENSE)
