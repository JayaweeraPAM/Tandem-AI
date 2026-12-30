"""npm install, run by Tandem itself: one retry with fresh package lists when npm's saved ones are out of date.

npm keeps the version list of every package it has seen. With `prefer-offline` (set for Claude Code, it saves
minutes on a slow connection) or a fresh-looking cache, lists saved on different days are mixed: @babel/helpers from
today wants @babel/types 7.29.20, the saved list of @babel/types ends at 7.29.17, and npm says ETARGET "No matching
version found" for a version that does exist. The FRESH flags make npm ask the registry again.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable, List, Tuple

#: both are needed: with prefer-offline on, npm ignores --prefer-online
FRESH = ["--prefer-offline=false", "--prefer-online"]
STALE_RX = re.compile(r"\bETARGET\b|\bnotarget\b|No matching version found", re.I)
#: the project asks for something that does not exist: the coder can fix that, a network error it cannot
PROJECT_RX = re.compile(r"\b(?:ETARGET|E404|ERESOLVE|EJSONPARSE|EINVALIDPACKAGENAME|EINVALIDTAGNAME)\b")


def missing(root) -> List[str]:
    """Declared dependencies that are not in node_modules ([] when there is nothing to install)."""
    root = Path(root)
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8-sig"))
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
    except (OSError, ValueError, AttributeError, TypeError):
        return []
    return [n for n in deps if not (root / "node_modules" / n / "package.json").is_file()]


def install(cwd, npm: str = "npm", timeout: float = 600, should_stop: Callable[[], bool] = lambda: False,
            log: Callable[[str], None] = lambda s: None) -> Tuple[object, str, str]:
    """(exit code, output, status) like procs.run."""
    from orchestrator import procs
    argv = [npm, "install", "--no-audit", "--no-fund"]

    def run(extra=()):
        cmd = argv + list(extra)
        return procs.run(" ".join(cmd) if npm == "npm" else cmd, cwd=str(cwd), timeout=timeout,
                         should_stop=should_stop)
    code, out, how = run()
    if how == "ok" and code != 0 and STALE_RX.search(out):
        log("npm install: a package version was not found in npm's saved package lists; trying once more with "
            "fresh lists")
        code, out, how = run(FRESH)
    return code, out, how


def reason(out: str) -> str:
    """The lines of npm's output that say why, without the 'complete log' noise."""
    rows = [re.sub(r"^npm (?:ERR!|error)\s*", "", x).strip() for x in out.splitlines()
            if re.match(r"npm (?:ERR!|error)", x)]
    rows = [r for r in rows if r and not re.search(r"complete log|debug-\d|_logs", r)]
    return " ".join(rows[:4])[:400] or out.strip()[-300:]
