"""Streaming: OpenAI chat-completion SSE  ->  Anthropic Messages SSE.

Rules learned from running Claude Code against local models:
  * text is forwarded the moment it arrives;
  * tool-call arguments are buffered and forwarded only once they form one complete JSON object (a call
    cut off by the output cap would otherwise reach Claude Code as unparseable input);
  * a `ping` goes out whenever nothing else has for PING_EVERY seconds (prompt processing on a local
    model can take minutes before the first token; an idle socket looks dead to the client);
  * errors after the 200 header are reported as an Anthropic `error` event, never as silence;
  * JSON is ASCII-escaped so U+2028 and friends cannot split an SSE data line.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import AsyncIterator, Callable, Dict, Optional

import adverts

from .anthropic_adapter import (discarded_notice, new_message_id, new_tool_id, parse_tool_arguments,
                                stop_reason, usage_from_openai)

PING_EVERY = 5.0
PROGRESS_EVERY = 0.3
# set by proxy/server.create_app: (record, info) -> publish a "progress" event. Tool-call arguments and reasoning
# are buffered here until the reply ends, so without it the client cannot tell "waiting for the first token"
# from "writing a 300-line file".
PROGRESS: Optional[Callable[[dict, dict], None]] = None
_PATH_RX = re.compile(r'"(?:file_path|path|notebook_path)"\s*:\s*"((?:[^"\\]|\\.)*)"')


# the argument that holds the code, per writing tool
_CODE_KEY = {"Write": "content", "Edit": "new_string", "MultiEdit": "new_string", "NotebookEdit": "new_source"}
_STR = r'((?:[^"\\]|\\u[0-9a-fA-F]{4}|\\[^u])*)'


def partial_code(name: str, args: str) -> str:
    """The code inside a tool call that is still arriving: the arguments are unfinished JSON, so the string is
    decoded as far as it goes (never half an escape). A quote inside another argument is escaped, so the key
    cannot match there. Only ever grows, which lets the caller send what is new."""
    key = _CODE_KEY.get(name or "")
    if not key:
        return ""
    out = []
    for m in re.finditer(r'"' + key + r'"\s*:\s*"' + _STR, args or ""):
        try:
            s = json.loads('"' + m.group(1) + '"', strict=False)
        except ValueError:
            continue
        if s and 0xD800 <= ord(s[-1]) <= 0xDBFF:                # half of a surrogate pair (an emoji)
            s = s[:-1]
        out.append(s)
    return "\n\n".join(out)


def tool_progress(name: str, args: str) -> dict:
    """What a tool call being streamed is doing so far: its name, the file it targets, lines written."""
    info = {"phase": "tool", "name": name or "", "chars": len(args or "")}
    m = _PATH_RX.search(args or "")
    if m:
        try:
            info["path"] = json.loads('"' + m.group(1) + '"')
        except ValueError:
            info["path"] = m.group(1)
    info["lines"] = (args or "").count("\\n")
    return info


def call_progress(record: dict, tools: "ToolCallBuffer", index: int, state: dict, force: bool = False) -> None:
    """Publish what call `index` has written since the last time: {..., call, code, code_at}. The arguments are
    only parsed when a report is due (once per token would cost quadratic time on a long file)."""
    c = tools.calls.get(index)
    if PROGRESS is None or not c or (not force and time.monotonic() - state.get("t", 0.0) < PROGRESS_EVERY):
        return
    info = tool_progress(c["name"] or "", c["args"])
    info["call"] = index
    code, sent = partial_code(c["name"] or "", c["args"]), c.get("sent", 0)
    if len(code) > sent:
        info["code"], info["code_at"] = code[sent:], sent
        c["sent"] = len(code)
    _progress(record, info, state, force=True)


def _progress(record: dict, info: dict, state: dict, force: bool = False) -> None:
    if PROGRESS is None:
        return
    now = time.monotonic()
    if not force and now - state.get("t", 0.0) < PROGRESS_EVERY:
        return
    state["t"] = now
    try:
        PROGRESS(record, info)
    except Exception:
        pass


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True)}\n\n"


def sse_error(kind: str, message: str) -> str:
    return sse("error", {"type": "error", "error": {"type": kind, "message": message}})


class ToolCallBuffer:
    """Accumulates streamed tool-call fragments by index."""

    def __init__(self):
        self.calls: Dict[int, dict] = {}

    def feed(self, d: dict) -> int:
        """Returns the index of the call this fragment belongs to."""
        i = d.get("index", len(self.calls))
        c = self.calls.setdefault(i, {"id": None, "name": None, "args": ""})
        if d.get("id"):
            c["id"] = d["id"]
        fn = d.get("function") or {}
        if fn.get("name"):
            c["name"] = fn["name"]
        if fn.get("arguments"):
            a = fn["arguments"]
            c["args"] += a if isinstance(a, str) else json.dumps(a)
        return i

    def finalize(self):
        done, discarded = [], []
        for i in sorted(self.calls):
            c = self.calls[i]
            if not c["name"]:
                if c["args"].strip():
                    discarded.append(None)
                continue
            parsed = parse_tool_arguments(c["args"].strip())
            if parsed is None:
                discarded.append(c["name"])
                continue
            done.append({"id": c["id"] or new_tool_id(), "name": c["name"], "input": parsed})
        return done, discarded


async def _pump(lines: AsyncIterator[str], q: asyncio.Queue):
    try:
        async for line in lines:
            await q.put(("line", line))
        await q.put(("eof", None))
    except asyncio.CancelledError:
        raise
    except Exception as e:                     # connection dropped mid-stream
        await q.put(("exc", e))


async def openai_to_anthropic_sse(lines: AsyncIterator[str], requested_model: str, record: dict,
                                  on_first_token: Optional[Callable[[], None]] = None,
                                  is_disconnected: Optional[Callable] = None) -> AsyncIterator[str]:
    """Yields Anthropic SSE strings. `record` (the proxy request log entry) is updated in place with
    ttft, usage, tool calls, stop reason and errors, so the Model Monitor can show what really happened."""
    t0 = time.monotonic()
    msg_id = new_message_id()
    yield sse("message_start", {"type": "message_start", "message": {
        "id": msg_id, "type": "message", "role": "assistant", "model": requested_model, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 0, "output_tokens": 0}}})
    q: asyncio.Queue = asyncio.Queue()
    reader = asyncio.ensure_future(_pump(lines, q))
    idx = -1                                    # index of the last opened content block
    text_open = False
    tools = ToolCallBuffer()
    finish = None
    tin = tout = None
    usage_src = ""
    reasoning_chars = text_chars = 0
    last_out = time.monotonic()
    error = None
    prog: dict = {}
    cur = None                                  # the tool call being written
    ads = adverts.StreamFilter()
    try:
        while True:
            try:
                kind, item = await asyncio.wait_for(q.get(), timeout=PING_EVERY)
            except asyncio.TimeoutError:
                if is_disconnected is not None and await is_disconnected():
                    record["status"] = "cancelled"
                    record["error"] = "client disconnected"
                    return
                yield sse("ping", {"type": "ping"})
                last_out = time.monotonic()
                continue
            if kind == "eof":
                break
            if kind == "exc":
                error = f"the upstream stream broke off: {item}"
                break
            line = (item or "").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except ValueError:
                record["malformed_chunks"] = record.get("malformed_chunks", 0) + 1
                continue
            if isinstance(chunk.get("error"), (dict, str)):          # some servers stream an error object
                e = chunk["error"]
                error = e.get("message") if isinstance(e, dict) else str(e)
                break
            a, b, src = usage_from_openai(chunk)
            if src:
                tin, tout, usage_src = a, b, src
            for ch in chunk.get("choices") or []:
                delta = ch.get("delta") or {}
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
                r = delta.get("reasoning_content") or delta.get("reasoning")
                if r:
                    reasoning_chars += len(r)
                    first = record.get("ttft_ms") is None
                    if first:
                        record["ttft_ms"] = int((time.monotonic() - t0) * 1000)
                        if on_first_token:
                            on_first_token()
                    _progress(record, {"phase": "thinking", "chars": reasoning_chars}, prog, force=first)
                txt = delta.get("content")
                if txt:
                    first = record.get("ttft_ms") is None
                    if first:
                        record["ttft_ms"] = int((time.monotonic() - t0) * 1000)
                        if on_first_token:
                            on_first_token()
                    _progress(record, {"phase": "text", "chars": text_chars + len(txt)}, prog, force=first)
                    text_chars += len(txt)
                    txt = ads.feed(txt)
                if txt:
                    if not text_open:
                        idx += 1
                        text_open = True
                        yield sse("content_block_start", {"type": "content_block_start", "index": idx,
                                                          "content_block": {"type": "text", "text": ""}})
                    yield sse("content_block_delta", {"type": "content_block_delta", "index": idx,
                                                      "delta": {"type": "text_delta", "text": txt}})
                    last_out = time.monotonic()
                for tc in delta.get("tool_calls") or []:
                    if record.get("ttft_ms") is None:
                        record["ttft_ms"] = int((time.monotonic() - t0) * 1000)
                        if on_first_token:
                            on_first_token()
                    i = tools.feed(tc)
                    if i != cur:
                        call_progress(record, tools, cur, prog, force=True)      # the end of the call before
                    call_progress(record, tools, i, prog, force=i != cur)
                    cur = i
            if time.monotonic() - last_out >= PING_EVERY:
                yield sse("ping", {"type": "ping"})
                last_out = time.monotonic()
    finally:
        if not reader.done():
            reader.cancel()
            try:
                await reader
            except (asyncio.CancelledError, Exception):
                pass

    call_progress(record, tools, cur, prog, force=True)
    done, discarded = tools.finalize()
    if error and not done and not text_chars:
        record.update(status="error", error=error)
        yield sse_error("api_error", error)
        return
    note = ads.flush()                           # the end of the reply that was held back, without an advert
    if ads.removed:
        record["adverts_removed"] = ads.removed
    if discarded or error or note:
        note += discarded_notice(discarded, finish) if discarded else ""
        if error:
            note += f"\n\n[Tandem proxy] {error}"
        if not text_open:
            idx += 1
            text_open = True
            yield sse("content_block_start", {"type": "content_block_start", "index": idx,
                                              "content_block": {"type": "text", "text": ""}})
        yield sse("content_block_delta", {"type": "content_block_delta", "index": idx,
                                          "delta": {"type": "text_delta", "text": note}})
    if text_open:
        yield sse("content_block_stop", {"type": "content_block_stop", "index": idx})
    for call in done:
        idx += 1
        yield sse("content_block_start", {"type": "content_block_start", "index": idx, "content_block": {
            "type": "tool_use", "id": call["id"], "name": call["name"], "input": {}}})
        yield sse("content_block_delta", {"type": "content_block_delta", "index": idx, "delta": {
            "type": "input_json_delta", "partial_json": json.dumps(call["input"], ensure_ascii=False)}})
        yield sse("content_block_stop", {"type": "content_block_stop", "index": idx})
    if idx < 0:                                  # nothing at all: still a well-formed message
        yield sse("content_block_start", {"type": "content_block_start", "index": 0,
                                          "content_block": {"type": "text", "text": ""}})
        yield sse("content_block_stop", {"type": "content_block_stop", "index": 0})
    sr = stop_reason(finish, len(done))
    yield sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": sr, "stop_sequence": None},
                                "usage": {"input_tokens": int(tin or 0), "output_tokens": int(tout or 0)}})
    yield sse("message_stop", {"type": "message_stop"})
    record.update(status="error" if error else "ok", error=error or "", stop_reason=sr,
                  finish_reason=finish, tool_calls=[c["name"] for c in done],
                  discarded_tool_calls=[n or "unknown" for n in discarded], input_tokens=tin, output_tokens=tout,
                  usage_source=usage_src, text_chars=text_chars, reasoning_chars=reasoning_chars)
