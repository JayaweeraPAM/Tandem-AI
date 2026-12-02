"""Start Tandem's Anthropic-compatible proxy on the fixed endpoint http://127.0.0.1:8082/v1.

    python proxy/start_proxy.py

Tandem starts and stops this process itself (coding_engine/proxy_manager.py); running it by hand is only
for debugging. It never moves to another port: when 8082 is taken it says by what, and exits.

Exit codes: 0 clean stop, 2 port 8082 is used by another program, 3 Tandem's proxy is already running,
4 missing dependency.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from proxy import config  # noqa: E402

EXIT_PORT_IN_USE, EXIT_ALREADY_RUNNING, EXIT_MISSING_DEP = 2, 3, 4


def port_owner() -> str:
    """Who holds 127.0.0.1:8082 (best effort, for the error message)."""
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == config.PORT and c.status == psutil.CONN_LISTEN and c.pid:
                try:
                    return f"{psutil.Process(c.pid).name()} (PID {c.pid})"
                except Exception:
                    return f"PID {c.pid}"
    except Exception:
        pass
    return "another program"


def existing_tandem_proxy() -> dict:
    try:
        with urllib.request.urlopen(f"{config.ORIGIN}/health", timeout=2) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data if data.get("service") == config.SERVICE_NAME else {}
    except Exception:
        return {}


def bind_socket() -> socket.socket:
    """Bind the fixed address ourselves (exclusively on Windows) and hand the socket to uvicorn, so the
    check and the bind cannot race and the OS never silently shares the port."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    s.bind((config.HOST, config.PORT))
    s.listen(128)
    s.set_inheritable(True)
    return s


def main() -> int:
    config.PROXY_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.FileHandler(config.LOG_FILE, encoding="utf-8"), logging.StreamHandler()])
    log = logging.getLogger("tandem.proxy")
    try:
        import uvicorn
        from proxy.server import create_app
    except ImportError as e:
        print(f"Missing dependency for the Tandem proxy: {e}. Run: pip install -r proxy/requirements.txt",
              file=sys.stderr)
        return EXIT_MISSING_DEP
    try:
        sock = bind_socket()
    except OSError:
        info = existing_tandem_proxy()
        if info:
            print(f"Tandem's proxy is already running on {config.BASE_URL} (PID {info.get('pid')}).",
                  file=sys.stderr)
            return EXIT_ALREADY_RUNNING
        print(f"Port {config.PORT} on {config.HOST} is already in use by {port_owner()}. The Tandem proxy "
              f"only runs on {config.BASE_URL}; stop that program and start the proxy again.", file=sys.stderr)
        return EXIT_PORT_IN_USE

    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, lifespan="off",
                                           timeout_keep_alive=75))
    app.state.server = server
    config.PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    log.info("Tandem proxy %s listening on %s (PID %d)", config.VERSION, config.BASE_URL, os.getpid())
    print(f"READY {config.BASE_URL} pid={os.getpid()}", flush=True)
    try:
        server.run(sockets=[sock])
    finally:
        try:
            if config.PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
                config.PID_FILE.unlink()
        except OSError:
            pass
        log.info("Tandem proxy stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
