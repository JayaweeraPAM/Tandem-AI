"""Quality scoring from evidence that was actually collected.

Four separate scores -- functional, visual, technical, accessibility -- never blended into one
number, because "82% overall" hides which half is broken.

The rule this module exists to enforce: **a score is only ever computed from checks that really
ran.** With no evidence for a category the score is `None` and `measured` is False, and the report
says what is missing (for example "no Vision model configured"). It never defaults to a pass, and
it never invents a figure to fill the gap. A project with the vision critique switched off shows
no visual score rather than a green one.

Inputs are the structures the engine already produces:
  verify   - verifier.Report (rows: browser checks at every viewport, some advisory)
  findings - lint.Finding list (static HTML/CSS/JS + build errors)
  build    - (ok, output) from buildcheck.run, or None when the project is not a framework build
  images   - images.process result dict, or None when the project needs no images
  critique - vision critique result {"scores": {...}, "fixes": [...]}, or None when skipped
  visual   - the agent's visual round record (viewport hashes / regressions), or None
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

CATEGORIES = ("functional", "visual", "technical", "accessibility")
RUBRIC_MAX = 5                 # the vision critique scores each dimension 1-5

#  Which category a browser check belongs to. Checked in order; first match wins, so a check about using
#  the page ("filter buttons change the grid") is functional even though it mentions the grid.
ROUTES = (
    ("accessibility", ("contrast", "tap target", "alt text", "aria", "keyboard", "focus",
                       "reduced-motion", "prefers-reduced-motion", "labelled")),
    ("technical", ("console", "failed request", "http ", "build", "syntax")),
    ("functional", ("click", "filter", "search", "modal", "toggle", "opens", "closes", "escape",
                    "works", "theme", "submit", "form")),
    ("visual", ("horizontal scroll", "spacing", "typography", "font", "overflow", "columns",
                "sections visible", "hidden", "hamburger", "design lint", "card", "grid", "image")),
)
DEFAULT_CATEGORY = "functional"       # clicks, menus, filters: did the thing work


def route(check: str) -> str:
    low = (check or "").lower()
    for cat, words in ROUTES:
        if any(w in low for w in words):
            return cat
    return DEFAULT_CATEGORY


@dataclass
class Score:
    name: str
    value: Optional[int] = None            # 0-100, or None when nothing measured it
    measured: bool = False
    checks: int = 0
    failed: int = 0
    passed_examples: List[str] = field(default_factory=list)
    failures: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)     # why a score is missing or qualified

    def as_dict(self) -> dict:
        return {"name": self.name, "value": self.value, "measured": self.measured,
                "checks": self.checks, "failed": self.failed,
                "failures": self.failures[:12], "notes": self.notes}

    def line(self) -> str:
        head = f"{self.name:<14}"
        if not self.measured:
            return head + "not measured" + (f"  ({'; '.join(self.notes)})" if self.notes else "")
        return head + f"{self.value:>3}/100   {self.checks - self.failed}/{self.checks} checks passed" \
            + (f"  ({'; '.join(self.notes)})" if self.notes else "")


class Builder:
    """Collects evidence, then turns it into scores. One instance per report."""

    def __init__(self):
        self.scores = {c: Score(c) for c in CATEGORIES}

    def check(self, category: str, ok: bool, what: str) -> None:
        s = self.scores[category]
        s.checks += 1
        s.measured = True
        if ok:
            if len(s.passed_examples) < 8:
                s.passed_examples.append(what)
        else:
            s.failed += 1
            s.failures.append(what)

    def note(self, category: str, text: str) -> None:
        if text not in self.scores[category].notes:
            self.scores[category].notes.append(text)

    def finish(self) -> Dict[str, Score]:
        for s in self.scores.values():
            s.value = round(100 * (s.checks - s.failed) / s.checks) if s.checks else None
        return self.scores


def _rubric_score(critique: dict) -> Optional[int]:
    vals = [v for v in (critique.get("scores") or {}).values() if isinstance(v, (int, float))]
    return round(100 * sum(vals) / (len(vals) * RUBRIC_MAX)) if vals else None


def build(verify=None, findings=None, build_result=None, images=None, critique=None,
          visual=None, vision_skipped: str = "") -> dict:
    """Assemble the report. Every argument is optional; what is absent is reported as not measured."""
    b = Builder()

    # -- browser checks, at every viewport ------------------------------------------------
    if verify is not None and getattr(verify, "error", ""):
        b.note("functional", f"browser verification could not run: {verify.error}")
    elif verify is not None:
        for r in getattr(verify, "rows", []) or []:
            cat = route(r.check)
            what = f"{r.viewport}px {r.check}" + (f": {r.detail[:110]}" if r.detail and not r.ok else "")
            b.check(cat, bool(r.ok), what)
            if not r.ok and r.advisory:
                b.note(cat, "some failures are advisory in this tier")
    else:
        b.note("functional", "no browser verification in this run")

    # -- static analysis and the build ---------------------------------------------------
    for f in findings or []:
        if f.sev == "error":
            b.check("technical", False, f"{f.file}:{f.line} {f.msg[:120]}")
    if findings is not None and not any(f.sev == "error" for f in findings):
        b.check("technical", True, "no blocking lint or build errors")
    if build_result is not None:
        ok, output = build_result
        b.check("technical", bool(ok), "project build" + ("" if ok else f": {str(output)[:160]}"))

    # -- assets ----------------------------------------------------------------------------
    if images:
        got = list((images or {}).values()) if isinstance(images, dict) else list(images)
        for r in got:
            src = getattr(r, "src", "") or ""
            fallback = bool(getattr(r, "fallback", False))
            b.check("visual", not fallback,
                    f"image {getattr(r, 'purpose', '')} {src[:60]}" + (" is a placeholder, not a real asset"
                                                                       if fallback else ""))
            alt = (getattr(r, "alt", "") or "").strip()
            b.check("accessibility", bool(alt), f"alt text for {getattr(r, 'purpose', '')} image"
                    + ("" if alt else " is missing"))

    # -- the vision critique ----------------------------------------------------------------
    rub = _rubric_score(critique or {})
    if rub is not None:
        s = b.scores["visual"]
        s.measured = True
        s.notes.append(f"vision rubric {rub}/100 over {len(critique.get('scores') or {})} dimensions"
                       + (" (reused from the cached round)" if (visual or {}).get("cached") else ""))
        for f in (critique or {}).get("fixes") or []:
            b.check("visual", False, f"critique: {f.get('selector', '')} {f.get('property', '')} "
                                     f"- {str(f.get('why', ''))[:90]}")
        if not ((critique or {}).get("fixes")):
            b.check("visual", True, "vision critique found nothing to fix")
    elif vision_skipped:
        b.note("visual", vision_skipped)

    # -- visual regression ------------------------------------------------------------------
    for r in (visual or {}).get("viewports") or []:
        if r.get("regression"):
            b.note("visual", f"{r['viewport']} changed {r['diff'] * 100:.1f}% since the previous round")

    scores = b.finish()
    return {"version": 1, "at": time.time(),
            "scores": {k: s.as_dict() for k, s in scores.items()},
            "measured": [k for k, s in scores.items() if s.measured],
            "not_measured": [k for k, s in scores.items() if not s.measured]}


def table(report: dict) -> str:
    """Plain-text scorecard for the terminal and the run log."""
    out = ["QUALITY (each score is the share of checks that actually ran and passed)"]
    for c in CATEGORIES:
        d = (report.get("scores") or {}).get(c) or {}
        s = Score(c, d.get("value"), d.get("measured", False), d.get("checks", 0), d.get("failed", 0),
                  [], d.get("failures") or [], d.get("notes") or [])
        out.append("  " + s.line())
        for f in s.failures[:4]:
            out.append(f"      - {f}")
    if report.get("not_measured"):
        out.append("  not measured: " + ", ".join(report["not_measured"])
                   + "  (no score is reported for these rather than assuming a pass)")
    return "\n".join(out)


def save(workspace, report: dict) -> Optional[Path]:
    """Write the report into the workspace so the UI and a later run can read it. None on failure."""
    try:
        p = Path(workspace) / ".tandem" / "quality.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return p
    except OSError:
        return None


def load(workspace) -> dict:
    try:
        return json.loads((Path(workspace) / ".tandem" / "quality.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
