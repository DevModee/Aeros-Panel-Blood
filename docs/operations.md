# Run a private operator panel

Run as a dedicated unprivileged Linux user with a working user service manager. The panel, the code you deploy and optional build scripts share that account. Only use trusted apps and repositories. A project can read the account's other files. Keep the listener private and use a dedicated browser profile or SSH tunnel on a trusted computer. Cookies on loopback can also reach other ports on that host.

## First run

Use a new absolute path with simple ASCII characters. The Blood binary creates the private directories and password verifier. Python is only needed for the test tools, benchmarks and Python-based app templates.

```sh
umask 077
export AEROS_HOME="$HOME/aeros-data"
./dist/aeros-linux-x64 init

# OpenRC only. Keep the normal login environment for systemd --user.
export XDG_CONFIG_HOME="$AEROS_HOME/config"
export XDG_RUNTIME_DIR="$AEROS_HOME/runtime"

export AEROS_SERVICES=nginx,postgresql
./dist/aeros-linux-x64
```

Sign in as `admin` at `http://127.0.0.1:7080/`. The verifier uses scrypt with N=16384, r=8, p=1. Five login attempts per minute. One active HttpOnly SameSite=Strict session, expiring after eight hours, logout, a new login or a restart. Do not run this on a shared or untrusted loopback network.

Without `AEROS_HOME` the original unauthenticated read-only mode is selected. Do not drop the variable when restarting. A configured but invalid directory prevents startup. Use the same environment for scheduled jobs. No system unit or crontab is modified by setup.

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
- For a push hook, generate a private per-project key with `openssl rand -hex 32 > "$AEROS_HOME/units/site.key"` under umask 077. Enable the hook in Operations. POST a JSON push with `ref` equal to `refs/heads/main` and `after` equal to the remote commit to `/hooks/site`. Use the trimmed file contents as the HMAC-SHA256 secret and the raw request body as input. Send the hex digest prefixed with `sha256=` in `X-Hub-Signature-256`. The last successful delivery is remembered. Payload limit 64 KiB. Only local callers can reach the listener.
- Archive now calls tar on the app directory, including .git, into `archives/`. Keep private archives off the web and manage retention separately. For daily backups enable each project and schedule `AEROS_DAILY=1 /absolute/path/aeros-linux-x64` once a day from cron with the same environment. This command runs once and exits. Archives omit the separate units directory and are not database-consistent snapshots.
- Caddy requires a running instance, the `caddy` CLI and a private `$AEROS_HOME/Caddyfile` containing `import domains/*.caddy`. Apply validates and reloads the file. The old snippet is restored if the command fails. Review your DNS, listeners and Caddy admin endpoint first. Only proxy trusted apps. Never proxy the panel.
- Public status is opt-in at `/api/status` on loopback. It exposes managed service names and states. Failure notifications cover failed project actions and scheduled backups. Configure an HTTPS destination in `alert.curl` using curl config syntax and test it before enabling. This does not watch for crashes in the background.
- Monitor records the last 20 UI checks across all targets. Save the default URL in Operations. An app can consume `fallback/override.json` (forced, updatedAt in Unix ms, reason) and write `fallback/catalog.json`. An optional `units/snapshot` executable receives the fallback directory when Refresh snapshot is clicked. The app must implement fallback behavior itself.

## Reproduce the integration test

On Alpine with OpenRC user support or Ubuntu with a working systemd user bus, Python 3, Git, tar, curl and OpenSSL, run `python3 tools/smoke.py ./dist/aeros-linux-x64` as an unprivileged user. It uses a temporary private root and loopback ports 17083 through 17088. It runs an isolated Caddy configuration if the CLI is on PATH. No production account, webhook or project is needed.
