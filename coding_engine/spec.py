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
    if getattr(ui, "design_brief", None):
        prompt += ("\n\nThis has a user interface: the WIREFRAME draws its SCREENS (landing page and each main app screen), never "
                   "the files, modules or server.")
    if getattr(ui, "no_photos", False):
        prompt += ("\n\nThis is a software product: draw no photos. The hero has a preview of the app's own main screen, the "
                   "feature cards small drawn interface details, people are initials.")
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


def build(ui, goal: str, goal_type: str, hints: str = "", log=lambda s: None, engine: str = "") -> dict:
    """{'ok', 'markdown', 'path', 'plan_steps', 'visual', 'error'}. Never raises."""
    import agent_core
    import design_brief
    import handoff
    # a Claude Code web build on the base kit needs a short plan, not CSS in prose (see agent_core.COMPACT_RULES)
    ui.plan_fast = engine == "claude_code"
    ui.plan_compact = ui.plan_fast and agent_core._is_visual(goal_type, goal) and (
        True if agent_core.detect_stack(goal, hints) == "static" else "app")
    try:
        plan, brief = agent_core.generate_plan(ui, goal, goal_type, hints,
                                               getattr(ui, "get_brainstorming_model", lambda: "")())
    except agent_core.PlannerFailed as e:
        return {"ok": False, "error": f"the Planner failed: {e.reason}"}
    except Exception as e:
        return {"ok": False, "error": f"the Planner failed: {type(e).__name__}: {e}"}
    finally:
        ui.plan_compact = ui.plan_fast = False
    from . import stack
    st = stack.wanted(goal, hints, goal_type)
    renamed = stack.tidy_plan(st, goal, plan, getattr(ui, "file_map", None))
    if renamed:
        log(f"Plan: {len(renamed)} path(s) corrected for {st['name']} ("
            + ", ".join(f"{a} -> {b or 'left out'}" for a, b in list(renamed.items())[:4])
            + (", ..." if len(renamed) > 4 else "") + ")")
    from . import completeness
    noted = completeness.tidy_paths(plan, getattr(ui, "file_map", None))
    if noted:
        log(f"Plan: {len(noted)} path(s) cleaned (" + ", ".join(list(noted)[:3]) + ")")
    sub = "" if st and st["id"] not in ("vue", "svelte") else completeness.planned_front(
        [r.get("path") for r in getattr(ui, "file_map", None) or []] + [f for s in plan.steps for f in (s.files or [])],
        goal)
    visual = bool((getattr(ui, "design_ctx", None) or {}).get("visual"))
    log("Planner: drawing the structure (ASCII wireframe) and the acceptance checks")
    ui.plan_fast = engine == "claude_code"
    try:
        wf = _wireframe(ui, goal, goal_type, hints, plan)
    finally:
        ui.plan_fast = False
    b = getattr(ui, "design_brief", None)
    if visual and b:
        from . import image_fix
        if not getattr(ui, "image_needs", None) and not getattr(ui, "no_photos", False):
            # the Planner named no photos: one per content item (its own title / place) and a hero, so the coder
            # never has to make up an image URL
            ui.image_needs = image_fix.derive_needs(goal, getattr(ui, "site_content", None))
            ui.image_result = None
            log(f"Images: the Planner named none; searching {len(ui.image_needs)} from the content "
                "(" + ", ".join(n["query"] for n in ui.image_needs[:6])
                + (", ..." if len(ui.image_needs) > 6 else "") + ")")
        # empty folders from the file map help a plain site; a React/Vite build makes its own tree, and an empty
        # src/ at the root made the coder scaffold the real app into a subfolder instead (two src/ folders)
        made = [] if agent_core.detect_stack(goal, hints) == "framework" else             handoff.scaffold_dirs(ui.current_workspace_path, getattr(ui, "file_map", None) or [])
        if made:
            log("Structure: created " + ", ".join(m + "/" for m in made))
        if getattr(ui, "image_needs", None):
            log("Images: fetching licensed photos for the design")
        try:
            agent_core._fetch_images(ui, limit=16)
        except Exception as e:
            log(f"Images: skipped ({type(e).__name__})")
    img = getattr(ui, "image_result", None) or {}
    kit = False
    import webkit
    css_name, js_name = webkit.asset_names(goal, hints, [r.get("path") for r in getattr(ui, "file_map", None) or []]
                                           + [f for s in plan.steps for f in (s.files or [])])
    # the kit is plain HTML/CSS/JS: a React/Vite/Vue... build brings its own styling (package.json does not exist
    # yet at this point, so the user's words decide)
    if visual and b and engine == "claude_code" and agent_core.detect_stack(goal, hints) != "framework":
        try:
            if webkit.applies(ui.current_workspace_path):
                webkit.install(ui.current_workspace_path, b, img)
                kit = True
                log("Base kit: ready in .tandem/kit (design tokens + layout + components); merged into "
                    f"{css_name} and {js_name} when the build is done")
        except Exception as e:
            log(f"Base kit: skipped ({type(e).__name__}: {e})")
    if kit:
        text = _kit_markdown(ui, goal_type, hints, plan, wf, b, img, css_name, js_name)
    else:
        text = stack.rename_in(_full_markdown(ui, goal, goal_type, hints, plan, wf, b, img, visual), renamed)
    # the deliverables checklist: what Tandem checks after the coder (coding_engine/completeness.py)
    ui.acceptance_text = wf.get("acceptance", "")
    deliverables = completeness.manifest(
        ui, goal, kit=kit, plan=plan, static=agent_core.detect_stack(goal, hints) == "static", stack=st)
    ui.deliverables = deliverables
    # a one-page site planned without src/ (all files in the root) keeps its own stylesheet: the app kit would
    # bring src/styles/ and "pages in src/pages/", which the request rules out
    flat = completeness.is_single(deliverables) and not any(
        str(r.get("path") or "").lstrip("./").startswith("src/") for r in getattr(ui, "file_map", None) or [])
    # an app (React, Vite...): Tandem's design system goes into src/styles/ so every page shares one look
    ui_base = False
    from . import fullstack
    full = fullstack.detect(goal, hints, goal_type)
    if full and full["frontend"] == "static":
        flat = True                                    # public/ has its own style.css, no src/
    if visual and not flat and engine == "claude_code" and agent_core.detect_stack(goal, hints) == "framework":
        try:
            import settings as _settings
            on = bool((_settings.get().coding_engine().get("claude") or {}).get("ui_base", True))
        except Exception:
            on = True
        if on:
            try:
                webkit.install_app(ui.current_workspace_path, b, img, sub)
                ui_base = True
                text = text.rstrip() + f"\n\n## UI base ({sub + '/' if sub else ''}src/styles/tandem-ui.css)\n" + \
                    webkit.app_contract(st, sub) + "\n"
                log(f"UI base: {sub + '/' if sub else ''}src/styles/tandem-ui.css installed (design tokens + app components); the coder "
                    "builds every page from its classes")
            except Exception as e:
                log(f"UI base: skipped ({type(e).__name__}: {e})")
    if full and getattr(ui, "site_content", None):
        text = text.rstrip() + ("\n\n## Where the content goes\nThe items above (products, dishes, posts...) are records: "
                                + ("put them in " + (full.get("server_dir") or "server") + "/seed.js and load them through the API. " if full["db"] else
                                   "serve them from the API. ")
                                + "Headings and page text stay in the pages.\n")
    if deliverables:
        text = text.rstrip() + "\n\n" + completeness.markdown(deliverables)
    files = list(dict.fromkeys(f for s in plan.steps for f in (s.files or [])))
    path: Optional[Path] = None
    try:
        path = Path(ui.current_workspace_path) / ".tandem" / "spec.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError:
        path = None
    return {"ok": True, "markdown": text, "path": str(path) if path else "", "visual": visual, "kit": kit,
            "css_name": css_name, "js_name": js_name,
            "deliverables": deliverables,
            "plan_steps": len(plan.steps), "files": files,
            "file_map": len(getattr(ui, "file_map", None) or []), "ui_brief": bool(getattr(ui, "ui_brief", None)), "wireframe": wf.get("wireframe", ""),
            "fonts": (b or {}).get("fonts") if visual and b else None,
            "palette": (b or {}).get("palette") if visual and b else None,
            "images": len((img.get("images") or {})) if img else 0,
            "image_srcs": sorted({u for r in (img.get("images") or {}).values()
                                  for u in [r.src] + [p.rsplit(" ", 1)[0] for p in (r.srcset or "").split(", ") if p]})}


def _full_markdown(ui, goal, goal_type, hints, plan, wf, b, img, visual) -> str:
    import design_brief
    import handoff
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
        if getattr(ui, "no_photos", False):
            from . import product_look
            md.append(product_look.CODER_RULES)
        content = getattr(ui, "site_content", None)
        if content:
            from . import image_fix
            content = image_fix.attach(content, getattr(ui, "image_needs", None) or [], img)
            import json
            md.append("## Content (use this exact copy; never placeholder text)\n"
                      + ("" if getattr(ui, "no_photos", False) else "Each item's `image` is its photo, already downloaded: use that path and `image_alt` as is. "
                      "Never write an image URL that is not in this spec (made-up Unsplash/Pexels ids do not exist "
                      "and show as broken images). An item that is a person without an `image` gets their initials in a "
                      "circle.\n") + "```json\n"
                      + json.dumps(content, ensure_ascii=False, indent=1)[:12000] + "\n```\n")
    if wf.get("acceptance"):
        md.append("## Acceptance checks (verify each before finishing)\n" + wf["acceptance"] + "\n")
    if wf.get("error"):
        md.append(f"_(The wireframe call failed: {wf['error']})_\n")
    return "\n".join(md)


def _image_lines(img: dict, needs) -> str:
    """One line per photo: where it goes, its path, size and alt (the <img> pattern is in the kit contract)."""
    imgs = (img or {}).get("images") or {}
    if not imgs:
        return ""
    owner = {n["id"]: (n.get("item_title") or n.get("for") or "") for n in (needs or []) if n.get("id")}
    out = ["Use exactly these files (already in images/); never invent other image paths or URLs. Each photo goes "
           "only where it says."]
    for r in imgs.values():
        best = r.src
        if r.purpose == "hero":                                # the largest local size for the hero
            for part in (r.srcset or "").split(", "):
                if part:
                    best = part.rsplit(" ", 1)[0]
        where = owner.get(r.id) or r.purpose
        out.append(f'- {r.id} -> {where}: {best} ({r.width}x{r.height}) alt="{r.alt}"'
                   + ("  [generated art, no photo found]" if r.fallback else ""))
    if img.get("credits"):
        out.append("Footer credit line (licence): " + " · ".join(img["credits"]))
    return "\n".join(out)


def _kit_markdown(ui, goal_type, hints, plan, wf, b, img, css_name="styles.css", js_name="script.js") -> str:
    """The compact spec for a plain web build on the base kit (~10k chars instead of ~43k): the coder writes
    index.html from the kit's classes, so it needs the structure, the copy and the photos - not CSS in prose."""
    import design_brief
    import json
    import webkit
    md = [f"# Build spec (from Tandem's Planner) - {goal_type}\n"]
    if hints:
        md.append(f"**Context from the user:** {hints}\n")
    titles = [f"{i}. {s.title}" for i, s in enumerate(getattr(plan, "steps", []) or [], 1)]
    if titles:
        md.append("## Plan (section titles)\n" + "\n".join(titles) + "\n")
    if wf.get("wireframe"):
        md.append("## Structure (wireframe)\n```\n" + wf["wireframe"][:3500] + "\n```\n")
    md.append("## Files\n- `index.html` - the page, built from the base kit's classes\n"
              f"- `{css_name}` - brand touches only (short)\n"
              f"- `{js_name}` - only if the page needs behaviour the kit does not have\n")
    md.append("## Base kit\n" + webkit.contract(css_name, js_name) + "\n")
    md.append("## Design\n- Fonts: **" + b["fonts"]["display"] + "** (headings) + **" + b["fonts"]["body"]
              + "** (body). Put this in `<head>`:\n```html\n" + design_brief.font_link(b) + "\n```\n"
              "- Colours, fonts, spacing and radius are already tokens in tandem-base.css (contrast checked): "
              + design_brief.token_names(b, img) + f". Use var(--...) in {css_name}.\n")
    il = _image_lines(img, getattr(ui, "image_needs", None))
    if il:
        md.append("## Images\n" + il + "\n")
    if getattr(ui, "no_photos", False):
        from . import product_look
        md.append(product_look.CODER_RULES)
    content = getattr(ui, "site_content", None)
    if content:
        from . import image_fix
        content = image_fix.attach(content, getattr(ui, "image_needs", None) or [], img)
        md.append("## Content (use this exact copy; never placeholder text)\n```json\n"
                  + json.dumps(content, ensure_ascii=False, separators=(",", ":"))[:7000] + "\n```\n")
    if wf.get("acceptance"):
        md.append("## Acceptance checks (Tandem verifies these in a browser after the build)\n"
                  + wf["acceptance"][:1500] + "\n")
    return "\n".join(md)
