"""Mock-server tests for the provider adapters. Run: python tests/test_providers.py"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from providers import (PRESETS, ProviderConfig, ProviderError, ChatOptions,  # noqa: E402
                       make_provider)

MSGS = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.endswith("/boom"):
            return self._send(500, {"error": {"message": "kaboom"}})
        if self.path == "/oa/models":
            ok = self.headers.get("Authorization") == "Bearer sk-test"
            return self._send(200 if ok else 401,
                              {"data": [{"id": "models/b"}, {"id": "a"}]} if ok
                              else {"error": {"message": "bad key"}})
        if self.path == "/an/models":
            return self._send(200, {"data": [{"id": "claude-x"}]})
        if self.path == "/api/tags":
            return self._send(200, {"models": [{"name": "qwen:7b"}]})
        self._send(404, {"error": "nf"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/oa/chat/completions":
            if body.get("stream"):
                sse = (b'data: {"choices":[{"delta":{"content":"he"}}]}\n\n'
                       b'data: {"choices":[{"delta":{"content":"llo"}}]}\n\n'
                       b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
                       b'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\n'
                       b'data: [DONE]\n\n')
                return self._send(200, sse, "text/event-stream")
            return self._send(429, {"error": {"message": "slow down"}}) if body["model"] == "rl" \
                else self._send(200, {"model": body["model"],
                                      "choices": [{"message": {"content": "hello"},
                                                   "finish_reason": "length"}],
                                      "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
        if self.path == "/an/messages":
            assert body["system"] == "be brief" and body["messages"][0]["role"] == "user"
            if body.get("stream"):
                ev = [("message_start", {"message": {"usage": {"input_tokens": 4}}}),
                      ("content_block_delta", {"delta": {"type": "text_delta", "text": "hey"}}),
                      ("message_delta", {"usage": {"output_tokens": 1},
                                         "delta": {"stop_reason": "max_tokens"}})]
                sse = "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in ev).encode()
                return self._send(200, sse, "text/event-stream")
            return self._send(200, {"model": "claude-x", "content": [{"type": "text", "text": "hey"}],
                                    "stop_reason": "max_tokens",
                                    "usage": {"input_tokens": 4, "output_tokens": 1}})
        if self.path == "/api/chat":
            assert body["options"]["num_ctx"] == 8192 and body["keep_alive"] == "30m"
            return self._send(200, {"model": body["model"], "done": True,
                                    "message": {"content": "yo", "thinking": "hmm"},
                                    "prompt_eval_count": 5, "eval_count": 2})
        self._send(404, {"error": "nf"})


def main():
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    oa = make_provider(ProviderConfig("t", "T", "openai", base + "/oa"), "sk-test")
    assert oa.list_models() == ["a", "b"], oa.list_models()
    r = oa.chat("m", MSGS)
    assert r.text == "hello" and r.usage.total == 5
    # hitting the output limit must reach the engine as done_reason "length", whatever the API calls it:
    # without it a cut-off file is retried from scratch instead of continued
    assert r.done_reason == "length", r.done_reason
    chunks = list(oa.stream("m", MSGS))
    assert "".join(c.text for c in chunks) == "hello" and chunks[-1].usage.total == 5
    assert chunks[-1].done_reason == "length", chunks[-1].done_reason
    assert oa.test_connection()[0] is True
    bad = make_provider(ProviderConfig("t", "T", "openai", base + "/oa"), "wrong")
    ok, _, msg = bad.test_connection()
    assert not ok and "bad key" in msg
    try:
        oa.chat("rl", MSGS)
        raise SystemExit("expected rate_limit")
    except ProviderError as e:
        assert e.kind == "rate_limit" and e.retryable and e.status == 429

    an = make_provider(ProviderConfig("a", "A", "anthropic", base + "/an"), "k")
    assert an.list_models() == ["claude-x"]
    assert an.chat("claude-x", MSGS).usage.total == 5
    assert an.chat("claude-x", MSGS).done_reason == "length"          # Anthropic says stop_reason=max_tokens
    ch = list(an.stream("claude-x", MSGS))
    assert "".join(c.text for c in ch) == "hey" and ch[-1].usage.total == 5
    assert ch[-1].done_reason == "length"

    ol = make_provider(ProviderConfig("o", "O", "ollama", base), "")
    assert ol.list_models() == ["qwen:7b"]
    r = ol.chat("qwen:7b", MSGS, ChatOptions(num_ctx=8192, keep_alive="30m"))
    assert r.text == "yo" and r.thinking == "hmm" and r.usage.total == 7

    dead = make_provider(ProviderConfig("d", "D", "openai", "http://127.0.0.1:9/v1"))
    assert dead.test_connection(timeout=2)[0] is False
    assert len(PRESETS) == 16 and {"opencode", "orcarouter", "freepi"} <= set(PRESETS)
    print("all provider tests passed")


if __name__ == "__main__":
    main()

# 404 "function not found for account" (NVIDIA NIM) is a model problem, not a bad request
import requests as _rq  # noqa: E402
r = _rq.Response()
r.status_code = 404
r._content = json.dumps({"status": 404, "title": "Not Found",
                         "detail": "Function 'abc': Not found for account 'x'"}).encode()
e = make_provider(ProviderConfig("n", "NVIDIA NIM", "openai", "http://x/v1"))._http_error(r)
assert e.kind == "model_unavailable" and not e.retryable and e.status == 404
import llm  # noqa: E402
assert "Pick a different model" in llm._hint(e)
print("model_unavailable test passed")
