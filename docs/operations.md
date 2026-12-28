# Run a private operator panel

Run as a dedicated unprivileged Linux user with a working user service manager. The panel, the code you deploy and optional build scripts share that account. Only use trusted apps and repositories. A project can read the account's other files. Keep the listener private and use a dedicated browser profile or SSH tunnel on a trusted computer. Cookies on loopback can also reach other ports on that host.

## First run

Use a new absolute path with simple ASCII characters. The executable creates the private directories and password verifier. Python is only needed for the test tools, benchmarks and Python-based app templates.

```sh
umask 077
export AEROS_HOME="$HOME/aeros-data"
AEROS_BIN="$HOME/.local/bin/aeros" # or ./dist/aeros-linux-x64
"$AEROS_BIN" init

# Keep the normal login environment for systemd --user.
if [ -f /run/openrc/softlevel ]; then
  export XDG_CONFIG_HOME="$AEROS_HOME/config"
  export XDG_RUNTIME_DIR="$AEROS_HOME/runtime"
fi

export AEROS_SERVICES=nginx,postgresql
"$AEROS_BIN"
```

Sign in as `admin` at `http://127.0.0.1:7080/`. The verifier uses scrypt with N=16384, r=8, p=1. Five login attempts per minute. One active HttpOnly SameSite=Strict session, expiring after eight hours, logout, a new login or a restart. Do not run this on a shared or untrusted loopback network.

Without `AEROS_HOME` the original unauthenticated read-only mode is selected. Do not drop the variable when restarting. A configured but invalid directory prevents startup. Use the same environment for scheduled jobs. No system unit or crontab is modified by setup.

Run `init` only once. It reads the password twice with echo disabled. For automation, `init --stdin` reads a single password from a pipe until EOF (12 to 512 bytes, optional final LF). Keep credentials out of the command line.

## Upgrading and persistence

Stop the old panel, finish outstanding jobs and back up the **entire** private workspace before upgrading. On Linux x64 and ARM64 the first start imports the legacy verifier, public and alert switches, monitor target and history, latest job and per-project schedule, webhook, delivery and rollback markers into `$AEROS_HOME/panel.db`. Import finishes with a schema marker. Original files stay in place but no longer receive updates. For rollback restore the previous workspace with the old executable.

The Node database is unrelated. Service definitions, app directories, environment files, keys, Caddy configuration, logs, archives and fallback snapshots remain ordinary files. Keep the workspace private. For a consistent offline copy stop the panel and workers before copying it.

The separate Linux 386 edition uses a fresh workspace and the same initialization command. Its **Manage** form uses the matching action name and project directory. It runs work in a goroutine inside the process. Let jobs finish before shutting it down. OpenRC requires the XDG variables above. For host logs on OpenRC it reads `/var/log/<service>.log`. The monitor accepts only `http://127.0.0.1:PORT/path`.

## Live output and web terminal

In Projects, select a service and click **LIVE** on its newest page with **AUTO** off. The browser opens `/ws/logs/<service>`, displays the latest 100 lines as plain text and closes the connection when paused, hidden or navigating away. A visible tab reconnects when returning from the background. Logs produced while disconnected can fall outside that window. The panel accepts up to 12 concurrent streams in total. Each connection closes after at most 15 minutes. Click **RECONNECT** to resume.

The optional terminal gives **full shell access as the panel account**. Use only on a trusted local machine. Leave it off on shared systems. Install `tmux` and `timeout`, then start the operator with `AEROS_TERMINAL=1 "$AEROS_BIN"`. In Operations, expand **Web terminal** and enter the admin password again. The panel checks the HTTP origin, the existing session and a separate per-terminal key held in page memory. Each new shell replaces the previous one.

The bundled xterm client connects to `/ws/terminal`. A private tmux PTY runs `/bin/sh` and receives keyboard input and resize events. Try `vi notes.txt`, press `i`, type a line, press Escape, type `:wq` and press Enter. Check it with `cat notes.txt`. **Ctrl+C** interrupts the foreground command. Avoid entering secrets. Close the terminal explicitly when finished. Signing out or signing back in closes the session. The shell has a 15 minute timeout even if the browser disconnects. Background processes started from the shell may outlive it.

## Try an app

In another terminal with the same AEROS_HOME, prepare a directory.

```sh
mkdir -p "$AEROS_HOME/apps/site/public"
printf '%s\n' 'version one' > "$AEROS_HOME/apps/site/public/index.html"
```

Open **Operations**, enter `site`, choose Static, preview and register. Start the service and check `http://127.0.0.1:8000/` from Monitor. Open Projects for recent logs and Operations for backups. Stop and remove the service when finished. Removal preserves the app, archives, logs, keys and environment files. Review them before reusing a name.

- Available entry points are `server.py`, `server.js`, `server.jar`, a native executable named `server` or the static directory `public/`. The static template binds loopback port 8000. Other apps choose their own bind address. Check the preview against your interpreter paths.
- Start, stop, restart, enable and disable target only the generated `ab-<name>` user unit. Enable adds it to the default user target or runlevel. Boot activation depends on the host running that user manager with the same environment.
- Replace the environment with one `KEY=value` per line. Only `PORT`, `NODE_ENV` and `APP_*` are accepted. Values allow ASCII letters, digits and `_./:-`. Restart to apply. Never put secrets in project logs.
- For Git, pre-clone a trusted repository into `apps/<name>`. Deploy requires a clean checkout, fetches origin/main and detaches at that commit. An optional executable `units/<name>.build` receives the absolute app directory as its one argument. Keep generated files ignored by Git. Rollback swaps with the preceding revision. A failed build or restart attempts to restore the old revision and restart. A successful restart is not an application health check.
- In Blood, manual archives, deploys, rollbacks and signed pushes start a separate copy of the installed executable via `/bin/sh` and `setsid`. Keep the installed file in place. Only one job runs at a time per workspace. Other mutations can return 409 during a job. Read the latest status in Operations or authenticated `GET /api/job`. Git output stays off the HTTP response. A crashed worker is reported as interrupted. Inspect the checkout and running service before retrying. A scheduled backup can also encounter the workspace lock.
- For a push hook, generate a private per-project key with `openssl rand -hex 32 > "$AEROS_HOME/units/site.key"` under umask 077. Enable the hook in Operations. POST a JSON push with `ref` equal to `refs/heads/main` and `after` equal to the remote commit to `/hooks/site`. Use the trimmed file contents as the HMAC-SHA256 secret and the raw request body as input. Send the hex digest prefixed with `sha256=` in `X-Hub-Signature-256`. HTTP 202 means accepted. Check the job status for completion. The last successful delivery is remembered. Payload limit 64 KiB. Only local callers can reach the listener.
- **Archive now** queues tar on the app directory, including .git, into `archives/`. Keep private archives off the web and manage retention separately. For daily backups enable each project and schedule `AEROS_DAILY=1 /absolute/path/aeros-linux-x64` once a day from cron with the same environment. The cron command waits for the archives and exits with their result. Archives omit the separate units directory and are not database-consistent snapshots.
- Caddy requires a running instance, the `caddy` CLI and a private `$AEROS_HOME/Caddyfile` containing `import domains/*.caddy`. Apply validates and reloads the file. The old snippet is restored if the command fails. Review your DNS, listeners and Caddy admin endpoint first. Only proxy trusted apps. Never proxy the panel.
- Public status is opt-in at `/api/status` on loopback. It exposes managed service names and states. Failure notifications cover failed project actions and scheduled backups. Configure an HTTPS destination in `alert.curl` using curl config syntax and test it before enabling. This does not watch for crashes in the background.
- Monitor records the last 20 UI checks across all targets. Save the default URL in Operations. An app can consume `fallback/override.json` (forced, updatedAt in Unix ms, reason) and write `fallback/catalog.json`. An optional `units/snapshot` executable receives the fallback directory when Refresh snapshot is clicked. The app must implement fallback behavior itself.

## Reproduce the integration test

On Alpine with OpenRC user support or Ubuntu with a working systemd user bus, Python 3, Git, tar, curl and OpenSSL, run `python3 tools/smoke.py ./dist/aeros-linux-x64` as an unprivileged user. With tmux, timeout and vi installed it also saves an edited file over the terminal WebSocket and rejects missing or foreign origins. It uses a temporary private root and loopback ports 17083 through 17088. It runs an isolated Caddy configuration if the CLI is on PATH. No production account, webhook or project is needed. For browser coverage, install Chrome and Python Playwright, set `AEROS_BROWSER_TEST=1` and run the same smoke test with tmux available. The Ubuntu workflow runs this against the downloaded binary after verifying its digest.
