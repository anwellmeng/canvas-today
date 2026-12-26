"""A tiny localhost server so the page can tick items done (it can't write files itself)."""

from __future__ import annotations

import json
import secrets
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from .config import Config, ConfigError, load_config
from .feed import FeedError
from .pipeline import build_report, set_done
from .render import render

APP = "canvas-today"
MAX_BODY = 4096
HOST = "127.0.0.1"


class PageServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, root: Path, port: int,
                 clock: Callable[[Config], datetime] | None = None) -> None:
        super().__init__((HOST, port), Handler)
        self.root = root
        self.clock = clock or (lambda cfg: datetime.now(cfg.timezone))
        self.token = secrets.token_urlsafe(24)
        self.last_request = time.monotonic()
        self.write_lock = threading.Lock()

    def server_bind(self) -> None:
        # HTTPServer.server_bind() calls socket.getfqdn(), which can stall for many seconds
        # on a machine with slow DNS. We only ever bind loopback, so skip it.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]


class Handler(BaseHTTPRequestHandler):
    server: PageServer
    timeout = 15  # a stalled client can't hold a thread forever

    def log_message(self, format, *args) -> None:  # noqa: A002 - silence request logging
        pass

    # -- plumbing -----------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def _text(self, status: int, text: str, kind: str = "text/plain") -> None:
        self._send(status, text.encode("utf-8"), f"{kind}; charset=utf-8")

    def _guard(self) -> bool:
        """Common checks; False once a response has been sent."""
        self.server.last_request = time.monotonic()
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self._text(403, "Forbidden")  # DNS-rebinding guard
            return False
        return True

    def _page(self, cfg: Config, now: datetime) -> str:
        report = build_report(cfg, now, offline=cfg.cache_path.is_file())
        return render(report, now, token=self.server.token)

    # -- routes -------------------------------------------------------------

    def do_GET(self) -> None:
        if not self._guard():
            return
        path = urlsplit(self.path).path
        if path == "/ping":
            self._json(200, {"app": APP, "root": str(self.server.root)})
        elif path == "/":
            try:
                cfg = load_config(self.server.root)
                html = self._page(cfg, self.server.clock(cfg))
            except (ConfigError, FeedError) as e:
                self._text(500, str(e))
                return
            self._text(200, html, "text/html")
        else:
            self._text(404, "Not found")

    def do_POST(self) -> None:
        if not self._guard():
            return
        if urlsplit(self.path).path != "/mark":
            self._text(404, "Not found")
            return
        token = self.headers.get("X-Token") or ""
        if not secrets.compare_digest(token.encode("utf-8"), self.server.token.encode("utf-8")):
            self._json(403, {"error": "This page is out of date. Reload it."})
            return
        parsed = self._read_body()
        if parsed is None:
            return
        short, done = parsed
        try:
            cfg = load_config(self.server.root)
            now = self.server.clock(cfg)
            with self.server.write_lock:  # done.json is read, changed, then rewritten
                title = set_done(cfg, now, short, done)
            page = self._page(cfg, now)
        except LookupError as e:
            self._json(404, {"error": str(e)})
        except (ConfigError, FeedError) as e:
            self._json(500, {"error": str(e)})
        else:
            self._json(200, {"title": title, "page": page})

    def _read_body(self) -> tuple[str, bool] | None:
        """Parse {"id": str, "done": bool}; send a 400 and return None if it is not."""
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit() or int(length) > MAX_BODY:
            self._json(400, {"error": "Bad request."})
            return None
        try:
            data = json.loads(self.rfile.read(int(length)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            data = None
        if (not isinstance(data, dict) or not isinstance(data.get("id"), str)
                or not isinstance(data.get("done"), bool)):
            self._json(400, {"error": "Bad request."})
            return None
        return data["id"], data["done"]


def make_server(root: Path, port: int,
                clock: Callable[[Config], datetime] | None = None) -> PageServer:
    return PageServer(root, port, clock)


def serve(root: Path, port: int, idle_hours: float = 12.0) -> None:
    """Serve until no request has arrived for `idle_hours`."""
    httpd = make_server(root, port)
    httpd.timeout = 60  # handle_request() returns at least this often to check idleness
    limit = idle_hours * 3600
    try:
        while time.monotonic() - httpd.last_request < limit:
            httpd.handle_request()
    finally:
        httpd.server_close()


def url(port: int) -> str:
    return f"http://{HOST}:{port}/"


def _ping(port: int) -> dict | None | bool:
    """The /ping answer as a dict; None if something else answers; False if nothing does."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy
    try:
        with opener.open(f"{url(port)}ping", timeout=1) as resp:
            data = json.loads(resp.read(4096).decode("utf-8"))
    except urllib.error.HTTPError:
        return None
    except urllib.error.URLError as e:
        return False if isinstance(e.reason, ConnectionRefusedError) else None
    except ConnectionRefusedError:
        return False
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _ours(answer, cfg: Config) -> bool:
    return (isinstance(answer, dict) and answer.get("app") == APP
            and answer.get("root") == str(cfg.root))


def ensure_running(cfg: Config, wait: float = 4.0) -> str | None:
    """URL of a server for this root, starting one if the port is free; None if unavailable."""
    answer = _ping(cfg.port)
    if answer is not False:
        return url(cfg.port) if _ours(answer, cfg) else None

    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    try:
        with (cfg.data_dir / "server.log").open("ab") as log:
            subprocess.Popen(
                [sys.executable, "-m", "canvas_today", "--root", str(cfg.root), "serve"],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    except OSError:
        return None
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.1)
        if _ours(_ping(cfg.port), cfg):
            return url(cfg.port)
    return None
