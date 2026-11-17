"""Tandem AI with the web UI (pywebview + Edge WebView2). The Tk app (agent.py) remains available.

    python tandem_web.py            # normal launch
    python tandem_web.py --debug    # with the WebView2 developer tools
"""
from __future__ import annotations

import sys
from pathlib import Path

import webview

ROOT = Path(__file__).resolve().parent


def create(api=None, debug: bool = False):
    from webbridge import Api
    api = api or Api()
    win = webview.create_window("Tandem AI", str(ROOT / "webui" / "index.html"), js_api=api, width=1440, height=900,
                                min_size=(980, 640), frameless=True, easy_drag=False, background_color="#0b0b0e",
                                text_select=False)
    api.bind_window(win)
    return api, win


def main():
    debug = "--debug" in sys.argv
    create(debug=debug)
    webview.start(debug=debug, http_server=True, private_mode=False)


if __name__ == "__main__":
    main()
