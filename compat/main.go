// Linux x86 compatibility edition for CPUs without long mode.
package main

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"database/sql"
	"embed"
	"encoding/hex"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"golang.org/x/crypto/scrypt"
	"golang.org/x/term"
	_ "modernc.org/sqlite"
)

//go:embed assets/*
var assets embed.FS
var root, host string
var db *sql.DB
var terminal bool
var session struct {
	sync.Mutex
	token, key    string
	expiry, reset time.Time
	attempts      int
	ctx           context.Context
	cancel        context.CancelFunc
}

func random(n int) string {
	b := make([]byte, n)
	rand.Read(b)
	return hex.EncodeToString(b)
}
func digest(pass, salt string) string {
	k, err := scrypt.Key([]byte(pass), []byte(salt), 1<<14, 8, 1, 64)
	if err != nil {
		panic(err)
	}
	return hex.EncodeToString(k)
}
func equal(a, b string) bool { return a != "" && subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1 }

func state(key string) string {
	var val string
	if db != nil {
		db.QueryRow("SELECT value FROM state WHERE key=?", key).Scan(&val)
	}
	return strings.TrimSpace(val)
}
func save(k, v string) bool {
	_, err := db.Exec("INSERT OR REPLACE INTO state(key,value) VALUES(?,?)", k, v)
	return err == nil
}

func setup() {
	if os.Getuid() == 0 || !regexp.MustCompile(`^/[a-zA-Z0-9_./-]+$`).MatchString(root) || filepath.Clean(root) != root || strings.Contains(root, "..") {
		log.Fatal("Choose a private absolute AEROS_HOME as a non-root user")
	}
	initMode := len(os.Args) >= 2 && os.Args[1] == "init" && (len(os.Args) == 2 || (len(os.Args) == 3 && os.Args[2] == "--stdin"))
	var verifier string
	if initMode {
		var raw []byte
		var err error
		if len(os.Args) == 2 {
			fmt.Fprint(os.Stderr, "New admin password: ")
			raw, err = term.ReadPassword(0)
			if err != nil {
				log.Fatal("Use init --stdin for a pipe")
			}
			fmt.Fprint(os.Stderr, "\nRepeat password: ")
			confirm, e := term.ReadPassword(0)
			fmt.Fprintln(os.Stderr)
			if e != nil || !equal(string(raw), string(confirm)) {
				log.Fatal("Passwords differ")
			}
		} else {
			if term.IsTerminal(0) {
				log.Fatal("Use init on a terminal")
			}
			raw, err = io.ReadAll(io.LimitReader(os.Stdin, 514))
		}
		pass := strings.TrimSuffix(string(raw), "\n")
		if err != nil || len(pass) < 12 || len(pass) > 512 || strings.ContainsAny(pass, "\r\n") || os.Mkdir(root, 0700) != nil {
			log.Fatal("Use a new directory and a 12-512 byte password")
		}
		for _, dir := range strings.Fields("apps archives units config/rc/init.d config/rc/runlevels/default runtime domains fallback") {
			if os.MkdirAll(root+"/"+dir, 0700) != nil {
				log.Fatal("Cannot create workspace")
			}
		}
		salt := random(16)
		verifier = "admin:" + salt + ":" + digest(pass, salt) + "\n"
	} else if len(os.Args) != 1 {
		log.Fatal("Use init --stdin")
	}
	info, err := os.Lstat(root)
	if err != nil || !info.IsDir() || info.Mode().Perm()&0077 != 0 || info.Sys().(*syscall.Stat_t).Uid != uint32(os.Getuid()) {
		log.Fatal("Private workspace required")
	}
	if !initMode {
		file, e := os.Lstat(root + "/panel.db")
		if e != nil || !file.Mode().IsRegular() || file.Mode().Perm()&0077 != 0 {
			log.Fatal("Private SQLite database required")
		}
	}
	db, err = sql.Open("sqlite", root+"/panel.db?_pragma=trusted_schema(0)&_pragma=busy_timeout(3000)")
	if err != nil {
		log.Fatal("Cannot open database")
	}
	db.SetMaxOpenConns(1)
	if initMode {
		_, err = db.Exec("CREATE TABLE state(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
		if err != nil || !save("schema", "1") || !save("admin", verifier) {
			log.Fatal("Cannot initialize database")
		}
		os.Exit(0)
	}
	if state("schema") != "1" || state("admin") == "" {
		log.Fatal("Initialize with init --stdin first")
	}
	terminal = os.Getenv("AEROS_TERMINAL") == "1"
}

func validPassword(p string) bool {
	if time.Now().After(session.reset) {
		session.attempts = 0
		session.reset = time.Now().Add(time.Minute)
	}
	if session.attempts >= 5 || len(p) > 512 {
		return false
	}
	session.attempts++
	v := strings.Split(state("admin"), ":")
	if len(v) != 3 || v[0] != "admin" || !equal(v[2], digest(p, v[1])) {
		return false
	}
	session.attempts = 0
	return true
}

func reset() {
	if session.cancel != nil {
		session.cancel()
	}
	session.token = ""
	session.key = ""
	if terminal {
		tmux("kill-server")
	}
}

func serve(w http.ResponseWriter, r *http.Request) {
	path := r.URL.Path
	deny := func(code int) { http.Error(w, http.StatusText(code), code) }
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self' ws://"+host+"; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
	origin := r.Header.Get("Origin")
	post := r.Method == "POST"
	ws := strings.HasPrefix(path, "/ws/")
	if r.Host != host || (origin != "" && origin != "http://"+host) || ((ws || path == "/api/terminal") && origin == "") || r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		deny(403)
		return
	}
	if !post && r.Method != "GET" {
		deny(405)
		return
	}
	if post && root != "" && strings.HasPrefix(path, "/hooks/") {
		webhook(w, r)
		return
	}
	if post {
		r.Body = http.MaxBytesReader(w, r.Body, 8192)
		if r.ParseForm() != nil {
			deny(400)
			return
		}
	}
	if path == "/favicon.ico" {
		w.WriteHeader(204)
		return
	}
	if path == "/api/health" {
		fmt.Fprint(w, "ok")
		return
	}
	if path == "/api/status" {
		public(w)
		return
	}
	if path == "/xterm.js" || path == "/xterm.css" || path == "/live.js" {
		typ := "text/javascript"
		if path == "/xterm.css" {
			typ = "text/css"
		}
		if path != "/live.js" {
			w.Header().Set("Content-Encoding", "gzip")
		}
		w.Header().Set("Content-Type", typ)
		data, _ := assets.ReadFile("assets" + path)
		w.Write(data)
		return
	}
	session.Lock()
	defer session.Unlock()
	if post && root != "" && path == "/login" {
		if r.PostForm.Get("username") != "admin" || !validPassword(r.PostForm.Get("password")) {
			deny(403)
			return
		}
		reset()
		session.token = random(32)
		session.expiry = time.Now().Add(8 * time.Hour)
		session.ctx, session.cancel = context.WithDeadline(context.Background(), session.expiry)
		http.SetCookie(w, &http.Cookie{Name: "aeros", Value: session.token, Path: "/", HttpOnly: true, SameSite: http.SameSiteStrictMode, MaxAge: 28800})
		http.Redirect(w, r, "/", 303)
		return
	}
	if root != "" {
		c, err := r.Cookie("aeros")
		if err != nil || !equal(c.Value, session.token) || time.Now().After(session.expiry) {
			if path == "/" && !post {
				fmt.Fprint(w, header, login)
				return
			}
			deny(401)
			return
		}
	} else if post {
		deny(403)
		return
	}
	switch {
	case post && path == "/logout":
		reset()
		http.Redirect(w, r, "/", 303)
	case post && path == "/api/terminal" && terminal:
		shell(w, r)
	case post && path == "/manage":
		manage(w, r)
	case post:
		deny(404)
	case ws:
		stream(w, r)
	case path == "/monitor":
		monitor(w)
	case strings.HasPrefix(path, "/api/services/") && strings.HasSuffix(path, "/logs"):
		name := strings.TrimSuffix(strings.TrimPrefix(path, "/api/services/"), "/logs")
		if !allowed(name) {
			deny(404)
			return
		}
		w.Header().Set("Content-Type", "text/plain")
		fmt.Fprint(w, logs(name))
	case path == "/api/job":
		fmt.Fprint(w, status())
	case path == "/api/sensors":
		fmt.Fprint(w, sensors())
	case path == "/" || path == "/manage" || path == "/projects":
		dashboard(w, r)
	default:
		deny(404)
	}
}

func main() {
	syscall.Umask(0077)
	root = os.Getenv("AEROS_HOME")
	if root != "" {
		setup()
	} else if len(os.Args) > 1 {
		log.Fatal("Set AEROS_HOME before init")
	}
	port := os.Getenv("AEROS_PORT")
	if port == "" {
		port = "7080"
	}
	p, err := strconv.Atoi(port)
	if err != nil || p < 1024 || p > 65535 {
		log.Fatal("Invalid port")
	}
	host = "127.0.0.1:" + strconv.Itoa(p)
	if os.Getenv("AEROS_DAILY") == "1" {
		if root == "" || !jobs.TryLock() {
			os.Exit(1)
		}
		for _, n := range projects() {
			if state("units/"+n+".daily") == "on" && !archive(n) {
				os.Exit(1)
			}
		}
		return
	}
	session.ctx = context.Background()
	srv := http.Server{Addr: host, Handler: http.HandlerFunc(serve), ReadTimeout: 10 * time.Second, WriteTimeout: 100 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 16384}
	log.Fatal(srv.ListenAndServe())
}
