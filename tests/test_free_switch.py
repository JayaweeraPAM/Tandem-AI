"""A free model that answers 404 is replaced by another free one, never a paid one; the user is told.
Covers role calls (llm.call_role) and the Claude Code proxy. Run: python tests/test_free_switch.py"""
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
os.environ["TANDEM_PROXY_DIR"] = tmp
os.environ["TANDEM_KEYRING_SERVICE"] = "TandemAI-test"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

import free_models as fm  # noqa: E402
import llm  # noqa: E402
import secrets_store  # noqa: E402
import settings  # noqa: E402
from monitor import bus  # noqa: E402

secrets_store.get_key = lambda pid: "k"               # no real keychain in this test
llm._backoff_delay = lambda attempt, err: 0.01

DOWN, GOOD, BUSY = "nvidia/nemotron-3-ultra-550b:free", "nvidia/nemotron-lightning:free", "z-ai/glm-5.3:free"


def entry(mid, price="0", ctx=1_000_000, tools=True, out="text"):
    return {"id": mid, "context_length": ctx, "pricing": {"prompt": price, "completion": price},
            "supported_parameters": ["tools"] if tools else [],
            "architecture": {"input_modalities": ["text"], "output_modalities": [out]}}


CATALOG = [entry(DOWN), entry(GOOD), entry(BUSY), entry("paid/best-glm-5", "0.001"), entry("zero/price-only"),
           entry("tricky/glm-5:free", "0.002"), entry("tiny/chat-3b:free"), entry("small/ctx-glm-5:free", ctx=4000),
           entry("pic/glm-5:free", out="image"), entry("notools/glm-5:free", tools=False), entry("~z-ai/glm-latest:free")]
answers = {DOWN: 404, BUSY: 429, "paid/gone": 404}
hits = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def reply(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self): self.reply(200, {"data": CATALOG})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = body["model"]
        hits.append(model)
        code = answers.get(model, 200)
        if code != 200:
            return self.reply(code, {"error": {"message": "Provider returned error"}})
        if body.get("stream"):
            ev = {"choices": [{"delta": {"content": "fine"}, "finish_reason": "stop"}],
                  "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
            return self.reply(200, f"data: {json.dumps(ev)}\n\ndata: [DONE]\n\n".encode(), "text/event-stream")
        self.reply(200, {"choices": [{"message": {"content": "fine"}, "finish_reason": "stop"}]})


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}/v1"
S = settings.get()
S.set_provider("openrouter", enabled=True, base_url=base)
S.set_provider("groq", enabled=True, base_url=base)


def ask(model, **role):
    hits.clear()
    while not bus.q.empty():
        bus.q.get()
    notes = []
    S.set_role("planner", **{"provider": "openrouter", "model": model, "retries": 0, "fallback_provider": "",
                             "fallback_model": "", **role})
    r = llm.call_role("planner", "x", notify=notes.append)
    evs = []
    while not bus.q.empty():
        evs.append(bus.q.get())
    return r, notes, [e for e in evs if e["type"] == "fallback"]


# who may stand in: free by name AND price, text output, enough room; tools for the Coder; tiny models last
subs = fm.substitutes("openrouter", DOWN, "coder", 64_000)
assert subs == [BUSY, GOOD, "tiny/chat-3b:free"], subs
assert "notools/glm-5:free" in fm.substitutes("openrouter", DOWN, "planner", 64_000)
assert fm.substitutes("openrouter", "paid/gone") == []

# the switch: busy ones are skipped, the user is told, the provider is not put on hold
CATALOG[:] = [m for m in CATALOG if m["id"] != "notools/glm-5:free"]
fm._lists.clear()
r, notes, evs = ask(DOWN)
assert r.get("response") == "fine" and r["model"] == GOOD and hits == [DOWN, BUSY, GOOD], (r, hits)
assert len(evs) == 1 and evs[0]["free"] and evs[0]["to"].endswith(GOOD) and any("also free" in n for n in notes)
assert not llm.cooling("openrouter")
assert S.role("planner")["model"] == DOWN, "the saved choice is not changed"

# next call goes straight to the stand-in, without another notice; later the chosen model is tried again
r, notes, evs = ask(DOWN)
assert hits == [GOOD] and not evs, (hits, evs)
fm._swaps.clear(); answers.pop(DOWN)
r, _, _ = ask(DOWN)
assert hits == [DOWN] and r["model"] == DOWN
answers[DOWN] = 404

# a paid model that is gone is an error, never a silent switch
r, _, evs = ask("paid/gone")
assert "error" in r and hits == ["paid/gone"] and not evs

# the user's own fallback comes first
r, _, evs = ask(DOWN, fallback_provider="groq", fallback_model="mine")
assert hits == [DOWN, "mine"] and r["provider"] == "groq" and not evs[0]["free"]

# nothing free answers: the card names the chosen model, and no paid model was touched
answers.update({GOOD: 404, "tiny/chat-3b:free": 404})
r, _, evs = ask(DOWN)
assert r["error_card"]["model"] == DOWN and r["error_card"]["status"] == 404 and len(r["error_card"]["tried"]) == 4 and not evs
assert not {"paid/best-glm-5", "zero/price-only", "tricky/glm-5:free"} & set(hits)
answers.pop(GOOD); answers.pop("tiny/chat-3b:free")

# ── the Claude Code proxy ──
from coding_engine import config as ce  # noqa: E402
from coding_engine.monitor_bridge import MonitorBridge  # noqa: E402
from proxy import config as proxy_config  # noqa: E402
from proxy.server import create_app  # noqa: E402

proxy_config._keyring_get = lambda entry: "k"

up = {"provider": "openrouter", "host": "127.0.0.1", "port": srv.server_port, "scheme": "http", "path": "/v1", "model": DOWN}
assert ce.write_proxy_upstream(up)["free_models"] == [BUSY, GOOD, "tiny/chat-3b:free"]
assert ce.proxy_upstream({**up, "model": "paid/gone"})["free_models"] == []
app = create_app(token_fn=lambda: "tok")


async def message(stream):
    hits.clear()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=20) as c:
        return await c.post("/v1/messages", headers={"x-api-key": "tok"}, json={
            "model": DOWN, "max_tokens": 50, "stream": stream, "messages": [{"role": "user", "content": "hi"}]})

for stream in (True, False):
    r = asyncio.run(message(stream))
    assert r.status_code == 200 and "fine" in r.text, r.text
    assert hits == ([DOWN, BUSY, GOOD] if stream else [BUSY, GOOD]), hits        # the 404 is remembered
evs = app.state.reqlog.since(0)
assert [e["upstream_model"] for e in evs if e["kind"] == "request_end"] == [GOOD, GOOD]
while not bus.q.empty():
    bus.q.get()
bridge = MonitorBridge("t", None)
for e in evs:
    bridge.proxy_event(e)
told = []
while not bus.q.empty():
    told.append(bus.q.get())
assert [(e["frm"], e["to"], e["free"]) for e in told if e["type"] == "fallback"] == [(DOWN, GOOD, True)], "told once"

ce.write_proxy_upstream({**up, "model": "paid/gone"})
time.sleep(0.02)
r = asyncio.run(message(True))
assert r.status_code == 404 and hits == ["paid/gone"], (r.status_code, hits)
# ── a model missing from the list is tried before it is called gone (connection test and pre-build check) ──
async def check(model, probe):
    ce.write_proxy_upstream({**up, "model": model})
    time.sleep(0.02)
    hits.clear()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=20) as c:
        return (await c.post("/tandem/test" + ("?probe=1" if probe else ""), headers={"x-api-key": "tok"})).json()

answers.update({"hidden/gone:free": 404, "hidden/busy:free": 429})
for probe in (True, False):
    r = asyncio.run(check("hidden/works:free", probe))
    assert r["ok"] and r["model_found"] is False and "it answered" in r["message"] and hits == ["hidden/works:free"], r
    r = asyncio.run(check("hidden/gone:free", probe))
    assert not r["ok"] and r["status"] == 404 and "test request to it failed" in r["message"], r
    r = asyncio.run(check("hidden/busy:free", probe))
    assert not r["ok"] and r["error_type"] == "rate_limit_error", r          # the real reason, not "not found"
r = asyncio.run(check(GOOD, False))
assert r["ok"] and r["model_found"] and hits == [], "a listed model costs no request before a build"

# the pre-build check itself: an unlisted model that answers is kept, one that is gone is replaced
from coding_engine import claude_code_backend as ccb  # noqa: E402
be = ccb.ClaudeCodeBackend()
be.preflight_basic = lambda ws: {}
ccb.proxy_manager.ensure_running = lambda: {}


def through_app(probe=False):
    return asyncio.run(check(json.loads(proxy_config.UPSTREAM_FILE.read_text(encoding="utf-8"))["model"], probe))


ccb.proxy_manager.test = through_app
for chosen, used in (("hidden/works:free", "hidden/works:free"), ("hidden/gone:free", GOOD)):
    answers.pop(BUSY, None) if chosen == "hidden/gone:free" else None
    S.set_coding_engine(upstream={**up, "model": chosen})
    got = be.preflight(tmp)["upstream"]["model"]
    assert got == (used if used != GOOD else fm.substitutes("openrouter", chosen, "coder", ce.MIN_CONTEXT)[0]), got
    assert S.coding_engine()["upstream"]["model"] == chosen
S.set_coding_engine(upstream={**up, "model": "hidden/busy:free"})
try:
    be.preflight(tmp)
    raise SystemExit("a failing model must stop the build")
except ccb.BackendError as e:
    assert e.kind != "model_not_found" and "429" in e.message, (e.kind, e.message)
srv.shutdown()
print("free switch tests passed")
