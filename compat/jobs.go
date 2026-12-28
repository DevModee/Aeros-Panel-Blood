package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

type workspaceLock struct {
	mu   sync.Mutex
	file *os.File
}

var jobs workspaceLock

func (l *workspaceLock) TryLock() bool {
	if !l.mu.TryLock() {
		return false
	}
	file, err := os.OpenFile(root+"/tasks", os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		l.mu.Unlock()
		return false
	}
	if syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) != nil {
		file.Close()
		l.mu.Unlock()
		return false
	}
	l.file = file
	return true
}
func (l *workspaceLock) Unlock() {
	l.file.Close()
	l.mu.Unlock()
}

var revision = regexp.MustCompile(`^[0-9a-f]{40}([0-9a-f]{24})?$`)

func status() string {
	fields := strings.Split(state("release"), ":")
	if len(fields) != 3 || !project(fields[0]) {
		return ""
	}
	if fields[2] == strconv.Itoa(os.Getpid()) {
		fields[2] = "running"
	} else if fields[2] != "failed" && fields[2] != "succeeded" {
		fields[2] = "interrupted"
	}
	return strings.Join(fields, " / ")
}
func archive(n string) bool {
	target := root + "/archives/" + n + "-" + strconv.FormatInt(time.Now().UnixNano(), 10) + ".tar.gz"
	tmp := target + ".partial"
	defer os.Remove(tmp)
	return ok("tar", "-czf", tmp, "-C", root+"/apps", n) && os.Rename(tmp, target) == nil
}

func deploy(n, action, expected string) bool {
	app := root + "/apps/" + n
	git := func(args ...string) (string, bool) { return run("git", append([]string{"-C", app}, args...)...) }
	if !exists(app + "/.git") {
		return false
	}
	dirty, clean := git("status", "--porcelain")
	if !clean || dirty != "" {
		return false
	}
	key := "units/" + n + ".previous"
	old, _ := git("rev-parse", "HEAD")
	previous := state(key)
	next := previous
	if action == "deploy" {
		if _, fetched := git("fetch", "--quiet", "origin", "refs/heads/main"); !fetched {
			return false
		}
		next, _ = git("rev-parse", "FETCH_HEAD")
	}
	if !revision.MatchString(next) || !revision.MatchString(old) || old == next || (expected != "" && expected != next) {
		return false
	}
	if _, changed := git("checkout", "--quiet", "--detach", next); !changed {
		return false
	}
	build := root + "/units/" + n + ".build"
	rebuild := func() bool { return !exists(build) || ok(build, app) }
	if rebuild() && save(key, old) && control(n, "restart") {
		return true
	}
	git("checkout", "--quiet", "--detach", old)
	save(key, previous)
	rebuild()
	control(n, "restart")
	return false
}

// The caller transfers the jobs lock to the worker on success.
func launch(n, action, expected string) bool {
	key := "units/" + n + ".delivery"
	if !managed(n) || (expected != "" && state(key) == expected) {
		return false
	}
	prefix := n + ":" + action + ":"
	if !save("release", prefix+strconv.Itoa(os.Getpid())) {
		return false
	}
	go func() {
		defer jobs.Unlock()
		var success bool
		if action == "backup" {
			success = archive(n)
		} else {
			success = deploy(n, action, expected)
		}
		if success {
			if expected != "" {
				save(key, expected)
			}
			save("release", prefix+"succeeded")
		} else {
			if state("alerts") == "on" {
				alert(n, "operation-failed")
			}
			save("release", prefix+"failed")
		}
	}()
	return true
}

func webhook(w http.ResponseWriter, r *http.Request) {
	n := strings.TrimPrefix(r.URL.Path, "/hooks/")
	if !managed(n) || state("units/"+n+".hook") != "on" {
		w.WriteHeader(403)
		return
	}
	raw, err := os.ReadFile(root + "/units/" + n + ".key")
	secret := strings.TrimSpace(string(raw))
	if err != nil || len(secret) < 32 {
		w.WriteHeader(403)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 65536))
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write(body)
	if err != nil || !equal("sha256="+hex.EncodeToString(mac.Sum(nil)), r.Header.Get("X-Hub-Signature-256")) {
		w.WriteHeader(403)
		return
	}
	var data struct {
		Ref, After string
		Repository struct{ Name string }
	}
	if json.Unmarshal(body, &data) != nil || data.Ref != "refs/heads/main" || data.Repository.Name != n || !revision.MatchString(data.After) {
		w.WriteHeader(400)
		return
	}
	if !jobs.TryLock() {
		w.WriteHeader(409)
		return
	}
	if !launch(n, "deploy", data.After) {
		jobs.Unlock()
		w.WriteHeader(409)
		return
	}
	w.WriteHeader(202)
}
func alert(n, event string) bool {
	return ok("curl", "-q", "--config", root+"/alert.curl", "--proto", "=https", "--max-time", "5", "--fail", "-H", "Content-Type: application/json", "--data", fmt.Sprintf(`{"event":"%s","service":"%s"}`, event, n))
}
func domain(n, value, port string, remove bool) bool {
	file := root + "/domains/" + n + ".caddy"
	old, err := os.ReadFile(file)
	if remove {
		if err != nil || os.Remove(file) != nil {
			return false
		}
	} else {
		p, e := strconv.ParseUint(port, 10, 16)
		if e != nil || p == 0 || fmt.Sprint("127.0.0.1:", p) == host || len(value) > 253 || !strings.Contains(value, ".") {
			return false
		}
		label := regexp.MustCompile(`^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$`)
		for _, s := range strings.Split(value, ".") {
			if !label.MatchString(s) {
				return false
			}
		}
		if !atomic(file, fmt.Sprintf("%s {\n  reverse_proxy 127.0.0.1:%d\n}\n", value, p)) {
			return false
		}
	}
	main := root + "/Caddyfile"
	if ok("caddy", "validate", "--config", main) && ok("caddy", "reload", "--config", main) {
		return true
	}
	if err == nil {
		atomic(file, string(old))
	} else {
		os.Remove(file)
	}
	return false
}
