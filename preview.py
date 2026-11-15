"""A tiny static file server used to preview the workspace in the browser.

Opening a built app straight from disk does not work: Chrome refuses to load
ES modules over file:// (CORS, origin 'null'), and fetch() of local JSON fails
the same way. Vite's build output is exactly that shape, so a file:// preview
of dist/index.html is always a blank page with a console error.

Serving the workspace over http://127.0.0.1:<port> fixes both, and unlike
`npm run dev` it runs inside this process on a daemon thread, so it never
blocks the agent loop.
"""

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

_servers = {}          # directory -> (server, base_url)
_lock = threading.Lock()


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass           # keep the agent's terminal readable

    def end_headers(self):
        # Never let the browser serve a stale build during verification.
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()


def ensure_server(directory: str):
    """Return the base URL serving `directory`, starting a server if needed."""
    directory = str(directory)
    with _lock:
        entry = _servers.get(directory)
        if entry:
            return entry[1]

        handler = partial(_QuietHandler, directory=directory)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)  # port 0 = free port
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        _servers[directory] = (server, base_url)
        return base_url


def shutdown_all():
    with _lock:
        for server, _ in _servers.values():
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        _servers.clear()
