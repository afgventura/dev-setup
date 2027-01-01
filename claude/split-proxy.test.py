#!/usr/bin/env python3
import http.client
import importlib.util
import json
import os
import threading
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    "split_proxy", os.path.join(os.path.dirname(os.path.abspath(__file__)), "split-proxy.py")
)
sp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sp)

CREDS = [("login", "A"), ("key-b", "B")]


class FakeResponse:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def getheaders(self):
        return [("Content-Type", "application/json")]

    def read1(self, _n):
        body, self.body = self.body, b""
        return body


class RotationTest(unittest.TestCase):
    def setUp(self):
        self.rot = sp.rotation = sp.Rotation()
        patcher = mock.patch.object(sp, "go_credentials", lambda: list(CREDS))
        patcher.start()
        self.addCleanup(patcher.stop)

    def names(self):
        return [n for n, _ in self.rot.order()]

    def test_stays_on_first_below_limit(self):
        self.rot.percent = {"login": 89, "key-b": 0}
        self.assertEqual(self.names(), ["login", "key-b"])

    def test_switches_at_limit_and_returns_after_reset(self):
        self.rot.percent = {"login": 90, "key-b": 0}
        self.assertEqual(self.names()[0], "key-b")
        self.rot.percent["login"] = 0
        self.assertEqual(self.names()[0], "login")

    def test_all_over_limit_uses_least_used(self):
        self.rot.percent = {"login": 98, "key-b": 93}
        self.assertEqual(self.names()[0], "key-b")

    def test_failed_usage_read_keeps_last_value(self):
        self.rot.percent = {"login": 95}
        with mock.patch.object(sp, "fetch_usage", side_effect=RuntimeError("down")):
            self.rot.refresh()
        self.assertEqual(self.rot.percent, {"login": 95})

    def run_request(self, statuses, model="muse-ember-1.1"):
        sent = []

        class FakeConnection:
            def __init__(self, host, *_a, **_k):
                self.host = host

            def request(self, _method, _path, body=None, headers=None):
                self.token = headers.get("Authorization", "")
                sent.append((self.host, self.token))

            def getresponse(self):
                return FakeResponse(statuses[self.token], self.token.encode())

            def close(self):
                pass

        server = sp.Server(("127.0.0.1", 0), sp.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            with mock.patch.object(sp.http.client, "HTTPSConnection", FakeConnection):
                client.request(
                    "POST", "/v1/messages", json.dumps({"model": model}), {"Authorization": "Bearer user"}
                )
                resp = client.getresponse()
                return resp.status, resp.read(), sent
        finally:
            client.close()
            server.shutdown()
            server.server_close()

    def test_429_retries_on_next_credential(self):
        status, body, sent = self.run_request({"Bearer A": 429, "Bearer B": 200})
        self.assertEqual((status, body), (200, b"Bearer B"))
        self.assertEqual(len(sent), 2)
        self.assertEqual(self.names()[0], "key-b")

    def test_all_429_passes_last_error_through(self):
        status, body, _ = self.run_request({"Bearer A": 429, "Bearer B": 429})
        self.assertEqual((status, body), (429, b"Bearer B"))

    def test_anthropic_keeps_its_own_auth_and_never_retries(self):
        status, _, sent = self.run_request({"Bearer user": 429}, model="claude-opus-5-6")
        self.assertEqual(status, 429)
        self.assertEqual(sent, [(sp.ANTHROPIC_HOST, "Bearer user")])


if __name__ == "__main__":
    unittest.main()
