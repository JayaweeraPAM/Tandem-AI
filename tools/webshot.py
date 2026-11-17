"""Headless screenshots of the web UI (Chromium, the same engine as WebView2), independent of the desktop.

    python tools/webshot.py PAGE OUT.png [--size 1280x800] [--wallpaper Ember|none|PATH] [--reduce] [--eval JS]

The page is served over http from webui/ (so the icon sprite and fonts load as in the app). A mock bridge
(window.TANDEM_MOCK) can be injected by pages that need data."""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import socket
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def serve(directory: Path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Quiet, directory=str(directory)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def backdrop_js(spec: str) -> str:
    import wallpaper
    if spec == "none":
        return ""
    cfg = {"path": spec} if Path(spec).is_file() else {"preset": spec}
    cfg.update(wallpaper.PRESETS.get(spec, {}).get("look", {}))
    b = wallpaper.web_backdrop(cfg, (1920, 1080))
    if not b:
        return ""
    return (f"document.documentElement.style.setProperty('--wallpaper', 'url({b['data_url']})');"
            f"document.documentElement.style.setProperty('--wallpaper-dim', '{b['dim']}');"
            + ("document.documentElement.classList.add('wall-emblem');" if cfg.get("preset") == "Neural" else ""))


def shoot(page_rel: str, out: str, size=(1280, 800), wall="Neural", reduce=False, js="", wait_ms=500):
    from playwright.sync_api import sync_playwright
    srv, port = serve(ROOT / "webui")
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            pg = b.new_page(viewport={"width": size[0], "height": size[1]})
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            sep = "&" if "?" in page_rel else "?"
            pg.goto(f"http://127.0.0.1:{port}/{page_rel}{sep}mock=1", wait_until="load")
            pre = backdrop_js(wall)
            if reduce:
                pre += "document.documentElement.classList.add('reduce-effects');"
            if pre:
                pg.evaluate(pre)
            if js:
                pg.evaluate(js)
            pg.wait_for_timeout(wait_ms)
            pg.screenshot(path=out)
            b.close()
            return errors
    finally:
        srv.shutdown()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("out")
    ap.add_argument("--size", default="1280x800")
    ap.add_argument("--wallpaper", default="Neural")
    ap.add_argument("--reduce", action="store_true")
    ap.add_argument("--eval", default="")
    ap.add_argument("--wait", type=int, default=500)
    a = ap.parse_args()
    w, h = (int(v) for v in a.size.split("x"))
    errs = shoot(a.page, a.out, (w, h), a.wallpaper, a.reduce, a.eval, a.wait)
    print(json.dumps({"out": a.out, "errors": errs}))
