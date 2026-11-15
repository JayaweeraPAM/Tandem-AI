"""A tiny single-origin dev gateway used by validators (run as a subprocess):

  static files from --static, and for everything else either
    --openapi FILE  a mock API generated from the contract (example / schema-shaped responses), or
    --proxy URL     a reverse proxy to the real running backend.

Only the standard library, so it starts instantly and has nothing to install.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from orchestrator import contracts  # noqa: E402

ARGS = None
DOC = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body: bytes, ctype="application/json", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _static(self, path: str) -> bool:
        if not ARGS.static:
            return False
        root = Path(ARGS.static).resolve()
        rel = path.split("?", 1)[0].lstrip("/") or "index.html"
        target = (root / rel).resolve()
        if root not in target.parents and target != root:
            return False
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            return False
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)
        return True

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _proxy(self):
        body = self._body()
        req = urllib.request.Request(ARGS.proxy.rstrip("/") + self.path, data=body or None, method=self.command)
        for k, v in self.headers.items():
            if k.lower() not in ("host", "content-length", "connection", "accept-encoding"):
                req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data, code, hdrs = r.read(), r.status, r.headers
        except urllib.error.HTTPError as e:
            data, code, hdrs = e.read(), e.code, e.headers
        except Exception as e:
            self._send(502, json.dumps({"error": f"gateway could not reach the backend: {e}"}).encode())
            return
        self._send(code, data, hdrs.get("Content-Type") or "application/octet-stream")

    def _mock(self):
        self._body()
        op = contracts.match_operation(DOC, self.command, self.path)
        if not op:
            self._send(404, json.dumps({"error": "not in the contract", "path": self.path}).encode())
            return
        ok = sorted(s for s in op["responses"] if s.startswith("2")) or ["200"]
        status = int(ok[0])
        r = op["responses"].get(ok[0]) or {}
        if status == 204 or (r.get("schema") is None and r.get("example") is None):
            self._send(status, b"")
            return
        value = r["example"] if r.get("example") is not None else contracts.example_for(DOC, r["schema"])
        self._send(status, json.dumps(value).encode())

    def _handle(self):
        if self.path.startswith("/__gateway"):
            self._send(200, b'{"ok": true}')
            return
        if self.command in ("GET", "HEAD") and self._static(self.path):
            return
        if ARGS.proxy:
            self._proxy()
        elif DOC is not None:
            if self.command == "GET" and "text/html" in (self.headers.get("Accept") or "") \
                    and not contracts.match_operation(DOC, "GET", self.path) and self._static("/index.html"):
                return                                   # single-page-app fallback
            self._mock()
        else:
            self._send(404, b'{"error": "not found"}')

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle


def main():
    global ARGS, DOC
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--static")
    ap.add_argument("--openapi")
    ap.add_argument("--proxy")
    ARGS = ap.parse_args()
    if ARGS.openapi:
        DOC = contracts.load(ARGS.openapi)
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler)
    srv.daemon_threads = True
    print(f"gateway on {ARGS.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    main()
