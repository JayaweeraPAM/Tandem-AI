"""Shared setup for the Local Coding Engine tests: an isolated APPDATA / keychain service, a stand-in UI
delegate that records what the engine shows, and helpers to point the engine at a mock upstream."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
TMP = Path(tempfile.mkdtemp(prefix="tandem-engine-test-"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["TANDEM_PROXY_DIR"] = str(TMP / "appdata" / "TandemAI" / "proxy")
os.environ["TANDEM_KEYRING_SERVICE"] = "TandemAI-test"
(TMP / "appdata").mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

import secrets_store  # noqa: E402

secrets_store.SERVICE = "TandemAI-test"


class FakeUI:
    """What WebDelegate offers the engine, recording every call."""

    def __init__(self, ws, answer="Allow once"):
        self.current_workspace_path = str(ws)
        self._stop_requested = False
        self.running = False
        self.tokens = 0
        self.logs, self.statuses, self.asked, self.changes, self.errors, self.tools = [], [], [], [], [], []
        self.answer = answer
        self.timeline = []
        self.activity = []
        self.lock = threading.Lock()

    def log_terminal(self, msg, tag="info"):
        with self.lock:
            self.logs.append((tag, str(msg)))

    def log_ai_status(self, status, meta=""):
        self.statuses.append((status, meta))

    def log_tool_call(self, tool, detail):
        self.tools.append((tool, detail))

    def set_running(self, running):
        self.running = bool(running)

    def ask_user(self, title, message, buttons, timeout=None):
        self.asked.append((title, message, list(buttons)))
        return self.answer if self.answer in buttons else buttons[-1]

    def record_change(self, path, before, after):
        self.changes.append((path, before, after))

    def refresh_file_tree(self, *a):
        pass

    def log_ai_step(self, index, total, tool_json, preamble="", attempt=1):
        self.timeline.append(("step", index, tool_json, preamble))

    def log_ai_result(self, ok, result):
        self.timeline.append(("result", ok, result))

    def engine_note(self, text):
        self.timeline.append(("note", text))

    def engine_stream(self, turn, text):
        self.timeline.append(("stream", turn, text))

    def engine_stream_end(self, turn):
        self.timeline.append(("stream_end", turn))

    def engine_activity(self, phase, detail=""):
        self.activity.append(phase)

    def engine_result(self, **data):
        self.timeline.append(("engine_result", data))

    def show_llm_error(self, data):
        self.errors.append(data)


def workspace(name="ws"):
    d = TMP / "builds" / f"{name}-{len(list((TMP / 'builds').glob('*'))) if (TMP / 'builds').exists() else 0}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def use_upstream(base_url: str, model: str = "mock-coder", provider: str = "llamacpp"):
    import settings
    from urllib.parse import urlparse
    u = urlparse(base_url)
    settings.get().set_coding_engine(backend="claude_code", upstream={
        "provider": provider, "host": u.hostname, "port": u.port, "scheme": u.scheme, "path": u.path, "model": model})
