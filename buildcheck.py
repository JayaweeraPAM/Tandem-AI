"""The ENGINE builds a framework project and turns the compiler's errors into Findings.

A React/Vite build is only real once the bundler accepts it, and the bundler's message already names the
file, the line and the cause - far better than anything a model can guess. So the engine runs the build
itself (like the browser table in verifier.py) instead of asking the Coder to run it and report back:
the Coder only writes code, and the Reviewer diagnoses what the build measured.

The failure this was written for: a step appended a whole App.tsx under the scaffold's placeholder, so
`vite` stopped with 'Multiple exports with the same name "default"' and the dev server served nothing.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

import lint

TIMEOUT = 420

#: esbuild / vite:  ✘ [ERROR] <message>  ...  <file>:<line>:<col>:
ESBUILD_RX = re.compile(r"(?:✘|X)\s*\[ERROR\]\s*(?P<msg>[^\n]+)\n(?:.*\n)??\s*(?P<file>[\w./\\-]+\.[tj]sx?)"
                        r":(?P<line>\d+):\d+:", re.M)
#: tsc:  src/App.tsx(12,3): error TS2304: Cannot find name 'x'.
TSC_RX = re.compile(r"^(?P<file>[\w./\\-]+\.[tj]sx?)\((?P<line>\d+),\d+\):\s*error\s+\w+:\s*(?P<msg>[^\n]+)", re.M)
#: rollup / vite plugin:  [vite]: Rollup failed ... file: /abs/src/App.tsx:40:1
VITE_FILE_RX = re.compile(r"^\s*file:\s*(?P<file>[^\n:]+\.[tj]sx?)(?::(?P<line>\d+))?", re.M)
PLAIN_ERROR_RX = re.compile(r"^\s*(?:error|Error)[:\s][^\n]+", re.M)


def is_framework(ws) -> bool:
    """True when this workspace is an npm project with a build script (so a build is the right gate)."""
    pkg = Path(ws) / "package.json"
    if not pkg.is_file():
        return False
    try:
        data = json.loads(pkg.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return False
    return bool((data.get("scripts") or {}).get("build"))


def installed(ws) -> bool:
    return (Path(ws) / "node_modules").is_dir()


def run(ws, log=None, should_stop=None) -> Tuple[bool, str, str]:
    """Run the project's build. Returns (ok, output, how): how is '' / 'timeout' / 'stopped' / 'skipped'."""
    from orchestrator import procs
    ws = str(ws)
    if not installed(ws):
        if log:
            log("Engine build: installing dependencies (npm install) ...", tag="info")
        import npm_install
        code, out, how = npm_install.install(ws, timeout=TIMEOUT, should_stop=should_stop or (lambda: False),
                                             log=lambda s: log(s, tag="info") if log else None)
        if how != "ok" or code != 0:
            return False, out, "" if how == "ok" else how
    if log:
        log("Engine build: npm run build ...", tag="info")
    code, out, how = procs.run("npm run build", cwd=ws, timeout=TIMEOUT,
                               should_stop=should_stop or (lambda: False))
    if how != "ok":
        return False, out, how
    return code == 0, out, ""


def _rel(ws, path: str) -> str:
    """The build reports absolute or ./-prefixed paths; the engine routes fixes by workspace-relative path."""
    p = (path or "").strip().strip("'\"").replace("\\", "/").lstrip("./")
    try:
        full = Path(path)
        if full.is_absolute():
            p = full.resolve().relative_to(Path(ws).resolve()).as_posix()
    except Exception:
        pass
    return p if (Path(ws) / p).is_file() else ""


def findings(ws, output: str, limit: int = 6) -> List[lint.Finding]:
    """One Finding per build error, attached to the file the compiler named."""
    out: List[lint.Finding] = []
    seen = set()
    for rx in (ESBUILD_RX, TSC_RX, VITE_FILE_RX):
        for m in rx.finditer(output or ""):
            rel = _rel(ws, m.group("file"))
            if not rel:
                continue
            gd = m.groupdict()
            msg = (gd.get("msg") or _nearest_error(output, m.start()) or "the build failed in this file").strip()
            line = int(gd.get("line") or 1)
            key = (rel, msg[:120])
            if key in seen:
                continue
            seen.add(key)
            out.append(lint.Finding(rel, line, f"[build] {msg}"[:600],
                                    "the build must pass: fix this exact error", code="build"))
            if len(out) >= limit:
                return out
    return out


def _nearest_error(output: str, at: int) -> Optional[str]:
    cands = [m.group(0).strip() for m in PLAIN_ERROR_RX.finditer(output or "") if m.start() <= at]
    return cands[-1] if cands else None


def tail(output: str, chars: int = 1800) -> str:
    text = (output or "").strip()
    return text if len(text) <= chars else "... " + text[-chars:]
