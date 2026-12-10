"""A cloud stream that only sends keep-alive comments (OpenRouter's ": OPENROUTER PROCESSING") must end as a
retryable timeout instead of holding the Planner forever; a normal stream is untouched.

Run: python tests/test_stream_stall.py      (also collected by pytest)
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import providers  # noqa: E402


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            if self.path.startswith("/stall"):
                for _ in range(60):                       # keep-alives only, never a token
                    self.wfile.write(b": OPENROUTER PROCESSING\n\n")
                    self.wfile.flush()
                    time.sleep(0.5)
                return
            for word in ("Hello", " world"):
                self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": word}}]}).encode() + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            pass                                           # the client hung up: expected for the stall case


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]


def _openai(path):
    import llm
    base = llm.configs()["openai_compat"]
    from dataclasses import replace
    cfg = replace(base, base_url=f"http://127.0.0.1:{PORT}/{path}", needs_key=False)
    return providers.make_provider(cfg, "")


def test_stalled_stream_times_out():
    old = providers.STALL_S
    providers.STALL_S = 3
    try:
        p = _openai("stall")
        t = time.time()
        try:
            list(p.stream("m", [{"role": "user", "content": "hi"}], providers.ChatOptions(timeout=60)))
            raise AssertionError("a stalled stream must not end normally")
        except providers.ProviderError as e:
            assert e.kind == "timeout" and e.retryable and "stalled" in e.message, e
        assert time.time() - t < 15, "the stall guard took too long"
    finally:
        providers.STALL_S = old


def test_normal_stream_is_untouched():
    p = _openai("ok")
    chunks = list(p.stream("m", [{"role": "user", "content": "hi"}], providers.ChatOptions(timeout=30)))
    assert "".join(c.text for c in chunks) == "Hello world" and chunks[-1].done


if __name__ == "__main__":
    test_stalled_stream_times_out()
    test_normal_stream_is_untouched()
    print("stream stall tests passed")
