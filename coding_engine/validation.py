"""After Claude Code finishes: look at what actually happened, instead of trusting the exit code.

  snapshot(ws) / diff(before, after)   files created, modified, deleted during the task
  detect_tests(ws)                     the project's own test command(s): npm test, pytest
  run_tests(...)                       Tandem runs them itself (orchestrator.procs: cancel-safe, tree kill),
                                       through the same permission gate as every other command
  validate(...)                        the verdict: completed | completed_with_issues | failed

Existing Tandem checks are reused, not re-implemented: lint.lint_project for static web projects, the
quality report (quality.build/save -> .tandem/quality.json) that the built-in agent also writes.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", ".pytest_cache",
             ".tandem", ".claude", ".idea", ".vite", "coverage"}
TEST_TIMEOUT_S = 600
INSTALL_TIMEOUT_S = 600


def snapshot(ws: str, max_files: int = 20000) -> Dict[str, tuple]:
    out = {}
    root = Path(ws)
    for d, dirs, files in os.walk(root):
        if "PG_VERSION" in files or "WiredTiger" in files:      # a local database's own data, not the coder's work
            dirs[:] = []
            continue
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            p = Path(d) / f
            try:
                st = p.stat()
            except OSError:
                continue
            h = ""
            if st.st_size <= 2_000_000:
                try:
                    h = hashlib.sha1(p.read_bytes()).hexdigest()
                except OSError:
                    pass
            out[os.path.relpath(p, root).replace(os.sep, "/")] = (st.st_size, h)
            if len(out) >= max_files:
                return out
    return out


def diff(before: Dict[str, tuple], after: Dict[str, tuple]) -> dict:
    created = sorted(k for k in after if k not in before)
    deleted = sorted(k for k in before if k not in after)
    modified = sorted(k for k in after if k in before and after[k] != before[k])
    return {"created": created, "modified": modified, "deleted": deleted}


def _npm() -> Optional[str]:
    return shutil.which("npm.cmd") or shutil.which("npm")


def detect_tests(ws: str) -> List[dict]:
    """[{label, argv, command}] - only commands the project itself declares."""
    root = Path(ws)
    found = []
    seen_pkg = set()
    for pkg in [root / "package.json"] + sorted(root.glob("*/package.json")):
        if not pkg.is_file() or any(part in SKIP_DIRS for part in pkg.relative_to(root).parts):
            continue
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        test = ((data.get("scripts") or {}).get("test") or "").strip()
        if test and "no test specified" not in test and _npm():
            d = pkg.parent
            seen_pkg.add(d)
            found.append({"label": f"npm test ({os.path.relpath(d, root).replace(os.sep, '/')})",
                          "argv": [_npm(), "test"], "command": "npm test", "cwd": str(d),
                          "needs_install": not (d / "node_modules").is_dir()})
    py_tests = [p for p in list(root.glob("test_*.py")) + list(root.glob("tests/test_*.py")) +
                list(root.glob("*/tests/test_*.py")) + list(root.glob("*_test.py"))
                if not any(part in SKIP_DIRS for part in p.relative_to(root).parts)]
    if py_tests:
        py = shutil.which("python") or sys.executable
        found.append({"label": "pytest", "argv": [py, "-m", "pytest", "-q", "-x", "--no-header"],
                      "command": "python -m pytest", "cwd": str(root), "needs_install": False})
    return found


def _tail(text: str, n: int = 3000) -> str:
    return text if len(text) <= n else "…" + text[-n:]


def run_tests(ws: str, ui=None, should_stop: Callable[[], bool] = lambda: False,
              log: Callable[[str], None] = lambda s: None) -> List[dict]:
    from orchestrator import procs
    results = []
    for t in detect_tests(ws):
        if ui is not None:
            import tools as _tools
            refusal = _tools._gate("run_command", {"command": t["command"]}, ui, ws)
            if refusal:
                results.append({"label": t["label"], "ok": False, "skipped": True, "output": refusal})
                continue
        if t.get("needs_install"):
            log(f"Validation: installing dependencies for {t['label']} (npm install)")
            import npm_install
            code, out, how = npm_install.install(t["cwd"], npm=t["argv"][0], timeout=INSTALL_TIMEOUT_S,
                                                 should_stop=should_stop, log=log)
            if how != "ok" or code != 0:
                results.append({"label": t["label"], "ok": False, "code": code, "status": how,
                                "output": _tail("npm install failed:\n" + out)})
                continue
        log(f"Validation: running {t['label']}")
        code, out, how = procs.run(t["argv"], cwd=t["cwd"], timeout=TEST_TIMEOUT_S, should_stop=should_stop,
                                   env={"CI": "1"})
        results.append({"label": t["label"], "ok": how == "ok" and code == 0, "code": code, "status": how,
                        "output": _tail(out)})
    return results


def ensure_installed(ws: str, ui=None, should_stop: Callable[[], bool] = lambda: False,
                     log: Callable[[str], None] = lambda s: None) -> Optional[dict]:
    """The coder ended with packages missing (its npm install failed or never ran): Tandem installs them, so the
    app can be opened and checked. None = nothing to do; else {"ok", "fixable", "output"}."""
    import npm_install
    from . import completeness
    root = completeness.project_root(ws)
    lacking = npm_install.missing(root)
    if not lacking or not _npm():
        return None
    if ui is not None:
        import tools as _tools
        refusal = _tools._gate("run_command", {"command": "npm install"}, ui, ws)
        if refusal:
            return {"ok": False, "fixable": False, "output": str(refusal)[:300]}
    log(f"Packages missing after the build ({', '.join(lacking[:5])}{', ...' if len(lacking) > 5 else ''}): "
        "Tandem runs npm install")
    code, out, how = npm_install.install(root, npm=_npm(), timeout=INSTALL_TIMEOUT_S, should_stop=should_stop,
                                         log=log)
    if how == "ok" and code == 0:
        log("npm install: done")
        return {"ok": True, "fixable": False, "output": ""}
    why = npm_install.reason(out) if how == "ok" else how
    log(f"npm install failed: {why}")
    return {"ok": False, "fixable": how == "ok" and bool(npm_install.PROJECT_RX.search(out)), "output": why}


def static_findings(ws: str) -> List[str]:
    """Errors from Tandem's own linter (static web projects: index.html + css/js at the root)."""
    if not (Path(ws) / "index.html").is_file() or (Path(ws) / "package.json").is_file():
        return []                    # a bundler project (React, Vite...): its own build and type check are the lint
    try:
        import lint
        return [f"{f.file}:{f.line} {f.msg[:160]}" for f in lint.lint_project(ws, final=True) if f.sev == "error"]
    except Exception as e:
        return [f"lint could not run: {e}"]


_BUSY = re.compile(r"(?i)\b(429|50[0234]|529)\b|overloaded|busy right now|rate.?limit|timed? ?out|connection (?:error|reset)")
_LASTING = re.compile(r"(?i)quota|billing|credit|per[- ]day|daily|insufficient|credentials|not found")


def busy_error(cli_result: Optional[dict]) -> bool:
    """The turn ended on an error of the model service that goes away by itself."""
    if not cli_result or not cli_result.get("is_error"):
        return False
    text = error_text(cli_result)
    return bool(_BUSY.search(text)) and not _LASTING.search(text)


def error_text(cli_result: dict) -> str:
    text = "; ".join(map(str, cli_result.get("errors") or [])) or str(cli_result.get("result") or "")
    return re.sub(r"\s*(This is a server-side issue|If it persists).*$", "", text, flags=re.S).strip()[:400]


def validate(ws: str, goal_type: str, cli_result: Optional[dict], exit_code: Optional[int], changes: dict,
             tests: List[dict], findings: List[str], cancelled: bool = False) -> dict:
    reasons, issues = [], []
    n_changed = sum(len(v) for v in changes.values())
    cli_ok = bool(cli_result) and cli_result.get("subtype") == "success" and not cli_result.get("is_error")
    if cancelled:
        verdict = "cancelled"
        reasons.append("the task was cancelled")
    elif not cli_result:
        verdict = "failed"
        reasons.append(f"Claude Code exited (code {exit_code}) without reporting a result")
    elif not cli_ok:
        verdict = "failed"
        said, kind = error_text(cli_result), cli_result.get("subtype")
        if kind == "success":                                   # the CLI's word for "the turn ended", also on an API error
            reasons.append("the Coder's last turn stopped on an error" + (f": {said}" if said else ""))
        else:
            reasons.append(f"Claude Code reported '{kind}'" + (f": {said}" if cli_result.get("errors") else ""))
    else:
        verdict = "completed"
        if n_changed == 0 and goal_type not in ("Research",):
            verdict = "completed_with_issues"
            issues.append("the CLI reported success but no file in the workspace changed")
    failed_tests = [t for t in tests if not t.get("ok")]
    if failed_tests and verdict == "completed":
        verdict = "completed_with_issues"
    for t in failed_tests:
        issues.append(f"{t['label']} " + ("was not run: " + t["output"][:200] if t.get("skipped")
                                          else f"failed ({t.get('status')}, exit {t.get('code')})"))
    if findings and verdict == "completed":
        verdict = "completed_with_issues"
    issues += [f"lint: {f}" for f in findings[:10]]
    if verdict == "completed":
        reasons.append(f"{n_changed} file(s) changed" + (f", {len(tests)} test command(s) passed" if tests
                                                          else ", the project declares no tests"))
    return {"verdict": verdict, "reasons": reasons, "issues": issues, "changes": changes, "tests": tests,
            "findings": findings, "cli_ok": cli_ok}


def fix_prompt(verdict: dict, tests: List[dict]) -> str:
    """What Tandem found, as the next message to the same Claude Code session."""
    lines = ["Tandem checked your work and found problems. Fix every one of them now, in the existing files "
             "(edit them, do not start over), then re-read the files to confirm each fix. Do not change anything "
             "that is not listed. If a problem exists because a file was never written, write that file (and every "
             "other missing file the spec lists). Do not ask questions: nobody can answer them.", ""]
    findings = verdict.get("findings") or []
    if findings:
        lines.append(f"Static checks ({len(findings)}):")
        lines += [f"- {f}" for f in findings[:60]]
        lines.append("")
        lines.append("Notes: 'class X has no rule' means the stylesheet needs a rule for .X that fits the design "
                     "tokens; 'repeat of code earlier in the file' means delete the duplicate block and keep one; "
                     "'not found in index.html' means the element must exist before the script looks it up "
                     "(or the lookup must happen after the script creates it).")
    for t in tests:
        if not t.get("ok"):
            lines.append(f"\nThe project's tests failed ({t['label']}):\n{(t.get('output') or '')[-2500:]}")
    lines.append("\nFinish with a one-line summary of what you fixed.")
    return "\n".join(lines)


def quality_report(ui, ws: str, tests: List[dict] = None, verify=None) -> Optional[dict]:
    """The same .tandem/quality.json the built-in agent writes (what nothing measured says 'not measured').
    Test commands count as the technical check that the built-in agent's build step is."""
    try:
        import quality
        findings = None
        # the linter reads plain sites; on a bundler project it calls every normal import a mistake
        if (Path(ws) / "index.html").is_file() and not (Path(ws) / "package.json").is_file():
            import lint
            findings = lint.lint_project(ws, final=True)
        build_result = None
        if tests:
            ok = all(t.get("ok") for t in tests)
            build_result = (ok, "; ".join(f"{t['label']}: {'passed' if t.get('ok') else 'FAILED'}" for t in tests))
        rep = quality.build(verify=verify, findings=findings, build_result=build_result)
        quality.save(ws, rep)
        if ui is not None:
            ui.quality_report = rep
            ui.log_terminal(quality.table(rep), tag="info")
        return rep
    except Exception:
        return None
