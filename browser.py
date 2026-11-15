import os
import re

from preview import ensure_server

MAX_DOM_CHARS = 12000

# The browser asks for these on its own; a missing one is not a site defect.
NOISE_URLS = ("favicon.ico", "/apple-touch-icon", "devtools")


def _is_noise(url: str) -> bool:
    return any(n in (url or "") for n in NOISE_URLS)


def _clean_dom(html: str, max_chars: int = MAX_DOM_CHARS) -> str:
    html = re.sub(r"<script\b[^<]*(?:(?!</script>)<[^<]*)*</script>", "[Script]", html, flags=re.IGNORECASE)
    html = re.sub(r"<style\b[^<]*(?:(?!</style>)<[^<]*)*</style>", "[CSS]", html, flags=re.IGNORECASE)
    html = re.sub(r"<svg\b[^<]*(?:(?!</svg>)<[^<]*)*</svg>", "<svg>[SVG]</svg>", html, flags=re.IGNORECASE)
    if len(html) > max_chars:
        html = html[:max_chars] + "\n... [DOM truncated]"
    return html


def _resolve_target(target: str, current_workspace_path: str) -> str:
    """Map a workspace-relative path to a real http:// URL.

    file:// cannot be used here: Chrome blocks ES modules and fetch() from it,
    so any built app (Vite, webpack) renders blank with a CORS error. The local
    preview server gives the page a normal HTTP origin.
    """
    abs_path = target if os.path.isabs(target) else os.path.join(current_workspace_path, target)
    abs_path = os.path.abspath(abs_path)
    root = os.path.abspath(current_workspace_path)

    try:
        rel = os.path.relpath(abs_path, root)
    except ValueError:                       # different drive on Windows
        rel = None

    if rel and not rel.startswith(".."):
        base_url = ensure_server(root)
        return f"{base_url}/{rel.replace(os.sep, '/')}"

    # Outside the workspace: serve that file's own directory instead.
    base_url = ensure_server(os.path.dirname(abs_path))
    return f"{base_url}/{os.path.basename(abs_path)}"


def browser_action(data: dict, current_workspace_path: str, logger_callback) -> dict:
    """Drive a real browser and report back what actually rendered.

    Returns {"text": <report for the model>, "ok": bool, "errors": [...]}.
    'ok' means the page loaded, produced no JS errors, and rendered visible
    content -- that is what the agent's completion gate checks.
    """
    action   = data.get("action")
    selector = data.get("selector")
    text     = data.get("text") or ""
    target   = data.get("url_or_path")

    def fail(msg):
        logger_callback(msg, is_error=True)
        return {"text": msg, "ok": False, "errors": [msg]}

    if action not in ("navigate", "click", "type"):
        return fail(f"Browser error: unsupported action '{action}' (use navigate|click|type)")
    if action in ("click", "type") and not selector:
        return fail(f"Browser error: '{action}' requires a 'selector'")

    try:
        # Imported lazily so a missing Playwright install only breaks browser tools.
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        return fail(f"Browser error: Playwright is not installed ({e}). "
                    "Run: pip install playwright && playwright install chromium")

    console_errors = []
    page_errors = []
    failed_requests = []
    http_errors = []
    browser = None

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False, slow_mo=300)
            page = browser.new_page()

            # Without these listeners a React app that fails to mount looks
            # exactly like one that works -- the DOM alone tells you nothing.
            def on_console(m):
                if m.type != "error":
                    return
                url = (m.location or {}).get("url", "") or ""
                if _is_noise(url):
                    return
                console_errors.append(f"{m.text}{f'  [{url}]' if url else ''}")

            page.on("console", on_console)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("requestfailed",
                    lambda r: None if _is_noise(r.url)
                    else failed_requests.append(f"{r.url} ({r.failure or 'failed'})"))

            if target and not target.startswith(("http://", "https://", "file://")):
                target = _resolve_target(target, current_workspace_path)

            if action == "navigate":
                if not target:
                    return fail("Browser error: 'navigate' requires 'url_or_path'")
                logger_callback(f"Navigate -> {target}", is_error=False)
                response = page.goto(target, wait_until="load", timeout=20000)
            else:
                response = page.goto(target or _resolve_target("index.html", current_workspace_path),
                                     wait_until="load", timeout=20000)

            # A 404 here usually means the file was never written or never built.
            if response is not None and response.status >= 400:
                http_errors.append(f"HTTP {response.status} for {response.url} "
                                   "- that file does not exist yet")

            if action == "type":
                logger_callback(f"Type '{text}' -> {selector}", is_error=False)
                page.wait_for_selector(selector, timeout=5000)
                page.fill(selector, text)
            elif action == "click":
                logger_callback(f"Click -> {selector}", is_error=False)
                page.wait_for_selector(selector, timeout=5000)
                page.click(selector)

            page.wait_for_timeout(1500)  # let framework mount and effects settle

            body_text = (page.inner_text("body") or "").strip()
            dom = _clean_dom(page.content())
            title = page.title()

        errors = http_errors + page_errors + console_errors + failed_requests
        blank = len(body_text) < 30

        parts = [f"Action '{action}' done.",
                 f"Page title: {title!r}",
                 f"Visible text length: {len(body_text)} chars"]
        if blank:
            parts.append("PROBLEM: the page rendered almost no visible text -- "
                         "it is blank or the app failed to mount.")
        if http_errors:
            parts.append("HTTP ERRORS:\n" + "\n".join(f"  - {e}" for e in http_errors))
        if page_errors:
            parts.append("JS EXCEPTIONS:\n" + "\n".join(f"  - {e}" for e in page_errors[:10]))
        if console_errors:
            parts.append("CONSOLE ERRORS:\n" + "\n".join(f"  - {e}" for e in console_errors[:10]))
        if failed_requests:
            parts.append("FAILED REQUESTS (missing files / bad paths):\n"
                         + "\n".join(f"  - {r}" for r in failed_requests[:10]))
        if not errors and not blank:
            parts.append("VERIFIED: page loaded with no console errors and rendered content.")
        parts.append(f"DOM:\n{dom}")

        report = "\n".join(parts)
        if errors or blank:
            logger_callback(f"Verification failed: {len(errors)} error(s), blank={blank}", is_error=True)
        else:
            logger_callback("Verification passed: no console errors, content rendered", is_error=False)
        return {"text": report, "ok": (not errors and not blank), "errors": errors}

    except Exception as e:
        return fail(f"Browser error: {e}")
    finally:
        # The old code only closed on the happy path, leaking a Chromium process per failure.
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
