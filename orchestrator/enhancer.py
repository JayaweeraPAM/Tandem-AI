"""Stage 1: turn a few plain words into an EnhancedSpec (cloud call, strict JSON)."""
from __future__ import annotations

import json

from orchestrator import library, schemas
from orchestrator.ask import ask_json
from orchestrator.scheduler import PRIO_PM


def build_prompt(raw_request: str, hints: str = "", answers=None, tier_hint: str = "") -> str:
    parts = [library.prompt("enhancer.md"),
             "\n\n=== USER REQUEST ===\n" + raw_request.strip()]
    if hints.strip():
        parts.append("\n=== CONTEXT HINTS FROM THE USER (follow them) ===\n" + hints.strip())
    if tier_hint:
        parts.append(f"\n=== SIZE ===\nThe user picked a project size of: {tier_hint}. Scope the spec to match.")
    if answers:
        parts.append("\n=== ANSWERS TO YOUR EARLIER QUESTIONS ===\n" + "\n".join(
            f"Q: {q}\nA: {a}" for q, a in answers) +
            "\nDo not ask these again. Ask no further blocking questions.")
    parts.append("\n=== ALLOWED project_type VALUES ===\n" + ", ".join(
        f"{k} ({v.get('description', '')[:70]})" for k, v in library.templates().items()))
    parts.append("\nReply with ONE raw JSON object (the EnhancedSpec) and nothing else.")
    return "\n".join(parts)


def enhance(rt, raw_request: str, hints: str = "", answers=None, tier_hint: str = "") -> dict:
    """Raises ask.ModelFailed. Never substitutes a default spec."""
    return ask_json(rt, "cloud", build_prompt(raw_request, hints, answers, tier_hint),
                    schemas.validate_spec, agent="enhancer", priority=PRIO_PM)


def spec_digest(spec: dict, limit: int = 2600) -> str:
    """Compact spec text for other prompts."""
    text = json.dumps({k: spec[k] for k in ("goal", "project_type", "features", "non_functional", "stack",
                                             "acceptance_criteria", "assumptions")}, indent=1)
    return text if len(text) <= limit else text[:limit] + "\n... (trimmed)"
