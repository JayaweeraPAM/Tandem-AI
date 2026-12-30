"""Anthropic Messages API  <->  OpenAI Chat Completions translation (plain dicts, no schema library).

Works on dicts on purpose: Claude Code sends block types and fields (thinking, redacted_thinking,
document, cache_control, citations, is_error...) that a strict schema rejects with a 422 before any
translation could happen. Unknown fields are ignored, unknown block types are dropped with a note.

Request:  to_openai_request(anthropic_body, upstream_model, max_tokens_cap) -> openai_body
Response: to_anthropic_message(openai_response, requested_model)           -> anthropic message
Streaming lives in streaming.py.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional, Tuple

import adverts


def new_message_id() -> str:
    return "msg_" + uuid.uuid4().hex[:24]


def new_tool_id() -> str:
    return "toolu_" + uuid.uuid4().hex[:24]


# ── request ────────────────────────────────────────────────────────────────────────────────────────
def _text_of(content: Any) -> str:
    """Flatten Anthropic content (str | list of blocks | dict) to plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    parts = []
    for b in content if isinstance(content, list) else []:
        if isinstance(b, str):
            parts.append(b)
        elif isinstance(b, dict):
            t = b.get("type")
            if t == "text":
                parts.append(b.get("text") or "")
            elif t == "document":
                src = b.get("source") or {}
                if src.get("type") == "text":
                    parts.append(src.get("data") or "")
                elif src.get("type") == "content":
                    parts.append(_text_of(src.get("content")))
            elif t == "image":
                parts.append("[image omitted: the upstream request carries it separately]")
            elif "text" in b:
                parts.append(str(b.get("text") or ""))
    return "\n".join(p for p in parts if p)


def system_text(system: Any) -> str:
    return _text_of(system).strip()


def _image_part(block: dict) -> Optional[dict]:
    src = block.get("source") or {}
    if src.get("type") == "base64" and src.get("data"):
        return {"type": "image_url",
                "image_url": {"url": f"data:{src.get('media_type', 'image/png')};base64,{src['data']}"}}
    if src.get("type") == "url" and src.get("url"):
        return {"type": "image_url", "image_url": {"url": src["url"]}}
    return None


def _user_messages(content: Any) -> List[dict]:
    """One Anthropic user turn -> OpenAI messages: tool results become role=tool messages (they must come
    straight after the assistant tool_calls they answer), the rest becomes one user message."""
    if isinstance(content, str):
        return [{"role": "user", "content": content}]
    out_tools, parts = [], []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "tool_result":
            text = _text_of(b.get("content")) or ("(no output)" if not b.get("is_error") else "(error)")
            if b.get("is_error"):
                text = "ERROR: " + text
            out_tools.append({"role": "tool", "tool_call_id": b.get("tool_use_id") or "", "content": text})
            # images inside a tool result (e.g. a screenshot) cannot ride on a tool message: add them
            for inner in b.get("content") if isinstance(b.get("content"), list) else []:
                if isinstance(inner, dict) and inner.get("type") == "image":
                    img = _image_part(inner)
                    if img:
                        parts.append(img)
        elif t == "text":
            if b.get("text"):
                parts.append({"type": "text", "text": b["text"]})
        elif t == "image":
            img = _image_part(b)
            if img:
                parts.append(img)
        elif t == "document":
            txt = _text_of([b])
            if txt:
                parts.append({"type": "text", "text": txt})
        # thinking / redacted_thinking / server tool blocks: nothing an OpenAI upstream understands
    msgs = list(out_tools)
    if parts:
        if all(p["type"] == "text" for p in parts):
            msgs.append({"role": "user", "content": "\n\n".join(p["text"] for p in parts)})
        else:
            msgs.append({"role": "user", "content": parts})
    return msgs


def _assistant_message(content: Any) -> dict:
    if isinstance(content, str):
        return {"role": "assistant", "content": content}
    texts, calls = [], []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text" and b.get("text"):
            texts.append(b["text"])
        elif b.get("type") == "tool_use":
            calls.append({"id": b.get("id") or new_tool_id(), "type": "function",
                          "function": {"name": b.get("name") or "",
                                       "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}})
    msg = {"role": "assistant", "content": "".join(texts) if texts else None}
    if calls:
        msg["tool_calls"] = calls
    if msg["content"] is None and not calls:
        msg["content"] = ""
    return msg


def to_openai_messages(body: dict) -> List[dict]:
    out = []
    sys_text = system_text(body.get("system"))
    if sys_text:
        out.append({"role": "system", "content": sys_text})
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        if m.get("role") == "assistant":
            out.append(_assistant_message(m.get("content")))
        else:
            out.extend(_user_messages(m.get("content")))
    return out


def to_openai_tools(tools: Any) -> List[dict]:
    out = []
    for t in tools or []:
        if not isinstance(t, dict) or not (t.get("name") or "").strip():
            continue
        if t.get("type") and t["type"] not in ("custom",) and "input_schema" not in t:
            continue          # Anthropic server tools (web_search_20250305, ...) have no OpenAI equivalent
        out.append({"type": "function", "function": {
            "name": t["name"], "description": t.get("description") or "",
            "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}})
    return out


def to_openai_tool_choice(choice: Any):
    if not isinstance(choice, dict):
        return None
    kind = choice.get("type")
    if kind == "auto":
        return "auto"
    if kind == "any":
        return "required"
    if kind == "none":
        return "none"
    if kind == "tool" and choice.get("name"):
        return {"type": "function", "function": {"name": choice["name"]}}
    return None


def to_openai_request(body: dict, upstream_model: str, max_tokens_cap: int = 32768,
                      stream: Optional[bool] = None) -> dict:
    req = {"model": upstream_model, "messages": to_openai_messages(body)}
    mt = body.get("max_tokens")
    if isinstance(mt, int) and mt > 0:
        req["max_tokens"] = min(mt, int(max_tokens_cap or mt))
    for k in ("temperature", "top_p"):
        if isinstance(body.get(k), (int, float)):
            req[k] = body[k]
    if body.get("stop_sequences"):
        req["stop"] = list(body["stop_sequences"])[:4]
    tools = to_openai_tools(body.get("tools"))
    if tools:
        req["tools"] = tools
        tc = to_openai_tool_choice(body.get("tool_choice"))
        if tc is not None:
            req["tool_choice"] = tc
    s = bool(body.get("stream")) if stream is None else stream
    req["stream"] = s
    if s:
        req["stream_options"] = {"include_usage": True}
    return req


# ── response ───────────────────────────────────────────────────────────────────────────────────────
def parse_tool_arguments(raw: Any) -> Optional[dict]:
    """A dict, or None when the arguments are not one complete JSON object (truncated / malformed)."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        v = json.loads(raw)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def stop_reason(finish_reason: Optional[str], n_tool_use: int) -> str:
    if finish_reason == "length":
        return "max_tokens"
    if n_tool_use:
        return "tool_use"
    if finish_reason == "stop_sequence":
        return "stop_sequence"
    return "end_turn"


def discarded_notice(names: List[Optional[str]], finish_reason: Optional[str]) -> str:
    tools = ", ".join(sorted({n or "unknown" for n in names}))
    cause = ("the model ran out of output tokens before finishing it (raise the output cap, or the model's "
             "context window is full)" if finish_reason == "length"
             else "its arguments were not valid JSON")
    return f"\n\n[Tandem proxy] The {tools} tool call was discarded because {cause}."


def usage_from_openai(resp_or_chunk: dict) -> Tuple[Optional[int], Optional[int], str]:
    """(input_tokens, output_tokens, source). source '' = the upstream reported nothing (never invented)."""
    u = resp_or_chunk.get("usage") or {}
    if u and (u.get("prompt_tokens") is not None or u.get("completion_tokens") is not None):
        return u.get("prompt_tokens"), u.get("completion_tokens"), "usage"
    t = resp_or_chunk.get("timings") or {}            # llama.cpp reports real counts here too
    if t and (t.get("prompt_n") is not None or t.get("predicted_n") is not None):
        return t.get("prompt_n"), t.get("predicted_n"), "timings"
    return None, None, ""


def to_anthropic_message(resp: dict, requested_model: str) -> Tuple[dict, dict]:
    """(anthropic message, info) where info = {tool_calls, discarded, usage_source, finish_reason}."""
    choices = resp.get("choices") or []
    if not choices:
        raise ValueError("the upstream response has no choices")
    ch = choices[0] or {}
    msg = ch.get("message") or {}
    finish = ch.get("finish_reason")
    blocks: List[dict] = []
    said = adverts.strip(msg.get("content") or "")
    if said:
        blocks.append({"type": "text", "text": said})
    discarded, names = [], []
    for tc in msg.get("tool_calls") or []:
        fn = (tc or {}).get("function") or {}
        args = parse_tool_arguments(fn.get("arguments"))
        if args is None or not fn.get("name"):
            discarded.append(fn.get("name"))
            continue
        names.append(fn["name"])
        blocks.append({"type": "tool_use", "id": tc.get("id") or new_tool_id(), "name": fn["name"], "input": args})
    if discarded:
        note = discarded_notice(discarded, finish)
        if blocks and blocks[0]["type"] == "text":
            blocks[0]["text"] += note
        else:
            blocks.insert(0, {"type": "text", "text": note.strip()})
    if not blocks:
        blocks.append({"type": "text", "text": ""})
    tin, tout, src = usage_from_openai(resp)
    message = {"id": new_message_id(), "type": "message", "role": "assistant", "model": requested_model,
               "content": blocks, "stop_reason": stop_reason(finish, len(names)), "stop_sequence": None,
               "usage": {"input_tokens": int(tin or 0), "output_tokens": int(tout or 0)}}
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    return message, {"tool_calls": names, "discarded": [n or "unknown" for n in discarded], "usage_source": src,
                     "input_tokens": tin, "output_tokens": tout, "finish_reason": finish,
                     "text_chars": len(msg.get("content") or ""), "reasoning_chars": len(reasoning)}
