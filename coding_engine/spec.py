"""The Planner's build spec for a Claude Code task.

Before Claude Code (often a local model) writes anything, Tandem's Planner role (often a stronger cloud model)
analyses the goal and fixes the decisions a coder should not have to guess:

  * the plan: steps, and the files each one touches (agent_core.generate_plan, the same Planner call the
    built-in agent uses, with its hooks, design system and validation)
  * an ASCII wireframe: page sections in order for interfaces, modules and data flow for other code
    (one more Planner call)
  * for visual goals, the exact design: Google Fonts <link>, the :root colour tokens for both themes
    (contrast-checked by design_brief.validate), component values, the real site copy, and licensed photos
    already downloaded into the workspace with their exact <img> markup and credits (images.py)

The spec is written to <workspace>/.tandem/spec.md, shown in the Agent view, and sent to Claude Code as part of
its task. Planner failures do not stop the task: Claude Code then works from the goal alone, and says so.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

WIREFRAME_PROMPT = """You are the PLANNER. A coding engine will build the following. Draw its structure so the coder
has nothing to guess.

GOAL ({goal_type}): {goal}
{hints}
PLAN:
{steps}

Reply with ONLY these two sections, no other text:

WIREFRAME:
```
<an ASCII-art wireframe. For a web page or app UI: every section top to bottom (header/nav, hero, content
sections, forms, lists, footer) as boxes drawn with + - | characters, labelled with what each holds and the
CSS class / id to use, about 60 characters wide; show the mobile layout too when it differs (e.g. stacked
columns, a menu button). For code without a UI: modules / files as boxes with arrows showing calls and data
flow, plus the main data shapes.>
```

ACCEPTANCE:
- <5 to 10 concrete, testable checks the finished result must pass (what a user can do and see)>
"""


def _steps_text(plan) -> str:
    out = []
    for s in getattr(plan, "steps", []) or []:
        files = f"  [files: {', '.join(s.files)}]" if getattr(s, "files", None) else ""
        out.append(f"{s.id}. {s.title}{files}\n   {s.instruction.strip()}")
    return "\n".join(out)


def _wireframe(ui, goal: str, goal_type: str, hints: str, plan) -> dict:
    from agent_core import call_planner
    steps = _steps_text(plan) or "(none)"
    ub = getattr(ui, "ui_brief", None)
    if ub and ub.get("sections"):
        import handoff
        steps += ("\n\nSECTIONS YOU ALREADY DECIDED (use exactly these ids and classes in the wireframe):\n"
                  + handoff.ui_text({"sections": ub["sections"]}, "css"))
    prompt = WIREFRAME_PROMPT.format(goal_type=goal_type, goal=goal, steps=steps,
                                     hints=f"CONTEXT FROM THE USER: {hints}\n" if hints else "")
    data = call_planner(ui, prompt)
    if "error" in data:
        return {"error": str(data.get("error"))[:300]}
    text = data.get("response") or ""
    m = re.search(r"```[a-zA-Z]*\n(.*?)```", text, re.S)
    wire = (m.group(1) if m else "").rstrip()
    acc = ""
    a = re.search(r"ACCEPTANCE:\s*\n(.*)", text, re.S)
    if a:
        acc = "\n".join(ln for ln in a.group(1).strip().splitlines() if ln.strip().startswith(("-", "*")))[:3000]
    return {"wireframe": wire[:8000], "acceptance": acc}


def build(ui, goal: str, goal_type: str, hints: str = "", log=lambda s: None) -> dict:
    """{'ok', 'markdown', 'path', 'plan_steps', 'visual', 'error'}. Never raises."""
    import agent_core
    import design_brief
    import handoff
    try:
        plan, brief = agent_core.generate_plan(ui, goal, goal_type, hints,
                                               getattr(ui, "get_brainstorming_model", lambda: "")())
    except agent_core.PlannerFailed as e:
        return {"ok": False, "error": f"the Planner failed: {e.reason}"}
    except Exception as e:
        return {"ok": False, "error": f"the Planner failed: {type(e).__name__}: {e}"}
    visual = bool((getattr(ui, "design_ctx", None) or {}).get("visual"))
    log("Planner: drawing the structure (ASCII wireframe) and the acceptance checks")
    wf = _wireframe(ui, goal, goal_type, hints, plan)
    b = getattr(ui, "design_brief", None)
    if visual and b:
        from . import image_fix
        if not getattr(ui, "image_needs", None):
            # the Planner named no photos: one per content item (its own title / place) and a hero, so the coder
            # never has to make up an image URL
            ui.image_needs = image_fix.derive_needs(goal, getattr(ui, "site_content", None))
            ui.image_result = None
            log(f"Images: the Planner named none; searching {len(ui.image_needs)} from the content "
                "(" + ", ".join(n["query"] for n in ui.image_needs[:6])
                + (", ..." if len(ui.image_needs) > 6 else "") + ")")
        made = handoff.scaffold_dirs(ui.current_workspace_path, getattr(ui, "file_map", None) or [])
        if made:
            log("Structure: created " + ", ".join(m + "/" for m in made))
        log("Images: fetching licensed photos for the design")
        try:
            agent_core._fetch_images(ui, limit=16)
        except Exception as e:
            log(f"Images: skipped ({type(e).__name__})")
    img = getattr(ui, "image_result", None) or {}

    md = [f"# Build spec (from Tandem's Planner)\n\n**Goal ({goal_type}):** {goal}\n"]
    if hints:
        md.append(f"**Context from the user:** {hints}\n")
    if getattr(plan, "reasoning", ""):
        md.append(f"## Analysis\n{plan.reasoning.strip()}\n")
    hand = handoff.spec_markdown(getattr(ui, "file_map", None) or [], getattr(ui, "ui_brief", None))
    if hand:
        md.append(hand)
    if wf.get("wireframe"):
        md.append("## Structure (wireframe) - build exactly this layout\n```\n" + wf["wireframe"] + "\n```\n")
    files = list(dict.fromkeys(f for s in plan.steps for f in (s.files or [])))
    if files:
        md.append("## Files\n" + "\n".join(f"- `{f}`" for f in files) + "\n")
    md.append("## Steps\n" + _steps_text(plan) + "\n")
    if visual and b:
        md.append("## Design (exact values - do not invent others)\n"
                  f"- Fonts: **{b['fonts']['display']}** (headings) + **{b['fonts']['body']}** (body). "
                  "Put this in `<head>`:\n\n```html\n" + design_brief.font_link(b) + "\n```\n"
                  "- Colours: start the main stylesheet with exactly these tokens and use only `var(--...)` for "
                  "colours (contrast already checked):\n\n```css\n" + design_brief.root_css(b, img)
                  + ("\n" + design_brief.theme_css(b) if design_brief.theme_css(b) else "") + "\n```\n"
                  + ("- Light/dark: " + design_brief.THEME_JS + "\n" if b.get("palette_alt") else "")
                  + "\n" + design_brief.COMPONENT_VALUES + "\n")
        try:
            import images
            mb = images.markup_block(img, getattr(ui, "image_needs", None))
        except Exception:
            mb = ""
        if mb:
            md.append("## Images (already downloaded into the workspace)\n" + mb + "\n")
        content = getattr(ui, "site_content", None)
        if content:
            from . import image_fix
            content = image_fix.attach(content, getattr(ui, "image_needs", None) or [], img)
            import json
            md.append("## Content (use this exact copy; never placeholder text)\n"
                      "Each item's `image` is its photo, already downloaded: use that path and `image_alt` as is. "
                      "Never write an image URL that is not in this spec (made-up Unsplash/Pexels ids do not exist "
                      "and show as broken images).\n```json\n"
                      + json.dumps(content, ensure_ascii=False, indent=1)[:12000] + "\n```\n")
    if wf.get("acceptance"):
        md.append("## Acceptance checks (verify each before finishing)\n" + wf["acceptance"] + "\n")
    if wf.get("error"):
        md.append(f"_(The wireframe call failed: {wf['error']})_\n")
    text = "\n".join(md)
    path: Optional[Path] = None
    try:
        path = Path(ui.current_workspace_path) / ".tandem" / "spec.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError:
        path = None
    return {"ok": True, "markdown": text, "path": str(path) if path else "", "visual": visual,
            "plan_steps": len(plan.steps), "files": files,
            "file_map": len(getattr(ui, "file_map", None) or []), "ui_brief": bool(getattr(ui, "ui_brief", None)), "wireframe": wf.get("wireframe", ""),
            "fonts": (b or {}).get("fonts") if visual and b else None,
            "palette": (b or {}).get("palette") if visual and b else None,
            "images": len((img.get("images") or {})) if img else 0,
            "image_srcs": sorted({u for r in (img.get("images") or {}).values()
                                  for u in [r.src] + [p.rsplit(" ", 1)[0] for p in (r.srcset or "").split(", ") if p]})}
