package main

import (
	"context"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"regexp"
	"strings"
	"time"
)

func exists(path string) bool { _, err := os.Stat(path); return err == nil }

var systemd = exists("/run/systemd/system")
var namePattern = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$`)

func valid(n string) bool {
	base := strings.TrimSuffix(strings.ToLower(n), ".service")
	return namePattern.MatchString(n) && !strings.Contains(n, "..") && !strings.HasPrefix(base, "systemd-") && !strings.Contains(" aeros-panel ssh sshd systemd tailscaled cloudflared docker ufw cron dbus ", " "+base+" ")
}
func project(n string) bool {
	return valid(n) && len(n) <= 48 && n == strings.ToLower(n) && !strings.HasSuffix(n, ".service")
}
func unit(n string) string {
	if systemd {
		return root + "/units/ab-" + n + ".service"
	}
	return root + "/config/rc/init.d/ab-" + n
}
func managed(n string) bool { return root != "" && project(n) && exists(unit(n)) }
func allowed(service string) bool {
	if n, ok := strings.CutPrefix(service, "ab-"); ok && managed(n) {
		return true
	}
	for _, s := range strings.Split(os.Getenv("AEROS_SERVICES"), ",") {
		if valid(s) && s == service {
			return true
		}
	}
	return false
}
func logArgs(s string, follow bool) (string, []string) {
	file := "/var/log/" + s + ".log"
	if n, ok := strings.CutPrefix(s, "ab-"); ok && managed(n) {
		file = root + "/units/" + n + ".log"
	} else if systemd {
		args := []string{"--no-pager", "-n", "100", "-u", s}
		if follow {
			args = append(args, "-f")
		}
		return "journalctl", args
	}
	args := []string{"-n", "100"}
	if follow {
		args = append(args, "-F")
	}
	return "tail", append(args, file)
}
func run(name string, args ...string) (string, bool) {
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()
	out, err := exec.CommandContext(ctx, name, args...).Output()
	return strings.TrimSpace(string(out)), err == nil
}
func ok(name string, args ...string) bool { _, success := run(name, args...); return success }
func control(n, action string) bool {
	if systemd {
		return ok("systemctl", "--user", action, "ab-"+n+".service") && (action != "disable" || ok("systemctl", "--user", "link", unit(n)))
	}
	if action == "enable" || action == "disable" {
		op := "add"
		if action == "disable" {
			op = "del"
		}
		return ok("rc-update", "--user", op, "ab-"+n, "default")
	}
	return ok("rc-service", "--user", "ab-"+n, action)
}
func template(n, kind string) string {
	dir := root + "/apps/" + n
	base := root + "/units/" + n
	commands := map[string][2]string{"python": {"/usr/bin/python3", "-u server.py"}, "node": {"/usr/bin/node", "server.js"}, "java": {"/usr/bin/java", "-jar server.jar"}, "native": {dir + "/server", ""}, "static": {"/usr/bin/python3", "-m http.server 8000 --bind 127.0.0.1 --directory public"}}
	cmd, found := commands[kind]
	if !found {
		return ""
	}
	if systemd {
		return fmt.Sprintf("[Unit]\nDescription=Aeros %s\n[Service]\nWorkingDirectory=%s\nEnvironmentFile=-%s.env\nExecStart=%s %s\nRestart=on-failure\nStandardOutput=append:%s.log\nStandardError=inherit\n[Install]\nWantedBy=default.target\n", n, dir, base, cmd[0], cmd[1], base)
	}
	return fmt.Sprintf(`#!/sbin/openrc-run
if [ -f %[1]s.env ]; then
 set -a
 . %[1]s.env
 set +a
fi
directory=%[2]s
command=%[3]s
command_args="%[4]s"
command_background=yes
pidfile=%[5]s/runtime/ab-%[6]s.pid
output_log=%[1]s.log
error_log=%[1]s.log
`, base, dir, cmd[0], cmd[1], root, n)
}
func create(n, kind string) bool {
	text := template(n, kind)
	info, err := os.Lstat(root + "/apps/" + n)
	if err != nil || !info.IsDir() || text == "" || managed(n) {
		return false
	}
	if !systemd && (os.Getenv("XDG_CONFIG_HOME") != root+"/config" || os.Getenv("XDG_RUNTIME_DIR") != root+"/runtime") {
		return false
	}
	file, err := os.OpenFile(unit(n), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0700)
	if err != nil {
		return false
	}
	_, err = file.WriteString(text)
	if file.Close() != nil || err != nil || (systemd && (!ok("systemctl", "--user", "link", unit(n)) || !ok("systemctl", "--user", "daemon-reload"))) {
		os.Remove(unit(n))
		return false
	}
	return true
}
func atomic(path, value string) bool {
	f, err := os.CreateTemp(root+"/runtime", "state")
	if err != nil {
		return false
	}
	defer os.Remove(f.Name())
	_, err = f.WriteString(value)
	return f.Close() == nil && err == nil && os.Rename(f.Name(), path) == nil
}

var envPattern = regexp.MustCompile(`^(APP_[a-zA-Z0-9_]*|PORT|NODE_ENV)=[a-zA-Z0-9_./:-]*$`)

func apply(n, action, value, port string) bool {
	base := "units/" + n
	switch action {
	case "publish":
		return save("public", "on")
	case "private", "unpublish":
		return save("public", "off")
	case "alerts":
		return save("alerts", "on")
	case "mute":
		return save("alerts", "off")
	case "test-alert":
		return alert(n, "test")
	case "force", "auto":
		return atomic(root+"/fallback/override.json", fmt.Sprintf(`{"forced":%t}`, action == "force"))
	case "snapshot":
		return ok(root+"/units/snapshot", root+"/fallback")
	case "monitor":
		return validURL(value) && save("monitor", value)
	case "create":
		return create(n, value)
	}
	if !managed(n) {
		return false
	}
	switch action {
	case "start", "stop", "restart", "enable", "disable":
		return control(n, action)
	case "env":
		if len(value) > 3000 {
			return false
		}
		for _, line := range strings.Split(strings.ReplaceAll(value, "\r\n", "\n"), "\n") {
			if line != "" && !envPattern.MatchString(line) {
				return false
			}
		}
		return atomic(root+"/"+base+".env", strings.ReplaceAll(value, "\r\n", "\n"))
	case "remove":
		if value != n || exists(root+"/domains/"+n+".caddy") || !control(n, "stop") {
			return false
		}
		if !save(base+".daily", "off") || !save(base+".hook", "off") {
			return false
		}
		if systemd && !ok("systemctl", "--user", "disable", "ab-"+n+".service") {
			return false
		}
		if !systemd && exists(root+"/config/rc/runlevels/default/ab-"+n) && !control(n, "disable") {
			return false
		}
		return os.Remove(unit(n)) == nil && (!systemd || ok("systemctl", "--user", "daemon-reload"))
	case "daily", "pause", "hook", "unhook":
		if action == "hook" {
			secret, err := os.ReadFile(root + "/" + base + ".key")
			if err != nil || len(strings.TrimSpace(string(secret))) < 32 {
				return false
			}
		}
		flag := "on"
		if action == "pause" || action == "unhook" {
			flag = "off"
		}
		suffix := ".hook"
		if action == "daily" || action == "pause" {
			suffix = ".daily"
		}
		return save(base+suffix, flag)
	case "domain", "unlink":
		return domain(n, value, port, action == "unlink")
	case "backup", "deploy", "rollback":
		return launch(n, action, "")
	}
	return false
}
func manage(w http.ResponseWriter, r *http.Request) {
	f := r.PostForm
	n, a, v := f.Get("name"), f.Get("action"), f.Get("value")
	if !project(n) {
		w.WriteHeader(400)
		return
	}
	if a == "preview" {
		w.Header().Set("Content-Type", "text/plain")
		fmt.Fprint(w, template(n, v))
		return
	}
	if !jobs.TryLock() {
		w.WriteHeader(409)
		return
	}
	success := apply(n, a, v, f.Get("port"))
	if !success || (a != "backup" && a != "deploy" && a != "rollback") {
		jobs.Unlock()
	}
	if !success {
		if state("alerts") == "on" {
			alert(n, "operation-failed")
		}
		w.WriteHeader(409)
		return
	}
	http.Redirect(w, r, "/manage", 303)
}
