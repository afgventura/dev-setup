#!/usr/bin/env python3
import http.client
import os
import json
import sqlite3
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = 8799
EMBER_PREFIX = "muse-ember"
GO_HOST = "opencode.ai"
GO_PREFIX = "/inference/go/anthropic"
ANTHROPIC_HOST = "api.anthropic.com"


def go_token():
    con = sqlite3.connect(
        "file:" + os.path.expanduser("~/.local/share/opencode/opencode.db") + "?mode=ro", uri=True
    )
    row = con.execute(
        "select value from credential where integration_id='opencode' and active=1 order by time_updated desc limit 1"
    ).fetchone()
    return json.loads(row[0])["access"]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print("%s %s" % (self.command, self.path), flush=True)

    def _send_simple(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)
        self.close_connection = True

    def do_HEAD(self):
        self._send_simple(200)

    def do_GET(self):
        if self.path.startswith("/api/hello"):
            self._send_simple(200)
            return
        self._proxy(b"")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self._body = body
        self._proxy(body)

    def _proxy(self, body):
        model = ""
        if body:
            try:
                model = str(json.loads(body).get("model") or "")
            except Exception:
                model = ""
        is_ember = model.startswith(EMBER_PREFIX)
        if is_ember:
            host, prefix = GO_HOST, GO_PREFIX
        else:
            host, prefix = ANTHROPIC_HOST, ""
        path = prefix + self.path
        headers = {}
        for k, v in self.headers.items():
            lk = k.lower()
            if lk in ("host", "content-length", "connection"):
                continue
            if is_ember and lk == "anthropic-beta":
                continue
            if is_ember and lk == "authorization":
                continue
            headers[k] = v
        headers["Host"] = host
        if is_ember:
            headers["Authorization"] = "Bearer " + go_token()
            headers["anthropic-version"] = "2023-06-01"
            sess = self.headers.get("x-claude-code-session-id") or str(uuid.uuid4())
            headers["x-opencode-session"] = sess
        conn = http.client.HTTPSConnection(host, 443, timeout=900)
        try:
            conn.request(self.command, path, body=body or None, headers=headers)
            resp = conn.getresponse()
        except Exception as e:
            self._send_simple(502, ("proxy error: %s" % e).encode())
            return
        print("route=%s model=%s status=%s" % ("go" if is_ember else "anthropic", model, resp.status), flush=True)
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            lk = k.lower()
            if lk in ("transfer-encoding", "connection", "content-length"):
                continue
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = resp.read1(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            conn.close()


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print("split-proxy listening on %s:%d" % (HOST, PORT), flush=True)
    server.serve_forever()
