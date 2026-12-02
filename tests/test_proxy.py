"""Tandem proxy (proxy/): fixed endpoint, health, auth, request/response/stream/tool-call/error translation,
cancellation, and the real process on 127.0.0.1:8082 (start, reuse, port conflict, shutdown).

Run: python tests/test_proxy.py      (also collected by pytest)
Uses a scripted OpenAI-compatible upstream (tests/fixtures/mock_openai_upstream.py) on a free port.
"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = tempfile.mkdtemp(prefix="tandem-proxy-test-")
os.environ["TANDEM_PROXY_DIR"] = TMP
os.environ["TANDEM_KEYRING_SERVICE"] = "TandemAI-test"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

import httpx  # noqa: E402

from mock_openai_upstream import MockUpstream  # noqa: E402
from proxy import anthropic_adapter as aa  # noqa: E402
from proxy import config as pc  # noqa: E402
from proxy import model_client as mc  # noqa: E402
from proxy.server import create_app  # noqa: E402
from proxy.streaming import ToolCallBuffer  # noqa: E402

TOKEN = "tok-test-123456"


def write_upstream(base_url, model="mock-coder", **kw):
    data = {"provider_id": "llamacpp", "provider_name": "llama.cpp", "adapter": "openai", "base_url": base_url,
            "model": model, "needs_key": False}
    data.update(kw)
    pc.UPSTREAM_FILE.parent.mkdir(parents=True, exist_ok=True)
    pc.UPSTREAM_FILE.write_text(json.dumps(data), encoding="utf-8")
    time.sleep(0.02)


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=30)


def run(coro):
    return asyncio.run(coro)


def parse_sse(text):
    out = []
    for block in text.split("\n\n"):
        ev, data = None, None
        for line in block.splitlines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
        if ev:
            out.append((ev, data))
    return out


# ── constants ────────────────────────────────────────────────────────────────────────────────────────
def test_fixed_endpoint_constants():
    assert pc.HOST == "127.0.0.1" and pc.PORT == 8082
    assert pc.BASE_URL == "http://127.0.0.1:8082/v1" and pc.ORIGIN == "http://127.0.0.1:8082"
    # not configurable from the environment or the upstream file
    os.environ["PORT"], os.environ["HOST"] = "9999", "0.0.0.0"
    import importlib
    importlib.reload(pc)
    assert pc.PORT == 8082 and pc.HOST == "127.0.0.1"
    os.environ.pop("PORT"), os.environ.pop("HOST")
    write_upstream("http://127.0.0.1:1/v1", port=9999, host="0.0.0.0")
    assert "port" not in pc.UpstreamConfig().get() and "host" not in pc.UpstreamConfig().get()


# ── request translation ──────────────────────────────────────────────────────────────────────────────
def test_request_translation():
    body = {"model": "claude-sonnet-4", "max_tokens": 64000, "stream": True, "temperature": 0.2,
            "system": [{"type": "text", "text": "You are Claude Code.", "cache_control": {"type": "ephemeral"}}],
            "tools": [{"name": "Write", "description": "write a file",
                       "input_schema": {"type": "object", "properties": {"file_path": {"type": "string"}}}},
                      {"type": "web_search_20250305", "name": "web_search"}],
            "tool_choice": {"type": "auto"},
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "make a.txt"}]},
                {"role": "assistant", "content": [
                    {"type": "thinking", "thinking": "hmm", "signature": "x"},
                    {"type": "text", "text": "ok"},
                    {"type": "tool_use", "id": "toolu_1", "name": "Write", "input": {"file_path": "a.txt"}}]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": "done"}]},
                    {"type": "tool_result", "tool_use_id": "toolu_2", "is_error": True, "content": "boom"},
                    {"type": "text", "text": "next"}]}]}
    r = aa.to_openai_request(body, "qwen-local", max_tokens_cap=32768)
    assert r["model"] == "qwen-local" and r["max_tokens"] == 32768 and r["stream"] is True
    assert r["stream_options"] == {"include_usage": True} and r["temperature"] == 0.2
    m = r["messages"]
    assert m[0] == {"role": "system", "content": "You are Claude Code."}
    assert m[1] == {"role": "user", "content": "make a.txt"}
    assert m[2]["role"] == "assistant" and m[2]["content"] == "ok"                   # thinking dropped
    assert m[2]["tool_calls"][0]["function"] == {"name": "Write", "arguments": json.dumps({"file_path": "a.txt"})}
    assert m[3] == {"role": "tool", "tool_call_id": "toolu_1", "content": "done"}  # tool results come first
    assert m[4] == {"role": "tool", "tool_call_id": "toolu_2", "content": "ERROR: boom"}
    assert m[5] == {"role": "user", "content": "next"}
    assert [t["function"]["name"] for t in r["tools"]] == ["Write"]                  # server tool dropped
    assert r["tool_choice"] == "auto"
    assert aa.to_openai_tool_choice({"type": "any"}) == "required"
    assert aa.to_openai_tool_choice({"type": "tool", "name": "Bash"}) == {"type": "function", "function": {"name": "Bash"}}
    img = aa.to_openai_messages({"messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAA"}},
        {"type": "text", "text": "what is it"}]}]})
    assert img[0]["content"][0] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}


# ── response translation ─────────────────────────────────────────────────────────────────────────────
def test_response_translation():
    resp = {"choices": [{"message": {"content": "hi", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "Bash", "arguments": "{\"command\": \"ls\"}"}},
        {"id": "c2", "type": "function", "function": {"name": "Write", "arguments": "{\"file_path\": \"x"}}]},
        "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 11, "completion_tokens": 5}}
    msg, info = aa.to_anthropic_message(resp, "claude-x")
    assert msg["model"] == "claude-x" and msg["stop_reason"] == "tool_use"
    assert msg["content"][1] == {"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": "ls"}}
    assert "Write tool call was discarded" in msg["content"][0]["text"]              # truncated call not forwarded
    assert len(msg["content"]) == 2 and info["discarded"] == ["Write"]
    assert msg["usage"] == {"input_tokens": 11, "output_tokens": 5} and info["usage_source"] == "usage"
    # no usage reported -> zeros on the wire, but the record says "not reported" (never invented)
    msg2, info2 = aa.to_anthropic_message({"choices": [{"message": {"content": "x"}, "finish_reason": "length"}]}, "m")
    assert info2["usage_source"] == "" and info2["input_tokens"] is None and msg2["stop_reason"] == "max_tokens"
    # llama.cpp timings count as real usage
    assert aa.usage_from_openai({"timings": {"prompt_n": 7, "predicted_n": 3}}) == (7, 3, "timings")


def test_tool_call_buffer():
    b = ToolCallBuffer()
    b.feed({"index": 0, "id": "a", "function": {"name": "Edit", "arguments": ""}})
    b.feed({"index": 0, "function": {"arguments": "{\"file_path\": "}})
    b.feed({"index": 0, "function": {"arguments": "\"a.py\"}"}})
    b.feed({"index": 1, "id": "b", "function": {"name": "Bash", "arguments": "{\"comm"}})
    done, discarded = b.finalize()
    assert done == [{"id": "a", "name": "Edit", "input": {"file_path": "a.py"}}] and discarded == ["Bash"]


# ── the app: health, auth, non-streaming, streaming, errors ──────────────────────────────────────────
def test_app_end_to_end_with_mock_upstream():
    up = MockUpstream().start()
    try:
        write_upstream(up.base_url)
        app = create_app(token_fn=lambda: TOKEN)

        async def go():
            async with client(app) as c:
                h = (await c.get("/health")).json()
                assert h["service"] == "tandem-proxy" and h["endpoint"] == pc.BASE_URL and h["upstream_configured"]
                assert "base_url" not in json.dumps(h)                               # public: no upstream details
                r = await c.post("/v1/messages", json={"model": "x", "max_tokens": 5, "messages": []})
                assert r.status_code == 401 and r.json()["error"]["type"] == "authentication_error"
                r = await c.post("/v1/messages", headers={"x-api-key": "wrong"}, json={})
                assert r.status_code == 401
                H = {"x-api-key": TOKEN}
                # non-streaming text
                r = await c.post("/v1/messages", headers=H, json={"model": "claude-haiku", "max_tokens": 50,
                                                                    "messages": [{"role": "user", "content": "hi"}]})
                assert r.status_code == 200, r.text
                j = r.json()
                assert j["content"][0]["text"] == "OK" and j["model"] == "claude-haiku"
                assert up.requests[-1]["body"]["model"] == "mock-coder"                # mapped to the upstream model
                # streaming with a tool call (Bearer auth works too)
                body = {"model": "claude-sonnet", "max_tokens": 200, "stream": True,
                        "messages": [{"role": "user", "content": "make hello"}],
                        "tools": [{"name": "Write", "input_schema": {"type": "object"}}]}
                r = await c.post("/v1/messages", headers={"authorization": f"Bearer {TOKEN}"}, json=body)
                assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
                evs = parse_sse(r.text)
                kinds = [e for e, _ in evs]
                assert kinds[0] == "message_start" and kinds[-1] == "message_stop"
                text = "".join(d["delta"]["text"] for e, d in evs if e == "content_block_delta"
                               and d["delta"]["type"] == "text_delta")
                assert text == "I'll create the file."
                tu = [d for e, d in evs if e == "content_block_start" and d["content_block"]["type"] == "tool_use"]
                assert tu and tu[0]["content_block"]["name"] == "Write"
                js = [d["delta"]["partial_json"] for e, d in evs if e == "content_block_delta"
                      and d["delta"]["type"] == "input_json_delta"]
                assert json.loads(js[0]) == {"file_path": "hello.txt", "content": "hello from the mock model\n"}
                md = [d for e, d in evs if e == "message_delta"][0]
                assert md["delta"]["stop_reason"] == "tool_use" and md["usage"]["output_tokens"] == 9
                # the request log records upstream usage once, with timings
                ev = (await c.get("/tandem/events", headers=H)).json()["events"]
                ends = [e for e in ev if e["kind"] == "request_end"]
                assert len(ends) == 2 and ends[-1]["tool_calls"] == ["Write"] and ends[-1]["usage_source"] == "usage"
                assert ends[-1]["output_tokens"] == 9 and ends[-1]["ttft_ms"] is not None
                st = (await c.get("/tandem/status", headers=H)).json()
                assert st["totals"]["requests"] == 2 and st["credential"] == "not needed"
                # count_tokens: an estimate, never zero
                ct = (await c.post("/v1/messages/count_tokens", headers=H, json={"messages": [{"role": "user",
                                                                                             "content": "x" * 400}]})).json()
                assert ct["input_tokens"] >= 100
                # test endpoint: model found + tools accepted
                t = (await c.post("/tandem/test?probe=1", headers=H)).json()
                assert t["ok"] and t["model_found"] and t["tools_accepted"], t
        run(go())
    finally:
        up.stop()


def test_error_translation():
    up = MockUpstream().start()
    try:
        write_upstream(up.base_url)
        app = create_app(token_fn=lambda: TOKEN)
        H = {"x-api-key": TOKEN}
        body = {"model": "m", "max_tokens": 10, "messages": [{"role": "user", "content": "x"}],
                "tools": [{"name": "Write", "input_schema": {"type": "object"}}]}

        async def go():
            async with client(app) as c:
                for stream in (False, True):
                    up.set_mode("notools")
                    r = await c.post("/v1/messages", headers=H, json=dict(body, stream=stream))
                    assert r.status_code == 400 and "does not support tool calling" in r.json()["error"]["message"]
                    up.set_mode("ctx")
                    r = await c.post("/v1/messages", headers=H, json=dict(body, stream=stream))
                    assert r.status_code == 400 and r.json()["error"]["message"].startswith("prompt is too long")
                up.set_mode("normal")
                write_upstream(up.base_url, model="no-such-model")
                r = await c.post("/v1/messages", headers=H, json=body)
                assert r.status_code == 404 and r.json()["error"]["type"] == "not_found_error"
                assert "no-such-model" in r.json()["error"]["message"]
                t = (await c.post("/tandem/test", headers=H)).json()
                assert not t["ok"] and t["model_found"] is False and "mock-coder" in t["message"]
                write_upstream("http://127.0.0.1:1/v1")                               # nothing listens on port 1
                r = await c.post("/v1/messages", headers=H, json=dict(body, stream=True))
                assert r.status_code == 502 and "Cannot reach" in r.json()["error"]["message"]
                write_upstream("", model="")
                r = await c.post("/v1/messages", headers=H, json=body)
                assert r.status_code == 503 and "No upstream is configured" in r.json()["error"]["message"]
                write_upstream(up.base_url, needs_key=True)                            # key needed, none saved
                r = await c.post("/v1/messages", headers=H, json=body)
                assert r.status_code == 401 and "needs an API key" in r.json()["error"]["message"]
        run(go())
        up2 = MockUpstream(require_key="sk-upstream-key-999").start()
        try:
            os.environ["TANDEM_PROXY_UPSTREAM_KEY"] = "sk-wrong-key-000"
            write_upstream(up2.base_url, needs_key=True)

            async def go2():
                async with client(create_app(token_fn=lambda: TOKEN)) as c:
                    r = await c.post("/v1/messages", headers=H, json=body)
                    assert r.status_code == 401 and "rejected the credentials" in r.json()["error"]["message"]
                    assert "sk-wrong" not in r.text                                    # the key never echoes back
                    os.environ["TANDEM_PROXY_UPSTREAM_KEY"] = "sk-upstream-key-999"
                    r = await c.post("/v1/messages", headers=H, json=body)
                    assert r.status_code == 200
                    assert up2.requests[-1]["auth"] == "Bearer sk-upstream-key-999"
            run(go2())
        finally:
            os.environ.pop("TANDEM_PROXY_UPSTREAM_KEY", None)
            up2.stop()
    finally:
        up.stop()


def test_stream_broken_mid_tool_call():
    up = MockUpstream(mode="broken").start()
    try:
        write_upstream(up.base_url)

        async def go():
            async with client(create_app(token_fn=lambda: TOKEN)) as c:
                r = await c.post("/v1/messages", headers={"x-api-key": TOKEN}, json={
                    "model": "m", "max_tokens": 50, "stream": True, "messages": [{"role": "user", "content": "x"}],
                    "tools": [{"name": "Write", "input_schema": {"type": "object"}}]})
                evs = parse_sse(r.text)
                assert not any(d["content_block"]["type"] == "tool_use" for e, d in evs if e == "content_block_start")
                txt = "".join(d["delta"].get("text", "") for e, d in evs if e == "content_block_delta")
                assert "discarded" in txt                                              # visible, not silent
                assert [e for e, _ in evs][-1] == "message_stop"
        run(go())
    finally:
        up.stop()


# ── the real process on the fixed port ───────────────────────────────────────────────────────────────
def _port_busy():
    s = socket.socket()
    try:
        return s.connect_ex(("127.0.0.1", 8082)) == 0
    finally:
        s.close()


def _get(path, token=""):
    req = urllib.request.Request(pc.ORIGIN + path)
    if token:
        req.add_header("x-api-key", token)
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def test_process_start_reuse_conflict_shutdown():
    if _port_busy():
        print("SKIPPED process test: 127.0.0.1:8082 is in use (stop Tandem's proxy first)")
        return
    up = MockUpstream().start()
    env = dict(os.environ, TANDEM_PROXY_TOKEN=TOKEN, TANDEM_PROXY_DIR=TMP)
    write_upstream(up.base_url)
    p = subprocess.Popen([sys.executable, str(ROOT / "proxy" / "start_proxy.py")], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = p.stdout.readline()
        assert line.startswith("READY http://127.0.0.1:8082/v1"), line
        h = _get("/health")
        assert h["service"] == "tandem-proxy" and h["pid"] == p.pid
        # bound to localhost only
        import psutil
        addrs = {c.laddr.ip for c in psutil.net_connections("tcp") if c.laddr and c.laddr.port == 8082
                 and c.status == psutil.CONN_LISTEN}
        assert addrs == {"127.0.0.1"}, addrs
        # a second start reuses nothing silently and never takes another port
        p2 = subprocess.run([sys.executable, str(ROOT / "proxy" / "start_proxy.py")], env=env, capture_output=True,
                            text=True, timeout=30)
        assert p2.returncode == 3 and "already running" in p2.stderr
        # hot reload of the upstream file
        write_upstream(up.base_url, model="other-model")
        assert _get("/tandem/status", TOKEN)["upstream"]["model"] == "other-model"
        req = urllib.request.Request(pc.ORIGIN + "/tandem/shutdown", data=b"", method="POST")
        req.add_header("x-api-key", TOKEN)
        urllib.request.urlopen(req, timeout=5).read()
        assert p.wait(10) == 0
    finally:
        if p.poll() is None:
            p.kill()
        up.stop()
    # port taken by a foreign program -> clear conflict error, exit code 2
    s = socket.socket()
    s.bind(("127.0.0.1", 8082))
    s.listen(1)
    try:
        p3 = subprocess.run([sys.executable, str(ROOT / "proxy" / "start_proxy.py")], env=env, capture_output=True,
                            text=True, timeout=30)
        assert p3.returncode == 2 and "already in use" in p3.stderr and "8082" in p3.stderr, p3.stderr
    finally:
        s.close()


def test_client_disconnect_stops_upstream_generation():
    """Cancelling Claude Code drops its HTTP request; the proxy must close the upstream stream so the model
    server stops generating (llama-server aborts a slot when its client goes away)."""
    if _port_busy():
        print("SKIPPED disconnect test: 127.0.0.1:8082 is in use")
        return
    up = MockUpstream(mode="drip").start()
    env = dict(os.environ, TANDEM_PROXY_TOKEN=TOKEN, TANDEM_PROXY_DIR=TMP)
    write_upstream(up.base_url)
    p = subprocess.Popen([sys.executable, str(ROOT / "proxy" / "start_proxy.py")], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().startswith("READY")
        got = 0
        with httpx.Client(timeout=30) as c:
            with c.stream("POST", pc.BASE_URL + "/messages", headers={"x-api-key": TOKEN}, json={
                    "model": "m", "max_tokens": 500, "stream": True,
                    "messages": [{"role": "user", "content": "write a lot"}]}) as r:
                for line in r.iter_lines():
                    if line.startswith("event: content_block_delta"):
                        got += 1
                        if got >= 3:
                            break                          # the client goes away mid-generation
        deadline = time.time() + 8
        while time.time() < deadline and not up.httpd.client_gone:
            time.sleep(0.2)
        assert up.httpd.client_gone and not up.httpd.drip_finished, "upstream kept generating after the cancel"
        time.sleep(0.5)
        ends = [e for e in _get("/tandem/events", TOKEN)["events"] if e["kind"] == "request_end"]
        assert ends and ends[-1]["status"] in ("cancelled", "error"), ends[-1:]
    finally:
        try:
            req = urllib.request.Request(pc.ORIGIN + "/tandem/shutdown", data=b"", method="POST")
            req.add_header("x-api-key", TOKEN)
            urllib.request.urlopen(req, timeout=5).read()
            p.wait(10)
        except Exception:
            p.kill()
        up.stop()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("proxy tests passed")
