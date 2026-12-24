"""The least web framework that serves a page and some JSON. nginx goes in front."""

from __future__ import annotations

import ipaddress
import json
import os
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# path -> function(query) returning something JSON-serialisable, or (content type, bytes)
Routes = dict[str, Callable[[dict[str, list[str]]], object]]
# path -> function(JSON body) returning something JSON-serialisable
Actions = dict[str, Callable[[dict], object]]


def page(name: str) -> Callable[[dict], tuple[str, bytes]]:
    path = Path(__file__).with_name(name)
    return lambda q: ("text/html; charset=utf-8", path.read_bytes())


def number(query: dict[str, list[str]], name: str, default: float, low: float, high: float) -> float:
    """A query parameter as a number within bounds; nonsense gives the default."""
    try:
        value = float(query.get(name, [default])[0])
    except ValueError:
        return default
    return min(high, max(low, value)) if value == value else default


def known_host(header: str | None) -> bool:
    """Is a request addressed to this machine by a name that nobody on the internet can own?

    A web site can point its own name at a private address and then talk to what is there as if it were
    the site itself (DNS rebinding). The browser still sends the site's name.
    """
    name = ""
    try:
        name = (urlparse(f"//{header or ''}").hostname or "").rstrip(".")
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return bool(name) and ("." not in name or name in os.environ.get("NOC_HOSTS", "").lower().split())


def serve(bind: str, port: int, routes: Routes, actions: Actions | None = None) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:       # nginx already logs requests
            pass

        def _send(self, code: int, ctype: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _refused(self) -> bool:
            if known_host(self.headers.get("Host")):
                return False
            self._send(403, "text/plain", b"unknown host name; see hostName in docs/install.md\n")
            return True

        def do_GET(self) -> None:
            if self._refused():
                return None
            url = urlparse(self.path)
            func = routes.get(url.path)
            if not func:
                if url.path + "/" in routes:        # /power -> /power/
                    self.send_response(301)
                    self.send_header("Location", url.path + "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return self._send(404, "text/plain", b"not found\n")
            try:
                result = func(parse_qs(url.query))
            except Exception as e:      # one bad request must not take the service down
                print(f"web: {url.path}: {e!r}", flush=True)
                return self._send(500, "text/plain", b"internal error; see the service's log\n")
            if isinstance(result, tuple):
                return self._send(200, *result)
            return self._send(200, "application/json", json.dumps(result, separators=(",", ":")).encode())

        do_HEAD = do_GET

        def do_POST(self) -> None:
            if self._refused():
                return None
            func = (actions or {}).get(urlparse(self.path).path)
            if not func:
                return self._send(404, "text/plain", b"not found\n")
            # Another site's page can post a form here, but cannot add this header without permission.
            if self.headers.get("X-Home-Noc") != "1":
                return self._send(403, "text/plain", b"send the header X-Home-Noc: 1\n")
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 <= length <= 4096:
                    raise ValueError("body too large")
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("send a JSON object")
                result = func(body)
            except ValueError as e:
                return self._send(400, "text/plain", f"{e}\n".encode())
            except Exception as e:
                print(f"web: {self.path}: {e!r}", flush=True)
                return self._send(500, "text/plain", b"internal error; see the service's log\n")
            return self._send(200, "application/json", json.dumps(result, separators=(",", ":")).encode())

    server = ThreadingHTTPServer((bind, port), Handler)
    server.daemon_threads = True
    return server


def mount(prefix: str, routes: dict) -> dict:
    return {prefix + path: func for path, func in routes.items()}
