#!/usr/bin/env python3
import http.client
import os
import json
import sqlite3
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = 8799
EMBER_PREFIX = "muse-ember"
GO_HOST = "opencode.ai"
GO_PREFIX = "/inference/go/anthropic"
GO_USAGE_PATH = "/zen/go/v1/usage"
# Extra Go API keys, one per line, used in order after the opencode login. Never commit this file.
GO_KEYS_FILE = os.path.expanduser("~/.config/opencode-go/keys")
SWITCH_PERCENT = 90
USAGE_POLL_SECONDS = 60
REJECT_COOLDOWN_SECONDS = 60
FAILOVER_STATUSES = (401, 402, 429)
ANTHROPIC_HOST = "api.anthropic.com"


def go_token():
    con = sqlite3.connect(
        "file:" + os.path.expanduser("~/.local/share/opencode/opencode.db") + "?mode=ro", uri=True, timeout=5
    )
    row = con.execute(
        "select value from credential where integration_id='opencode' and active=1 order by time_updated desc limit 1"
    ).fetchone()
    return json.loads(row[0])["access"]


def go_credentials():
    """Ordered (name, token) pairs: the opencode login first, then the keys file."""
    creds = []
    error = None
    try:
        creds.append(("login", go_token()))
    except Exception as e:
        error = e
    try:
        with open(GO_KEYS_FILE) as f:
            keys = [line.strip() for line in f]
    except FileNotFoundError:
        keys = []
    for key in keys:
        if key and not key.startswith("#"):
            creds.append(("key-" + key[6:14], key))
    if not creds:
        raise error or RuntimeError("no opencode go credential")
    return creds


def fetch_usage(token):
    """Highest used percent across the rolling, weekly and monthly windows."""
    conn = http.client.HTTPSConnection(GO_HOST, 443, timeout=15)
    try:
        conn.request("GET", GO_USAGE_PATH, headers={"Authorization": "Bearer " + token})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise RuntimeError("usage status %s" % resp.status)
        return max(w["percent"] for w in json.loads(data)["usage"].values())
    finally:
        conn.close()


class Rotation:
    def __init__(self):
        self.lock = threading.Lock()
        self.percent = {}
        self.rejected_until = {}
        self.current = None

    def refresh(self):
        for name, token in go_credentials():
            try:
                used = fetch_usage(token)
            except Exception as e:
                print("go usage %s failed: %s" % (name, e), flush=True)
                continue
            with self.lock:
                self.percent[name] = used

    def reject(self, name):
        with self.lock:
            self.rejected_until[name] = time.monotonic() + REJECT_COOLDOWN_SECONDS

    def order(self):
        """Credentials to try: under the switch limit in listed order, then least used."""
        creds = go_credentials()
        now = time.monotonic()
        with self.lock:

            def rank(cred):
                used = self.percent.get(cred[0], 0)
                rejected = self.rejected_until.get(cred[0], 0) > now
                return (rejected, used if used >= SWITCH_PERCENT else 0)

            creds.sort(key=rank)
            name = creds[0][0]
            if name != self.current:
                print("go credential: %s -> %s usage=%s" % (self.current, name, self.percent), flush=True)
                self.current = name
        return creds

    def poll_forever(self):
        while True:
            try:
                self.refresh()
            except Exception as e:
                print("go usage poll failed: %s" % e, flush=True)
            time.sleep(USAGE_POLL_SECONDS)


rotation = Rotation()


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
            if is_ember and lk in ("authorization", "x-api-key"):
                continue
            headers[k] = v
        headers["Host"] = host
        creds = [(None, None)]
        if is_ember:
            try:
                creds = rotation.order()
            except Exception as e:
                self._send_simple(502, ("proxy error: token: %s" % e).encode())
                return
            headers["anthropic-version"] = "2023-06-01"
            sess = self.headers.get("x-claude-code-session-id") or str(uuid.uuid4())
            headers["x-opencode-session"] = sess
        for i, (name, token) in enumerate(creds):
            if token:
                headers["Authorization"] = "Bearer " + token
            conn = http.client.HTTPSConnection(host, 443, timeout=900)
            try:
                conn.request(self.command, path, body=body or None, headers=headers)
                resp = conn.getresponse()
            except Exception as e:
                conn.close()
                self._send_simple(502, ("proxy error: %s" % e).encode())
                return
            route = "go credential=%s" % name if is_ember else "anthropic"
            print("route=%s model=%s status=%s" % (route, model, resp.status), flush=True)
            if not is_ember or resp.status not in FAILOVER_STATUSES:
                break
            rotation.reject(name)
            if i + 1 < len(creds):
                conn.close()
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


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128


if __name__ == "__main__":
    server = Server((HOST, PORT), Handler)
    threading.Thread(target=rotation.poll_forever, daemon=True).start()
    print("split-proxy listening on %s:%d" % (HOST, PORT), flush=True)
    server.serve_forever()
