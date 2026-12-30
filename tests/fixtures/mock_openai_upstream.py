"""A scripted OpenAI-compatible upstream (stand-in for llama-server) for proxy / Claude Code tests.

    python tests/fixtures/mock_openai_upstream.py <port> [mode]

Behaviour per request (POST /v1/chat/completions):
  * no tools in the request              -> a short text reply ("OK")
  * tools, and the last message is user  -> a Write tool call that creates hello.txt (then Bash to cat it)
  * tools, last message is a tool result -> next scripted call, then a final text reply
Modes: normal | notools (400 like llama-server without --jinja) | ctx (context overflow) | slow (3 s delay
before the first token) | broken (stream breaks off mid tool call) | hang (never answers).
Every request body is appended to MockUpstream.requests for assertions.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "mock-coder"


def tool_names(body):
    return [t.get("function", {}).get("name") for t in body.get("tools") or []]


SCRIPTS = {
    # edit an existing file: Claude Code requires a Read before an Edit
    "edit": [("Read", {"file_path": "app.py"}),
             ("Edit", {"file_path": "app.py", "old_string": "VALUE = 'old'", "new_string": "VALUE = 'new'"})],
    # try to leave the workspace: must be refused by Tandem, the file must not appear
    "escape": [("Write", {"file_path": "{OUTSIDE}", "content": "escaped\n"})],
    # a page whose images are made up (a 404 photo id, a placeholder service, a missing local file)
    "badimg": [("Skill", {"skill": "ui-ux-pro-max"}),
               ("Write", {"file_path": "index.html", "content":
                          '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Trips</title></head>'
                          '<body><main><img src="https://images.unsplash.com/photo-0000000000000-deadbeef0000'
                          '?w=800" alt="Santorini, Greece" width="800" height="600">'
                          '<img src="https://via.placeholder.com/400" alt="Kyoto temple" width="400" height="300">'
                          '<img src="images/banff.jpg" alt="Banff, Canada" width="800" height="600">'
                          '</main></body></html>'})],
    # writes a page before loading the design skill (refused by Tandem), loads it, then writes again
    "skillgate": [("Write", {"file_path": "index.html", "content": "<!doctype html><title>early</title>"}),
                  ("Skill", {"skill": "ui-ux-pro-max"}),
                  ("Write", {"file_path": "index.html", "content":
                             '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Cafe</title></head>'
                             '<body><main><h1>Cafe</h1><div style="display:flex;overflow-x:auto;height:80px">'
                             '<div style="flex:0 0 3000px;height:60px">wide</div></div></main></body></html>'})],
    # a destructive command: needs the user's approval
    "rmrf": [("Bash", {"command": "rm -rf build", "description": "Delete the build folder"})],
}


def plan_reply(body, mode, outside=""):
    """(text, tool_calls) for this request."""
    msgs = body.get("messages") or []
    names = tool_names(body)
    if not names:
        return "OK", []
    n_results = sum(1 for m in msgs if m.get("role") == "tool")
    last = msgs[-1] if msgs else {}
    # a fix round: Tandem sent its findings back; fix hello.txt once, then report
    fix_at = max((i for i, m in enumerate(msgs) if m.get("role") == "user"
                  and "Tandem checked your work" in str(m.get("content"))), default=-1)
    if fix_at >= 0:
        if not any(m.get("role") == "tool" for m in msgs[fix_at + 1:]):
            return "", [{"name": "Write", "arguments": json.dumps({"file_path": "hello.txt", "content": "fixed\n"})}]
        return "Fixed hello.txt.", []
    if mode == "agents":                         # starts a backend and a frontend subagent side by side
        system = " ".join(str(m.get("content")) for m in msgs if m.get("role") == "system")
        for mark, path in (("You write production Node.js backends", "server/app.js"),
                           ("You write polished, accessible React", "src/App.jsx")):
            if mark in system:
                if n_results:
                    return f"Wrote {path}. Nothing open.", []
                return "", [{"name": "Write", "arguments": json.dumps({"file_path": path, "content": "// " + path + "\n" * 3})}]
        if n_results:
            return "Both parts are written.", []
        tool = "Agent" if "Agent" in names else "Task"
        return "Splitting the work.", [{"name": tool, "arguments": json.dumps(
            {"description": d, "subagent_type": t, "prompt": f"Write the {t}."})}
            for t, d in (("backend", "Write the API"), ("frontend", "Write the pages"))]
    if mode == "livecode":
        if n_results:
            return "Created app.py.", []
        return "", [{"name": "Write", "arguments": json.dumps({"file_path": "app.py", "content": "".join(
            f'print("line {i} \u2713")\n' for i in range(120))})}]
    if mode in ("stall", "stall_once"):          # ends its turn without writing anything (stall_once: until asked again)
        asked = any(m.get("role") == "user" and "without creating or changing any file" in str(m.get("content"))
                    for m in msgs)
        if mode == "stall" or not asked:
            return "No tool returned any result, so I am done.", []
        if n_results:
            return "Created hello.txt.", []
        return "", [{"name": "Write", "arguments": json.dumps({"file_path": "hello.txt", "content": "hi\n"})}]
    if mode in ("bgshell", "bgqueued"):          # ends its turn while (or just after) a background command runs, like npm install
        told = any(m.get("role") == "user" and "<task-notification>" in str(m.get("content")) for m in msgs)
        if not n_results:
            return "", [{"name": "Bash", "arguments": json.dumps({
                "command": "sleep 4 && echo ok" if mode == "bgshell" else "sleep 1 && echo ok",
                "description": "Install packages", "run_in_background": True})}]
        if not told:
            time.sleep(3 if mode == "bgqueued" else 0)
            return "The install runs in the background.", []
        if n_results == 1:
            return "", [{"name": "Write", "arguments": json.dumps({"file_path": "hello.txt", "content": "after install\n"})}]
        return ("Paused as requested." if "STOP" in str(msgs) else "Created hello.txt."), []
    if mode == "busy":                           # overloaded after the first file, until the session is resumed
        if n_results < 2:
            name = ("one.txt", "two.txt")[n_results]
            return "", [{"name": "Write", "arguments": json.dumps({"file_path": name, "content": name + "\n"})}]
        return "Both files are written.", []
    if mode == "asker":                          # stops halfway with a multiple-choice question until told to go on
        go = sum(1 for m in msgs if m.get("role") == "user" and "Nobody can answer questions" in str(m.get("content")))
        if n_results == 0 or (go and n_results == 1):
            name = "one.txt" if n_results == 0 else "two.txt"
            return "", [{"name": "Write", "arguments": json.dumps({"file_path": name, "content": name + "\n"})}]
        if not go:
            return "one.txt is written.\n\nHow would you like to continue?\n\nA. **Write two.txt** (recommended)\nB. Stop here", []
        return "Both files are written.", []
    if mode in SCRIPTS:
        script = SCRIPTS[mode]
        if n_results < len(script):
            name, args = script[n_results]
            args = {k: (v.replace("{OUTSIDE}", outside) if isinstance(v, str) else v) for k, v in args.items()}
            return "", [{"name": name, "arguments": json.dumps(args)}]
        return f"Finished the {mode} script.", []
    if last.get("role") != "tool" and n_results == 0:
        if "Write" in names:
            return "I'll create the file.", [{"name": "Write", "arguments": json.dumps(
                {"file_path": "hello.txt", "content": "hello from the mock model\n"})}]
        return "No Write tool available.", []
    if n_results == 1 and "Bash" in names:
        return "", [{"name": "Bash", "arguments": json.dumps({"command": "echo mock-bash-ran",
                                                             "description": "Print a marker"})}]
    return "Done: created hello.txt and ran a command.", []


class Handler(BaseHTTPRequestHandler):
    server_version = "MockLlama/1.0"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        d = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_GET(self):
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            return self._json(200, {"object": "list", "data": [{"id": MODEL, "object": "model"}]})
        if self.path == "/health":
            return self._json(200, {"status": "ok"})
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        srv = self.server
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        srv.requests.append({"body": body, "auth": self.headers.get("Authorization")})
        mode = srv.mode
        if not self.path.endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "File Not Found"}})
        if srv.require_key and self.headers.get("Authorization") != f"Bearer {srv.require_key}":
            return self._json(401, {"error": {"message": "Invalid API Key", "type": "authentication_error"}})
        if body.get("model") != MODEL:
            return self._json(404, {"error": {"message": f"model '{body.get('model')}' not found"}})
        if mode == "notools" and body.get("tools"):
            return self._json(500, {"error": {"code": 500, "message": "tools param requires --jinja flag",
                                              "type": "server_error"}})
        if mode == "ctx":
            return self._json(400, {"error": {"code": 400, "type": "exceed_context_size_error",
                                              "message": "the request exceeds the available context size, try "
                                                         "increasing it (n_prompt_tokens 70000, n_ctx 65536)"}})
        if mode == "busy" and any(m.get("role") == "tool" for m in body.get("messages") or []) and \
                "cut off because the model service was busy" not in json.dumps(body.get("messages")):
            return self._json(503, {"error": {"message": "The service is busy right now; retry in a few seconds"}})
        if mode == "hang":
            time.sleep(600)
            return
        text, calls = plan_reply(body, mode, getattr(srv, "outside", ""))
        n_in = sum(len(json.dumps(m)) for m in body.get("messages") or []) // 4
        if not body.get("stream"):
            msg = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = [{"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                                      "function": {"name": c["name"], "arguments": c["arguments"]}}
                                     for i, c in enumerate(calls)]
            return self._json(200, {"id": "cmpl-1", "object": "chat.completion", "model": MODEL,
                                    "choices": [{"index": 0, "message": msg,
                                                 "finish_reason": "tool_calls" if calls else "stop"}],
                                    "usage": {"prompt_tokens": n_in, "completion_tokens": 7, "total_tokens": n_in + 7}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def send(obj):
            self.wfile.write(f"data: {json.dumps(obj)}\n\n".encode())
            self.wfile.flush()

        if mode == "slow":
            time.sleep(3)
        if mode == "drip":                       # one token every 0.3 s for a minute: a long generation
            try:
                base = {"id": "cmpl-3", "object": "chat.completion.chunk", "model": MODEL}
                for i in range(200):
                    send(dict(base, choices=[{"index": 0, "delta": {"content": f"t{i} "}}]))
                    time.sleep(0.3)
                srv.drip_finished = True
            except (BrokenPipeError, ConnectionResetError, OSError):
                srv.client_gone = True           # the proxy closed the connection: generation stops
            return
        try:
            base = {"id": "cmpl-2", "object": "chat.completion.chunk", "model": MODEL}
            send(dict(base, choices=[{"index": 0, "delta": {"role": "assistant"}}]))
            for piece in [text[i:i + 6] for i in range(0, len(text), 6)]:
                send(dict(base, choices=[{"index": 0, "delta": {"content": piece}}]))
            for i, c in enumerate(calls):
                args = c["arguments"]
                send(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": i, "id": f"call_{uuid.uuid4().hex[:12]}",
                     "type": "function", "function": {"name": c["name"], "arguments": ""}}]}}]))
                if mode == "livecode" and c["name"] == "Write":     # a file written at a readable speed
                    for k in range(0, len(args), 40):
                        send(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": i, "function": {
                            "arguments": args[k:k + 40]}}]}}]))
                        time.sleep(0.05)
                    continue
                half = len(args) // 2
                send(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": i, "function": {
                    "arguments": args[:half]}}]}}]))
                if mode == "broken":
                    self.wfile.flush()
                    self.connection.shutdown(2)
                    return
                send(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": i, "function": {
                    "arguments": args[half:]}}]}}]))
            send(dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": "tool_calls" if calls else "stop"}]))
            send(dict(base, choices=[], usage={"prompt_tokens": n_in, "completion_tokens": 9, "total_tokens": n_in + 9}))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class MockUpstream:
    def __init__(self, port=0, mode="normal", require_key=""):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.httpd.mode = mode
        self.httpd.require_key = require_key
        self.httpd.requests = []
        self.httpd.client_gone = False
        self.httpd.drip_finished = False
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def requests(self):
        return self.httpd.requests

    def set_mode(self, mode):
        self.httpd.mode = mode

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9931
    m = MockUpstream(port, sys.argv[2] if len(sys.argv) > 2 else "normal").start()
    print(f"mock upstream on {m.base_url}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        m.stop()
