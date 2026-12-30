"""The Tandem proxy: an Anthropic-compatible Messages API on 127.0.0.1:8082 that forwards to the upstream
chosen in Tandem Settings (llama.cpp first; any adapter in model_client.ADAPTERS).

Routes
  GET  /health, /v1/health          public: identifies the process as Tandem's proxy (no secrets)
  POST /v1/messages                 Anthropic Messages (streaming and not)            token
  POST /v1/messages/count_tokens    estimate (chars/4), flagged as an estimate        token
  GET  /v1/models                   the configured model                              token
  GET  /tandem/status               upstream, credential state, totals                token
  GET  /tandem/events?after=N       request log for the Model Monitor                 token
  POST /tandem/test                 reach the upstream, check the model is served     token
  POST /tandem/shutdown             clean exit                                        token

The token is the one Tandem gave Claude Code (ANTHROPIC_API_KEY); any other local program is refused,
so nothing else on the machine can spend the user's upstream credentials through this port.
"""
from __future__ import annotations

import hmac
import json
import logging
import time
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import config
from .health import RequestLog, health_payload, status_payload
import asyncio

from .model_client import UpstreamError, is_local, make_adapter

log = logging.getLogger("tandem.proxy")


GONE_S = 600


def _err(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"type": "error", "error": {"type": kind, "message": message}})


def create_app(upstream: Optional[config.UpstreamConfig] = None, token_fn=None, http_client=None) -> FastAPI:
    local_lock = asyncio.Lock()                      # one request at a time to a self-hosted model
    app = FastAPI(title="Tandem proxy", version=config.VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    up = upstream or config.UpstreamConfig()
    token_of = token_fn or config.client_token
    reqlog = RequestLog()
    from . import streaming as _streaming
    # live progress of a streamed reply (thinking, which file is being written) for the Agent window
    _streaming.PROGRESS = lambda rec, info: reqlog.publish("progress", {"id": rec.get("id"), **info})
    started = time.time()
    app.state.reqlog = reqlog
    app.state.upstream = up
    app.state.server = None            # set by start_proxy (uvicorn.Server) so /tandem/shutdown can stop it

    gone: dict = {}               # (base_url, model) -> monotonic time until which a 404 model is skipped

    def authorized(request: Request) -> bool:
        expected = token_of() or ""
        if not expected:
            return False                       # fail closed: no token configured, nobody gets in
        got = request.headers.get("x-api-key") or ""
        auth = request.headers.get("authorization") or ""
        if not got and auth.lower().startswith("bearer "):
            got = auth[7:].strip()
        return hmac.compare_digest(got.encode(), expected.encode())

    def deny() -> JSONResponse:
        return _err(401, "authentication_error", "This is Tandem's local proxy; requests need the token Tandem "
                                                 "issues to its Claude Code sessions.")

    @app.get("/")
    async def root():
        return {"service": config.SERVICE_NAME, "endpoint": config.BASE_URL}

    @app.get("/health")
    @app.get("/v1/health")
    async def health():
        return health_payload(up.get(), reqlog, started)

    @app.get("/tandem/status")
    async def status(request: Request):
        if not authorized(request):
            return deny()
        cfg = up.get()
        return status_payload(cfg, reqlog, started, bool(up.api_key(cfg)))

    @app.get("/tandem/events")
    async def events(request: Request, after: int = 0):
        if not authorized(request):
            return deny()
        return {"events": reqlog.since(after), "last_seq": reqlog.last_seq}

    @app.post("/tandem/shutdown")
    async def shutdown(request: Request):
        if not authorized(request):
            return deny()
        srv = app.state.server
        if srv is not None:
            srv.should_exit = True
        return {"ok": True}

    @app.post("/tandem/test")
    async def test(request: Request):
        """Reach the upstream and confirm the configured model is served. Optional ?probe=1 also sends a
        1-token completion with a tool definition, which shows whether tool calling is accepted.
        A model missing from the list always gets that request: lists change and lag behind (a free model
        dropped out of one for a moment while it kept answering), so only the model itself can say it is gone."""
        if not authorized(request):
            return deny()
        cfg = up.get()
        ad = make_adapter(cfg, up.api_key(cfg), http_client)
        out = {"ok": False, "provider": cfg.get("provider_name"), "model": cfg.get("model"),
               "base_url": cfg.get("base_url")}
        t0 = time.monotonic()
        try:
            ad._check()
            models = await ad.models()
            out["models"] = models[:50]
            out["model_found"] = (cfg.get("model") in models) if models else None
            if request.query_params.get("probe") or out["model_found"] is False:
                body = {"model": cfg.get("model"), "max_tokens": 8,
                        "messages": [{"role": "user", "content": "Reply with OK."}],
                        "tools": [{"name": "noop", "description": "does nothing",
                                   "input_schema": {"type": "object", "properties": {}}}]}
                await ad.complete(body)
                out["tools_accepted"] = True
            out["ok"] = True
            out["message"] = "Connected" if out["model_found"] is not False else (
                f"Connected. Model '{cfg.get('model')}' is not on the provider's list, but it answered.")
        except UpstreamError as e:
            msg = e.message
            if out.get("model_found") is False:
                msg = (f"Model '{cfg.get('model')}' is not on the provider's list, and a test request to it failed: "
                       f"{msg} Listed models include: {', '.join(out['models'][:10])}")
            out.update(ok=False, message=msg, error_type=e.kind, status=e.status)
        finally:
            out["latency_ms"] = int((time.monotonic() - t0) * 1000)
            if http_client is None:
                await ad.aclose()
        return out

    @app.get("/v1/models")
    async def models(request: Request):
        if not authorized(request):
            return deny()
        cfg = up.get()
        m = cfg.get("model") or ""
        return {"data": [{"type": "model", "id": m, "display_name": m}] if m else [], "has_more": False}

    @app.post("/v1/messages/count_tokens")
    async def count_tokens(request: Request):
        if not authorized(request):
            return deny()
        try:
            body = await request.json()
        except ValueError:
            return _err(400, "invalid_request_error", "the body is not JSON")
        chars = len(json.dumps(body.get("messages") or [])) + len(json.dumps(body.get("system") or ""))
        chars += len(json.dumps(body.get("tools") or []))
        # An estimate, and labelled as one: the upstream has no Anthropic token counter.
        return {"input_tokens": max(1, chars // 4)}

    @app.post("/v1/messages")
    async def messages(request: Request):
        if not authorized(request):
            return deny()
        try:
            body = await request.json()
        except ValueError:
            return _err(400, "invalid_request_error", "the body is not JSON")
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return _err(400, "invalid_request_error", "messages: a list is required")
        cfg = up.get()
        stream = bool(body.get("stream"))
        rec = reqlog.start(requested_model=body.get("model"), upstream_model=cfg.get("model"),
                           provider=cfg.get("provider_name"), adapter=cfg.get("adapter"), stream=stream,
                           n_messages=len(body["messages"]), n_tools=len(body.get("tools") or []),
                           max_tokens=body.get("max_tokens"))
        # One request at a time to a self-hosted server: a side call running in parallel would evict the main
        # conversation's prompt cache (a full re-prefill of ~45k tokens costs minutes on a local GPU).
        lock = local_lock if (cfg.get("serialize", True) and is_local(cfg)) else None
        if lock is not None:
            await lock.acquire()
        released = [False]

        def release():
            if lock is not None and not released[0]:
                released[0] = True
                lock.release()
        ad = None

        async def send(call):
            """call(adapter) on the chosen model; when that is gone (404), on the free stand-ins in turn. Safe
            to repeat: a 404 means nothing was generated. Leaves the adapter that answered in `ad`."""
            nonlocal ad
            chosen, now = cfg.get("model"), time.monotonic()
            names = [chosen, *(m for m in cfg.get("free_models") or [] if m != chosen)]
            alive = [m for m in names if gone.get((cfg.get("base_url"), m), 0) <= now] or names
            first = None
            for m in alive:
                if ad is not None and http_client is None:
                    await ad.aclose()
                ad = make_adapter({**cfg, "model": m}, up.api_key(cfg), http_client)
                try:
                    out = await call(ad)
                except UpstreamError as e:
                    if e.status == 404 and len(names) > 1:
                        gone[(cfg.get("base_url"), m)] = now + GONE_S
                    elif m == chosen:
                        raise
                    first = first or e
                    continue
                if m != chosen:
                    rec.update(upstream_model=m, switched_from=chosen)
                    reqlog.publish("model_switched", rec)
                return out
            for m in names:                       # nothing answered: do not hold it against the next request
                gone.pop((cfg.get("base_url"), m), None)
            raise first
        if not stream:
            try:
                msg, info = await send(lambda a: a.complete(body))
                rec.update(status="ok", stop_reason=msg.get("stop_reason"), tool_calls=info.get("tool_calls"),
                           discarded_tool_calls=info.get("discarded"), input_tokens=info.get("input_tokens"),
                           output_tokens=info.get("output_tokens"), usage_source=info.get("usage_source"),
                           reasoning_chars=info.get("reasoning_chars"), text_chars=info.get("text_chars"))
                return msg
            except UpstreamError as e:
                rec.update(status="error", error=e.message, http_status=e.status)
                return _err(e.status, e.kind, e.message)
            finally:
                release()
                reqlog.finish(rec)
                if http_client is None and ad is not None:
                    await ad.aclose()
        try:
            gen = await send(lambda a: a.open_stream(body, rec, is_disconnected=request.is_disconnected))
        except UpstreamError as e:
            rec.update(status="error", error=e.message, http_status=e.status)
            release()
            reqlog.finish(rec)
            if http_client is None and ad is not None:
                await ad.aclose()
            return _err(e.status, e.kind, e.message)
        except BaseException:
            release()
            raise

        async def body_iter():
            try:
                async for chunk in gen:
                    yield chunk
            except BaseException as e:            # client went away (CancelledError) or upstream broke
                if rec.get("status") == "running":
                    rec.update(status="cancelled" if type(e).__name__ == "CancelledError" else "error",
                               error=str(e) or type(e).__name__)
                raise
            finally:
                release()
                reqlog.finish(rec)
                if http_client is None:
                    await ad.aclose()

        return StreamingResponse(body_iter(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Tandem-Request": rec["id"]})

    return app
