"""While the proxy buffers a tool call, the Agent window must say what is being written, not "loading model".

Run: python tests/test_proxy_progress.py      (also collected by pytest)
"""
import asyncio
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# imported inside the tests: other test files point the settings folder at a temp dir before Tandem's modules
# load, and an import here (at collection time) would load them first


def _chunk(delta):
    return "data: " + json.dumps({"choices": [{"delta": delta}]})


def _run(lines):
    from proxy import streaming
    async def gen():
        for l in lines:
            yield l
    async def go():
        return [e async for e in streaming.openai_to_anthropic_sse(gen(), "m", {"id": "req_1"})]
    return asyncio.run(go())


def test_stream_reports_thinking_then_the_file_being_written():
    from proxy import streaming
    seen = []
    old, old_every = streaming.PROGRESS, streaming.PROGRESS_EVERY
    streaming.PROGRESS, streaming.PROGRESS_EVERY = (lambda rec, info: seen.append(dict(info))), 0
    try:
        args = json.dumps({"file_path": "C:\\ws\\src\\pages\\Team.jsx", "content": "a\nb\nc\nd"})
        parts = [args[:30], args[30:60], args[60:]]
        lines = [_chunk({"reasoning_content": "Let me write the team page."})]
        lines.append(_chunk({"tool_calls": [{"index": 0, "id": "t1", "function": {"name": "Write", "arguments": parts[0]}}]}))
        lines += [_chunk({"tool_calls": [{"index": 0, "function": {"arguments": p}}]}) for p in parts[1:]]
        lines += ["data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}), "data: [DONE]"]
        out = _run(lines)
    finally:
        streaming.PROGRESS, streaming.PROGRESS_EVERY = old, old_every
    assert seen[0]["phase"] == "thinking" and seen[0]["chars"] > 0, seen
    tools = [s for s in seen if s["phase"] == "tool"]
    assert tools and all(t["name"] == "Write" for t in tools)
    assert tools[-1]["path"] == "C:\\ws\\src\\pages\\Team.jsx" and tools[-1]["lines"] == 3, tools[-1]
    assert any('"tool_use"' in e for e in out)                    # the call itself still goes out whole


def _capture(run):
    from proxy import streaming
    seen, old, every = [], streaming.PROGRESS, streaming.PROGRESS_EVERY
    streaming.PROGRESS, streaming.PROGRESS_EVERY = (lambda rec, info: seen.append(dict(info))), 0
    try:
        out = run()
    finally:
        streaming.PROGRESS, streaming.PROGRESS_EVERY = old, every
    return seen, out


CODE = 'a = "x\\\\y"\n\tcaf\u00e9 \U0001f600 {"content": "no"}\nend\n'


def test_code_arrives_piece_by_piece_and_adds_up():
    calls = [("Write", {"file_path": "a.py", "content": CODE}),
             ("Edit", {"file_path": "b.py", "old_string": '"new_string": "old"', "new_string": CODE + "2"})]
    for size in (1, 7):                       # one character at a time cuts every escape in half
        lines = []
        for i, (name, inp) in enumerate(calls):
            args = json.dumps(inp)
            lines.append(_chunk({"tool_calls": [{"index": i, "id": f"t{i}", "function": {"name": name, "arguments": ""}}]}))
            lines += [_chunk({"tool_calls": [{"index": i, "function": {"arguments": args[k:k + size]}}]})
                      for k in range(0, len(args), size)]
        seen, _ = _capture(lambda: _run(lines + ["data: [DONE]"]))
        for i, (_, inp) in enumerate(calls):
            got = ""
            for s in seen:
                if s.get("call") == i and s.get("code"):
                    assert s["code_at"] == len(got)
                    got += s["code"]
            assert got == (inp.get("content") or inp["new_string"]), got
        assert sum(1 for s in seen if s.get("code")) > 5


def test_anthropic_providers_show_code_too():
    from proxy import model_client
    args = json.dumps({"file_path": "a.py", "content": CODE})
    evs = [{"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t", "name": "Write"}}]
    evs += [{"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": args[k:k + 5]}}
            for k in range(0, len(args), 5)] + [{"type": "content_block_stop", "index": 1}]
    sent = ["data: " + json.dumps(e) for e in evs]

    class Resp:
        status_code = 200
        async def aiter_lines(self):
            for l in sent:
                yield l
        async def aclose(self):
            pass

    class Client:
        def build_request(self, *a, **k):
            return None
        async def send(self, *a, **k):
            return Resp()

    async def go():
        ad = model_client.AnthropicAdapter({"base_url": "https://x.invalid/v1", "model": "m"}, "k", Client())
        return [l async for l in await ad.open_stream({"messages": []}, {"id": "r"})]
    seen, out = _capture(lambda: asyncio.run(go()))
    assert "".join(s.get("code") or "" for s in seen) == CODE
    assert out == [l + "\n" for l in sent]                       # what Claude Code receives is untouched


def test_bridge_sends_live_code_then_the_finished_text_or_cut():
    from coding_engine.monitor_bridge import MonitorBridge
    got = []
    b = MonitorBridge("t", SimpleNamespace(current_workspace_path="C:\\ws", engine_code=lambda **k: got.append(k),
                                           log_tool_call=lambda *a: None))
    p = {"kind": "progress", "phase": "tool", "id": "r1", "name": "Write", "path": "C:\\ws\\a.py"}
    b.proxy_event({**p, "call": 0, "code": "ab", "code_at": 0})
    b.proxy_event({**p, "call": 0, "code": "cd", "code_at": 2})
    b.proxy_event({**p, "call": 1, "path": "C:\\ws\\b.py", "code": "zz", "code_at": 0})
    b.proxy_event({"kind": "request_end", "id": "r1", "status": "ok", "tool_calls": ["Write"], "discarded_tool_calls": ["Write"]})
    b._tool_start({"id": "x", "name": "Write", "input": {"file_path": "C:/ws/a.py", "content": "abcd"}}, None)
    b._tool_start({"id": "y", "name": "Edit", "input": {"file_path": "C:/ws/c.py", "new_string": "q"}}, None)
    assert [(g["key"], g["path"], g["state"], g["text"]) for g in got] == [
        ("r1:0", "a.py", "live", "ab"), ("r1:0", "a.py", "live", "cd"), ("r1:1", "b.py", "live", "zz"),
        ("r1:1", "b.py", "cut", ""), ("r1:0", "a.py", "done", "abcd"), ("y", "c.py", "done", "q")], got
    assert not b._live
    got.clear()                                                  # the call ran before its pieces were polled
    b._tool_start({"id": "z", "name": "Write", "input": {"file_path": "C:/ws/d.py", "content": "abc"}}, None)
    late = {**p, "id": "r2", "call": 0, "path": "C:\\ws\\d.py"}
    b.proxy_event({**late, "path": ""})
    b.proxy_event({**late, "code": "abc", "code_at": 0})
    b.proxy_event({**late, "code": "", "code_at": 3})
    assert [g["state"] for g in got] == ["done"], got
    b.proxy_event({"kind": "request_start", "id": "r3"})
    b.proxy_event({**late, "id": "r3", "code": "new", "code_at": 0})        # a later rewrite shows again
    assert got[-1]["key"] == "r3:0" and got[-1]["state"] == "live"
    n = len(got)
    b.proxy_event({**late, "id": "r3", "code": "new", "code_at": 0})        # read twice: not shown twice
    b.proxy_event({**late, "id": "r3", "code": "ew!", "code_at": 1})
    assert "".join(g["text"] for g in got[n:]) == "!", got[n:]


def test_no_hook_no_change():
    from proxy import streaming
    old = streaming.PROGRESS
    streaming.PROGRESS = None
    try:
        out = _run([_chunk({"content": "hi"}), "data: [DONE]"])
    finally:
        streaming.PROGRESS = old
    assert any("text_delta" in e for e in out)


def test_bridge_shows_progress_in_the_activity_card():
    from coding_engine.monitor_bridge import MonitorBridge
    calls = []
    ui = SimpleNamespace(current_workspace_path="C:\\ws",
                         engine_activity=lambda phase, detail="": calls.append((phase, detail)))
    b = MonitorBridge("t", ui)
    b.turns = 4
    b.proxy_event({"kind": "request_start", "id": "r"})
    b.proxy_event({"kind": "progress", "phase": "thinking", "chars": 1234})
    b.proxy_event({"kind": "progress", "phase": "tool", "name": "Write", "path": "C:\\ws\\src\\pages\\Team.jsx",
                   "lines": 83})
    b.proxy_event({"kind": "progress", "phase": "tool", "name": "Edit", "path": "C:/ws/src/App.jsx"})
    assert calls == [("loading", "turn 4 · loading model to GPU memory"),
                     ("thinking", "turn 4 · thinking · 1.2k chars"),
                     ("coding", "turn 4 · writing src/pages/Team.jsx · 84 lines"),
                     ("coding", "turn 4 · editing src/App.jsx")], calls


if __name__ == "__main__":
    test_stream_reports_thinking_then_the_file_being_written()
    test_no_hook_no_change()
    test_bridge_shows_progress_in_the_activity_card()
    test_code_arrives_piece_by_piece_and_adds_up()
    test_anthropic_providers_show_code_too()
    test_bridge_sends_live_code_then_the_finished_text_or_cut()
    print("proxy progress tests passed")
