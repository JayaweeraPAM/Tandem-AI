"""Tandem AI launcher. The app is the web UI (pywebview + Edge WebView2); see tandem_web.py.

    python agent.py            # normal launch
    python agent.py --debug    # with the WebView2 developer tools
"""
import sys

if __name__ == "__main__":
    try:
        import tandem_web
    except ImportError as e:
        sys.exit(f"Tandem AI needs pywebview ({e}). Install it with: pip install -r requirements.txt")
    tandem_web.main()
