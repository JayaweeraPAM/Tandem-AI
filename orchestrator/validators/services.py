"""Shared helpers for validators: run commands, start the backend / gateway, wait for HTTP."""
from __future__ import annotations

import re
import secrets
import sys
import time
from pathlib import Path

import requests

from orchestrator import contracts, procs

APP_DIR = Path(__file__).resolve().parents[2]          # where the orchestrator package lives


class ValidatorFail(Exception):
    def __init__(self, msg, evidence="", commands=None, checks=None, fixes=None):
        super().__init__(msg)
        self.evidence, self.commands, self.checks, self.fixes = evidence, commands or [], checks or [], fixes or []


def new_vars() -> dict:
    return {"rand": secrets.token_hex(4)}


def render(obj, variables: dict):
    """Replace {{name}} in every string of a JSON-like value."""
    if isinstance(obj, str):
        return re.sub(r"\{\{\s*([\w.-]+)\s*\}\}", lambda m: str(variables.get(m.group(1), m.group(0))), obj)
    if isinstance(obj, dict):
        return {k: render(v, variables) for k, v in obj.items()}
    if isinstance(obj, list):
        return [render(v, variables) for v in obj]
    return obj


def dig(value, dotted: str):
    for part in [p for p in str(dotted).split(".") if p != ""]:
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.lstrip("-").isdigit() and -len(value) <= int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def run_cmd(cmd: str, cwd, ctx, commands: list, timeout: float = 900, env=None, role="command"):
    code, out, how = procs.run(cmd, cwd=str(cwd), timeout=timeout, should_stop=ctx.stop, env=env)
    commands.append({"cmd": cmd, "exit_code": code, "role": role, "status": how})
    return code, out, how


def wait_http(url: str, proc, timeout: float, stop) -> str:
    """'' when the URL answers (any status below 500); else why it did not."""
    t0 = time.time()
    last = "no answer"
    while time.time() - t0 < timeout:
        if stop():
            return "stopped"
        if proc is not None and proc.poll() is not None:
            return f"the process exited with code {proc.poll()} before answering"
        try:
            r = requests.get(url, timeout=2)
            if r.status_code < 500:
                return ""
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = type(e).__name__
        time.sleep(0.25)
    return f"no healthy answer within {timeout:.0f}s ({last})"


def start_backend(ctx, runtime: dict, commands: list):
    """Install deps if configured, start the server on a free port, wait for its health endpoint.
    Returns (proc, base_url). A dead start is retried once on a new port (port conflicts)."""
    svc = contracts.service(runtime, "backend")
    if not svc.get("start"):
        raise ValidatorFail("runtime.json services.backend.start is missing", commands=commands,
                            fixes=["The architect must set services.backend.start in contracts/runtime.json"])
    cwd = Path(ctx.root) / (svc.get("cwd") or ".")
    if not cwd.is_dir():
        raise ValidatorFail(f"backend folder '{svc.get('cwd')}' does not exist", commands=commands,
                            fixes=[f"Create the backend in {svc.get('cwd')}/ as the contract says"])
    if svc.get("install"):
        code, out, how = run_cmd(svc["install"], cwd, ctx, commands, role="install")
        if code != 0:
            raise ValidatorFail(f"install failed: {svc['install']}", out[-1500:], commands,
                                fixes=["Fix the dependency list / install command"])
    health = svc.get("health") or "/"
    why, log = "", ""
    for attempt in (1, 2):
        port = procs.free_port()
        env = {str(k): str(v) for k, v in (svc.get("env") or {}).items()}
        env[svc.get("port_env") or "PORT"] = str(port)
        cmd = str(svc["start"]).replace("{port}", str(port))
        proc = procs.start(cmd, cwd=str(cwd), env=env)
        commands.append({"cmd": cmd, "exit_code": None, "role": "server", "port": port})
        base = f"http://127.0.0.1:{port}"
        why = wait_http(base + health, proc, float(svc.get("startup_timeout") or 40), ctx.stop)
        if not why:
            return proc, base
        log = proc.output(tail=1500)
        commands[-1]["exit_code"] = proc.poll()
        proc.cleanup()
        if why == "stopped":
            break
    raise ValidatorFail(f"the backend did not start: {why}", f"start command: {svc['start']}\n--- server output ---\n{log}",
                        commands, fixes=[f"The server must listen on the port in the {svc.get('port_env') or 'PORT'} "
                                         f"environment variable and answer GET {health}",
                                         "Read the server output above for the crash"])


def start_gateway(ctx, commands: list, static_dir=None, openapi=None, proxy=None):
    """Static files + (mock API from the contract | proxy to the real backend) on one origin."""
    port = procs.free_port()
    cmd = [sys.executable, "-m", "orchestrator.validators.gateway", "--port", str(port)]
    if static_dir:
        cmd += ["--static", str(static_dir)]
    if openapi:
        cmd += ["--openapi", str(openapi)]
    if proxy:
        cmd += ["--proxy", proxy]
    proc = procs.start(cmd, cwd=str(APP_DIR))
    commands.append({"cmd": "gateway " + ("mock" if openapi else "proxy"), "exit_code": None, "role": "gateway",
                     "port": port})
    base = f"http://127.0.0.1:{port}"
    why = wait_http(base + "/__gateway", proc, 20, ctx.stop)
    if why:
        log = proc.output(tail=800)
        proc.cleanup()
        raise ValidatorFail(f"the validation gateway did not start: {why}", log, commands)
    return proc, base
