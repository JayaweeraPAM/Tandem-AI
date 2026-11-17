"""Write protection: validate content BEFORE it touches disk, write atomically, keep a last-good backup.

A bad write is refused with a reason the model can act on, and the file on disk is left exactly as it
was (or restored from the backup if it was damaged)."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Optional

MIN_CHARS = 20
SHRINK_LIMIT = 0.30                     # a verified file may not shrink by more than 30%
BACKUP_DIR = Path(".tandem") / "backups"

PLACEHOLDER_RX = re.compile(
    r"(add (two|three|four|\d+|more|the rest)\b[^\n]{0,60}\b(here|below|above)|\bTODO\b|\bFIXME\b|"
    r"\.\.\.\s*rest of|rest of (the )?(file|code|page)|your code here|\.\.\.\s*omitted|"
    r"<!--\s*\.\.\.\s*-->|//\s*\.\.\.\s*$|/\*\s*\.\.\.\s*\*/|\blorem ipsum\b|"
    r"\bplaceholder (?:javascript|js|script|code|logic)\b|\bfor future functionality\b|\bimplement(?:ation)? (?:goes|will go) here\b)",
    re.IGNORECASE | re.MULTILINE)

CUT_MSG = "Your reply was cut off or empty. Resend the complete file."


def _balanced(text: str, pairs: str) -> bool:
    """Brace balance, ignoring strings and comments roughly (good enough to catch truncation)."""
    stack, i, n = [], 0, len(text)
    opens = {pairs[k]: pairs[k + 1] for k in range(0, len(pairs), 2)}
    closes = set(opens.values())
    quote = ""
    while i < n:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote or (c == "\n" and quote != "`"):
                quote = ""
        elif c in "\"'`":
            quote = c
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        elif c in opens:
            stack.append(opens[c])
        elif c in closes:
            if not stack or stack.pop() != c:
                return False
        i += 1
    return not stack and not quote


def truncation_problem(path: str, body: str) -> str:
    """'' when the content looks complete for its file type, else what is wrong."""
    ext = Path(path).suffix.lower()
    low = body.lower()
    if ext in (".html", ".htm"):
        if "</html>" not in low:
            return "the HTML has no closing </html>; the file was cut off"
        for tag in ("body", "head"):
            if f"<{tag}" in low and f"</{tag}>" not in low:
                return f"<{tag}> is never closed; the file was cut off"
        if re.search(r"<style[^>]*>", low) and "</style>" not in low:
            return "an inline <style> block is never closed"
    elif ext == ".css":
        # CSS has no // comments: blank url(...) contents first, or "url(https://...)" hides its own ")"
        css = re.sub(r"url\(\s*(?:\"[^\"]*\"|'[^']*'|[^)]*)\s*\)", "url()", re.sub(r"/\*.*?\*/", "", body, flags=re.S))
        if not _balanced(css, "{}()"):
            return "the CSS has unbalanced braces; the file was cut off"
    elif ext in (".js", ".mjs", ".ts", ".tsx", ".jsx"):
        if not _balanced(body, "{}()[]"):
            return "the script has unbalanced brackets; the file was cut off"
    elif ext == ".json":
        try:
            json.loads(body)
        except ValueError as e:
            return f"invalid JSON ({e})"
    return ""


EDIT_MARKER_RX = re.compile(r"^\s*(<<<\s*(?:EDIT|SEARCH)(?![A-Za-z])|<{5,7}\s*SEARCH|>{5,7}\s*REPLACE|<<<END>>>)", re.M)


def check_write(path: str, body: str, before: Optional[str], verified: bool) -> str:
    """Returns '' when the write may proceed, else the refusal text for the model."""
    if not isinstance(body, str) or len(body.strip()) < MIN_CHARS:
        return CUT_MSG + f" (got {len((body or '').strip())} characters)"
    prob = truncation_problem(path, body)
    if prob:
        return f"{CUT_MSG} Problem: {prob}. The file on disk was NOT changed."
    if re.search(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]{120,}", body) or re.search(r"[A-Za-z0-9+/=]{400,}", body):
        return ("The file contains a base64 / data: blob. Never embed base64 or data URIs: for an image placeholder use "
                "a CSS gradient on a div, or a short inline <svg> (under 300 characters). The file on disk was NOT changed.")
    if EDIT_MARKER_RX.search(body):
        return ("The reply contains edit markers (<<<EDIT / <<<SEARCH / ===== / >>>>>>> REPLACE) instead of file "
                "content. Write the actual file contents only. The file on disk was NOT changed.")
    m = PLACEHOLDER_RX.search(body)
    if m:
        return (f"The file contains a placeholder ({m.group(0).strip()!r}). Write the COMPLETE file with all "
                "content filled in, no TODOs or 'add more here' comments. The file on disk was NOT changed.")
    if verified and before and len(before) > 200 and len(body) < len(before) * (1 - SHRINK_LIMIT):
        pct = round(100 * (1 - len(body) / len(before)))
        return (f"This rewrite is {pct}% shorter than the verified version ({len(before)} -> {len(body)} chars). "
                "A verified file may not shrink by more than 30%; keep all existing content and only change what "
                "the step needs. The file on disk was NOT changed.")
    return ""


def backup_path(workspace, target) -> Path:
    rel = os.path.relpath(str(target), str(workspace)).replace("\\", "/").replace("/", "__")
    return Path(workspace) / BACKUP_DIR / (rel + ".good")


def backup(workspace, target) -> None:
    """Keep the current (accepted) version as the last-good backup before it is replaced."""
    t = Path(target)
    try:
        if t.is_file() and t.stat().st_size >= MIN_CHARS:
            bp = backup_path(workspace, t)
            bp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(t, bp)
    except OSError:
        pass


def restore_if_damaged(workspace, target) -> Optional[int]:
    """If `target` is empty/near-empty but a last-good backup exists, restore it. Returns the chars restored."""
    t = Path(target)
    bp = backup_path(workspace, t)
    try:
        damaged = t.is_file() and t.stat().st_size < MIN_CHARS
        if damaged and bp.is_file():
            shutil.copy2(bp, t)
            return t.stat().st_size
    except OSError:
        pass
    return None


def atomic_write(target, body: str) -> None:
    """Write to a temp file, verify, then replace. A crash can never leave a half-written file.
    Code files are sanitized on the way (soft hyphens, zero-width and other invisible characters removed)."""
    t = Path(target)
    import autofix
    body = autofix.sanitize_file_body(str(t), body)
    t.parent.mkdir(parents=True, exist_ok=True)
    tmp = t.with_name(t.name + ".tandem-tmp")
    data = body.encode("utf-8")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if tmp.stat().st_size != len(data):
        tmp.unlink(missing_ok=True)
        raise OSError("temp file size mismatch")
    os.replace(tmp, t)
