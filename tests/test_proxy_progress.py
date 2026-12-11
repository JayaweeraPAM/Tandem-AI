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
    print("proxy progress tests passed")
