# Tandem AI web UI (Apple-style redesign)

Decision (2026-11-17): the UI moves from CustomTkinter to a web view so materials can use real
`backdrop-filter`. The Python engine (agent_core, orchestrator, llm, settings, images, verifier) is unchanged.

## Architecture
```
tandem_web.py            entry point: pywebview window (Edge WebView2 on Windows), frameless, serves webui/
webbridge.py             Api class exposed to JS (window.pywebview.api.*) + WebDelegate (the engine's "ui")
webui/
  index.html             one page, all views
  css/tokens.css         THE single source of truth: colour, type, space, radius, materials, motion
  css/components.css     component library (buttons, segmented, fields, popover menu, switch, slider, chip,
                         tooltip, toast, context menu, grouped list, scrollbars, focus ring)
  css/app.css            screen layout only (uses tokens; no raw colours or sizes)
  js/ui.js               component behaviours (popover select, tooltip, toast, context menu, segmented thumb)
  js/app.js              views, state, bridge calls, event stream from Python
  assets/fonts           Inter variable (OFL), bundled for offline use
  assets/icons           Lucide sprite (ISC), <use href="...#icon">
```
* Python -> JS: the WebDelegate queues events; JS polls `api.events()` every 100 ms (batched), so engine
  threads never touch the window directly. JS -> Python: `api.*` calls (run, stop, settings, files, diff, editor).
* Blocking engine questions (`ask_user`, plan approval) wait on a threading.Event resolved by `api.answer(id, value)`.
* The Tk app (`agent.py`) keeps working until the web UI covers every view; then it becomes the fallback.

## Phases (commit + screenshots after each)
1 tokens + materials + assets  2 component library (gallery page)  3 window chrome + status bar
4 sidebar  5 agent mode + composer  6 inspector  7 diff / monitor / editor / terminal
8 settings sheet + command palette  9 polish (motion, spacing, contrast at 1280x800 and 1920x1080,
dark / bright / no wallpaper)

## Materials
Four glass levels (ultra-thin 12px/0.35, thin 20/0.48, regular 30/0.60, thick 40/0.72) with saturate(180%),
0.5px hairline, inner top highlight, layered shadow. The wallpaper is pre-blurred ONCE in Python (cached bitmap,
vignette, adaptive dim from measured luminance, 2-3% noise) and set as the page background; panels then blur
only what is behind them. Reduce effects = solid elevated surfaces, no backdrop-filter, no animation.
At most 3 simultaneous blurred layers (sidebar, centre, inspector); popovers use the thick level.
