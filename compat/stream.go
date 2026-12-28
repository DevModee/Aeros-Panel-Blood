package main

import (
	"context"
	"encoding/binary"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"syscall"
	"time"

	"github.com/creack/pty"
	"github.com/gorilla/websocket"
)

func muxArgs(args ...string) []string {
	return append([]string{"-f", "/dev/null", "-S", root + "/runtime/terminal.sock"}, args...)
}
func tmux(args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	out, err := exec.CommandContext(ctx, "tmux", muxArgs(args...)...).Output()
	return string(out), err
}
func shell(w http.ResponseWriter, r *http.Request) {
	action, value, key := r.PostForm.Get("action"), r.PostForm.Get("value"), r.Header.Get("X-Aeros-Terminal")
	if action == "open" && key == "open" && validPassword(value) {
		session.key = ""
		tmux("kill-server")
		_, err := tmux("new-session", "-d", "-s", "panel", "-c", root, "-x", "100", "-y", "28", "env", "HISTFILE=/dev/null", "timeout", "-k", "5", "900", "/bin/sh", "-i")
		if err != nil {
			w.WriteHeader(503)
			return
		}
		tmux("set-option", "-s", "escape-time", "20")
		session.key = random(32)
		fmt.Fprint(w, session.key)
		return
	}
	if !equal(session.key, key) {
		w.WriteHeader(403)
		return
	}
	var err error
	switch action {
	case "close":
		session.key = ""
		tmux("kill-server")
	case "interrupt":
		_, err = tmux("send-keys", "-t", "panel:", "C-c")
	case "read":
		var out string
		out, err = tmux("capture-pane", "-pt", "panel:", "-S", "-100")
		if err == nil {
			fmt.Fprint(w, out)
			return
		}
	case "line":
		if len(value) > 2048 || strings.IndexFunc(value, func(c rune) bool { return c < 32 || c == 127 }) >= 0 {
			w.WriteHeader(400)
			return
		}
		if value != "" {
			cmd := exec.Command("tmux", muxArgs("load-buffer", "-")...)
			cmd.Stdin = strings.NewReader(value)
			err = cmd.Run()
			if err == nil {
				_, err = tmux("paste-buffer", "-d", "-t", "panel:")
			}
		}
		if err == nil {
			_, err = tmux("send-keys", "-t", "panel:", "Enter")
		}
	default:
		w.WriteHeader(400)
		return
	}
	if err != nil {
		w.WriteHeader(410)
		return
	}
	w.WriteHeader(204)
}

var slots = make(chan struct{}, 12)

func stream(w http.ResponseWriter, r *http.Request) {
	term := r.URL.Path == "/ws/terminal"
	up := websocket.Upgrader{HandshakeTimeout: 5 * time.Second}
	var program string
	var args []string
	if term {
		protocols := websocket.Subprotocols(r)
		if !terminal || len(protocols) != 2 || protocols[0] != "aeros" || !equal(session.key, protocols[1]) {
			w.WriteHeader(403)
			return
		}
		up.Subprotocols = []string{"aeros"}
		program = "tmux"
		args = muxArgs("attach-session", "-t", "panel")
	} else {
		service, ok := strings.CutPrefix(r.URL.Path, "/ws/logs/")
		if !ok || !allowed(service) {
			w.WriteHeader(404)
			return
		}
		program, args = logArgs(service, true)
	}
	select {
	case slots <- struct{}{}:
	default:
		w.WriteHeader(503)
		return
	}
	ws, err := up.Upgrade(w, r, nil)
	if err != nil {
		<-slots
		return
	}
	ctx, cancel := context.WithTimeout(session.ctx, 15*time.Minute)
	go func() {
		defer func() { <-slots }()
		defer cancel()
		defer ws.Close()
		cmd := exec.CommandContext(ctx, program, args...)
		cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGKILL}
		var source io.ReadCloser
		var master *os.File
		var err error
		if term {
			cmd.Env = append(os.Environ(), "TERM=xterm-256color")
			master, err = pty.StartWithSize(cmd, &pty.Winsize{Rows: 28, Cols: 100})
			source = master
		} else {
			source, err = cmd.StdoutPipe()
			if err == nil {
				err = cmd.Start()
			}
		}
		if err != nil {
			return
		}
		defer func() { cancel(); source.Close(); cmd.Wait() }()
		ws.SetReadLimit(16384)
		go func() {
			defer cancel()
			for {
				kind, p, err := ws.ReadMessage()
				if err != nil || !term || kind != websocket.BinaryMessage || len(p) == 0 {
					return
				}
				if p[0] == 0 {
					if _, err = master.Write(p[1:]); err != nil {
						return
					}
				} else if p[0] == 1 && len(p) == 5 {
					cols, rows := binary.BigEndian.Uint16(p[1:]), binary.BigEndian.Uint16(p[3:])
					if cols >= 10 && cols <= 500 && rows >= 3 && rows <= 200 {
						pty.Setsize(master, &pty.Winsize{Rows: rows, Cols: cols})
					}
				} else {
					return
				}
			}
		}()
		buf := make([]byte, 8192)
		for {
			n, err := source.Read(buf)
			if n > 0 {
				ws.SetWriteDeadline(time.Now().Add(3 * time.Second))
				if ws.WriteMessage(websocket.BinaryMessage, buf[:n]) != nil {
					return
				}
			}
			if err != nil {
				return
			}
		}
	}()
}
