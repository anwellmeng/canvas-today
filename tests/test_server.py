import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from canvas_today import server
from canvas_today.config import load_config
from canvas_today.state import short_id

from .helpers import NOW, make_root

HW3_UID = "event-assignment-1001"  # Homework 3, due today in the fixture


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = make_root(Path(tmp.name))
        self.httpd = server.make_server(self.root, 0, clock=lambda cfg: NOW)
        self.port = self.httpd.server_address[1]
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.done_path = self.root / "data" / "done.json"

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        if body is not None and not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def mark(self, payload, token="default", **kw):
        token = self.httpd.token if token == "default" else token
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-Token"] = token
        resp, data = self.request("POST", "/mark", payload, headers, **kw)
        return resp, json.loads(data)

    def test_bound_to_loopback(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")

    def test_get_root_is_interactive_page(self):
        resp, data = self.request("GET", "/?x=1")
        page = data.decode()
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertIn("text/html", resp.getheader("Content-Type"))
        self.assertIn("Monday, November 9", page)  # fixed clock
        self.assertIn(f'data-id="{short_id(HW3_UID)}"', page)
        self.assertIn(f'<meta name="token" content="{self.httpd.token}">', page)
        self.assertEqual(resp.getheader("Access-Control-Allow-Origin"), None)

    def test_ping(self):
        resp, data = self.request("GET", "/ping", host=f"localhost:{self.port}")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data), {"app": "canvas-today", "root": str(self.root)})

    def test_unknown_path_is_404(self):
        self.assertEqual(self.request("GET", "/nope")[0].status, 404)
        self.assertEqual(self.request("POST", "/nope", "{}")[0].status, 404)

    def test_bad_host_is_403(self):
        for host in ("evil.example.com", f"evil.example.com:{self.port}", "127.0.0.1",
                     f"127.0.0.1:{self.port + 1}"):
            self.assertEqual(self.request("GET", "/ping", host=host)[0].status, 403, host)
            resp, _ = self.request("POST", "/mark", {"id": short_id(HW3_UID), "done": True},
                                   {"X-Token": self.httpd.token}, host=host)
            self.assertEqual(resp.status, 403, host)
        self.assertFalse(self.done_path.exists())

    def test_mark_and_undo_round_trip(self):
        sid = short_id(HW3_UID)
        resp, body = self.mark({"id": sid, "done": True})
        self.assertEqual(resp.status, 200)
        self.assertEqual(body["title"], "Homework 3")
        self.assertIn(HW3_UID, json.loads(self.done_path.read_text()))
        self.assertIn(f'data-id="{sid}" aria-label="Mark done: Homework 3" checked', body["page"])
        self.assertIn('class="row done', body["page"])

        resp, body = self.mark({"id": sid, "done": False})
        self.assertEqual(resp.status, 200)
        self.assertNotIn(HW3_UID, json.loads(self.done_path.read_text()))
        self.assertNotIn(" checked", body["page"])

    def test_missing_or_wrong_token_is_403_and_writes_nothing(self):
        payload = {"id": short_id(HW3_UID), "done": True}
        for token in (None, "", "wrong"):
            resp, body = self.mark(payload, token=token)
            self.assertEqual(resp.status, 403, token)
            self.assertIn("out of date", body["error"])
        self.assertFalse(self.done_path.exists())

    def test_unknown_id_is_404(self):
        resp, body = self.mark({"id": "zzzz", "done": True})
        self.assertEqual(resp.status, 404)
        self.assertIn("zzzz", body["error"])
        self.assertFalse(self.done_path.exists())

    def test_malformed_bodies_are_400(self):
        sid = short_id(HW3_UID)
        for payload in ("not json", "[]", "{}", {"id": sid}, {"done": True},
                        {"id": 5, "done": True}, {"id": sid, "done": "yes"},
                        {"id": sid, "done": 1}, {"id": sid, "done": True, "pad": "x" * 5000}):
            resp, _ = self.mark(payload)
            self.assertEqual(resp.status, 400, payload)
        resp, _ = self.request("POST", "/mark", None, {"X-Token": self.httpd.token})
        self.assertEqual(resp.status, 400)  # no Content-Length
        self.assertFalse(self.done_path.exists())

    def test_config_error_is_500(self):
        (self.root / "config.toml").unlink()
        resp, data = self.request("GET", "/")
        self.assertEqual(resp.status, 500)
        self.assertIn("config.toml", data.decode())


class EnsureRunningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = make_root(Path(tmp.name))
        self.httpd = server.make_server(self.root, 0)
        self.port = self.httpd.server_address[1]
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def cfg(self, root=None, port=None):
        cfg = load_config(root or self.root)
        cfg.port = port or self.port
        return cfg

    def test_url(self):
        self.assertEqual(server.url(8787), "http://127.0.0.1:8787/")

    def test_running_server_is_reused_without_spawning(self):
        with mock.patch("canvas_today.server.subprocess.Popen") as popen:
            self.assertEqual(server.ensure_running(self.cfg()), server.url(self.port))
        popen.assert_not_called()

    def test_server_for_another_root_is_not_used(self):
        other = make_root(Path(tempfile.mkdtemp()))
        self.addCleanup(__import__("shutil").rmtree, other, True)
        with mock.patch("canvas_today.server.subprocess.Popen") as popen:
            self.assertIsNone(server.ensure_running(self.cfg(other)))
        popen.assert_not_called()

    def test_free_port_spawns_detached_server(self):
        free = server.make_server(self.root, 0)  # grab a free port, then release it
        port = free.server_address[1]
        free.server_close()
        with mock.patch("canvas_today.server.subprocess.Popen") as popen:
            self.assertIsNone(server.ensure_running(self.cfg(port=port), wait=0.3))
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[1:], ["-m", "canvas_today", "--root", str(self.root), "serve"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertTrue((self.root / "data" / "server.log").exists())


if __name__ == "__main__":
    unittest.main()
