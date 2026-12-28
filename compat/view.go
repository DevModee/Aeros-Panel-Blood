package main

import (
	"encoding/json"
	"fmt"
	"html"
	"io"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const header = `<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>AerosPanel · Linux x86</title>
<style>
*{box-sizing:border-box}body{font:16px/1.5 system-ui;background:#101011;color:#eee;max-width:980px;margin:auto;padding:24px}a,summary{color:#ff8274}header,nav,form{display:flex;flex-wrap:wrap;align-items:center;gap:12px}header{justify-content:space-between}input,select,button,textarea{color:inherit;background:#242426;font:inherit;border:1px solid #444;padding:6px 12px;border-radius:5px}button,summary{cursor:pointer}button:hover{border-color:#ff8274}section,details,pre{margin:16px 0;padding:16px;background:#1c1c1e;border:1px solid #333;border-radius:8px}pre{overflow:auto;max-height:350px;white-space:pre-wrap;overflow-wrap:anywhere}#screen{height:55vh;width:100%;margin-bottom:16px}#console{background:#080808}small{color:#aaa}h2{font-size:1.1rem}
</style><script defer src=/live.js></script><header><strong>AerosPanel <small>Linux x86 · Go compatibility edition</small></strong>`
const login = `</header><h2>Operator login</h2><form method=post action=/login><input required name=username placeholder=Username autocomplete=username><input required type=password name=password placeholder=Password autocomplete=current-password><button>Sign in</button></form>`

func projects() []string {
	var list []string
	if root != "" {
		entries, _ := os.ReadDir(root + "/apps")
		for _, e := range entries {
			if e.IsDir() && managed(e.Name()) {
				list = append(list, e.Name())
			}
		}
	}
	return list
}
func serviceState(service string, user bool) string {
	if systemd {
		args := []string{"is-active", service}
		if user {
			args = append([]string{"--user"}, args...)
		}
		v, _ := run("systemctl", args...)
		return v
	}
	args := []string{service, "status"}
	if user {
		args = append([]string{"--user"}, args...)
	}
	if ok("rc-service", args...) {
		return "active"
	}
	return "inactive or unavailable"
}
func public(w http.ResponseWriter) {
	if state("public") != "on" {
		w.WriteHeader(404)
		return
	}
	rows := []map[string]string{}
	for _, n := range projects() {
		rows = append(rows, map[string]string{"name": n, "state": serviceState("ab-"+n, true)})
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(rows)
}
func sensors() string {
	var out []string
	load, _ := os.ReadFile("/proc/loadavg")
	out = append(out, "Load  "+strings.TrimSpace(string(load)))
	mem, _ := os.ReadFile("/proc/meminfo")
	for _, line := range strings.Split(string(mem), "\n") {
		if strings.HasPrefix(line, "MemTotal:") || strings.HasPrefix(line, "MemAvailable:") {
			out = append(out, line)
		}
	}
	var stat syscall.Statfs_t
	if syscall.Statfs("/", &stat) == nil {
		out = append(out, fmt.Sprintf("Disk available  %d MiB", uint64(stat.Bavail)*uint64(stat.Bsize)>>20))
	}
	if b, err := os.ReadFile("/sys/class/thermal/thermal_zone0/temp"); err == nil {
		if t, e := strconv.Atoi(strings.TrimSpace(string(b))); e == nil {
			out = append(out, fmt.Sprintf("Thermal zone 0  %.1f °C", float64(t)/1000))
		}
	}
	return strings.Join(out, "\n")
}
func validURL(v string) bool {
	u, e := url.Parse(v)
	if e != nil || u.Scheme != "http" || u.Hostname() != "127.0.0.1" || u.User != nil || u.Fragment != "" || len(v) > 512 {
		return false
	}
	port, err := strconv.ParseUint(u.Port(), 10, 16)
	return err == nil && port > 0 && u.Host == fmt.Sprint("127.0.0.1:", port) && u.Host != host
}
func monitor(w http.ResponseWriter) {
	fmt.Fprint(w, header, "</header><a href=/>Dashboard</a><h2>Recent checks</h2>")
	target := state("monitor")
	if !validURL(target) {
		fmt.Fprint(w, "Configure a local HTTP endpoint in Manage.")
		return
	}
	c := http.Client{Transport: &http.Transport{DisableKeepAlives: true}, Timeout: 3 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	start := time.Now()
	res, err := c.Get(target)
	msg := "UNAVAILABLE"
	if err == nil {
		res.Body.Close()
		if res.StatusCode/100 == 2 {
			msg = "HEALTHY"
		}
		msg += fmt.Sprintf(" · HTTP %d", res.StatusCode)
	}
	sample := fmt.Sprintf("%s  %s  %d ms", start.UTC().Format(time.RFC3339), msg, time.Since(start).Milliseconds())
	lines := strings.Split(strings.TrimSpace(sample+"\n"+state("compat.samples")), "\n")
	samples := strings.Join(lines[:min(20, len(lines))], "\n")
	save("compat.samples", samples)
	fmt.Fprint(w, "<pre>", html.EscapeString(samples), "</pre>")
}
func logs(name string) string {
	cmd, args := logArgs(name, false)
	text, _ := run(cmd, args...)
	if len(text) > 524288 {
		text = text[len(text)-524288:]
	}
	return text
}
func dashboard(w http.ResponseWriter, r *http.Request) {
	fmt.Fprint(w, header)
	if root != "" {
		fmt.Fprint(w, `<nav><a href=/>Overview</a><a href=/manage>Manage</a><a href=/monitor>Monitor</a><form action=/logout method=post><button>Sign out</button></form></nav>`)
	}
	fmt.Fprint(w, "</header><h2>DASHBOARD</h2><pre>", html.EscapeString(sensors()), "</pre>")
	names := projects()
	var services []string
	for _, n := range names {
		services = append(services, "ab-"+n)
	}
	for _, s := range strings.Split(os.Getenv("AEROS_SERVICES"), ",") {
		if valid(s) {
			services = append(services, s)
		}
	}
	chosen := r.URL.Query().Get("service")
	fmt.Fprint(w, "<nav>")
	for i, s := range services {
		if chosen == "" {
			chosen = s
		}
		fmt.Fprintf(w, `<a href="/projects?service=%s">%s</a> %s `, s, s, html.EscapeString(serviceState(s, i < len(names))))
	}
	fmt.Fprint(w, "</nav>")
	if allowed(chosen) {
		text := logs(chosen)
		fmt.Fprintf(w, `<div class=out><h3>%s</h3><button hidden id=follow data-service="%s">LIVE</button> <span id=lines>%d</span> lines<pre>%s</pre></div>`, chosen, chosen, len(strings.Split(strings.TrimSpace(text), "\n")), html.EscapeString(text))
	}
	if root == "" {
		fmt.Fprint(w, "<p>Read only. Set AEROS_SERVICES to choose services.</p>")
		return
	}
	fmt.Fprint(w, `<section>Last task <strong id=job>`, html.EscapeString(status()), `</strong></section>`)
	if r.URL.Path != "/manage" {
		return
	}
	if terminal {
		shell, _ := assets.ReadFile("assets/shell.html")
		w.Write(shell)
	}
	fmt.Fprint(w, `<h2>Manage user services</h2><p>Use a directory in apps. For create, enter python, node, static, java or native. For remove, repeat the project name in Value.</p>
<form method=post action=/manage><input required name=name placeholder="Project name" list=projects><datalist id=projects>`)
	for _, n := range names {
		fmt.Fprintf(w, "<option>%s</option>", n)
	}
	fmt.Fprint(w, `</datalist><select name=action>`)
	for _, a := range strings.Fields("preview create start stop restart enable disable env backup daily pause deploy rollback hook unhook domain unlink monitor publish unpublish alerts mute test-alert snapshot force auto remove") {
		fmt.Fprintf(w, "<option>%s</option>", a)
	}
	io.WriteString(w, `</select><textarea name=value placeholder=Value></textarea><input name=port placeholder="Domain port"><button>Apply</button></form>`)
}
