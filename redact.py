"""Mask secrets in anything that reaches a log, the terminal or an error card.

Masks (1) every key currently stored in Credential Manager, (2) `Bearer ...`
tokens, (3) well-known key shapes (sk-..., nvapi-..., gsk_..., AIza...), and
(4) sensitive-looking header values from settings.
"""
import logging
import re
import threading

_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=\-]{6,}"),
    re.compile(r"(?i)((?:x-api-key|api[_-]?key|authorization)\s*[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9._~+/=\-]{6,}"),
    re.compile(r"\b(sk-(?:ant-|or-v1-|proj-)?)[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b(nvapi-)[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b(ak_)[A-Za-z0-9]{16,}"),
    re.compile(r"\b(gsk_)[A-Za-z0-9]{8,}"),
    re.compile(r"\b(AIza)[0-9A-Za-z_\-]{20,}"),
]
_URI_PASSWORD = re.compile(r"((?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|redis)://[^:/\s\"'<>]+:)[^@\s\"'<>{}$]+(?=@)", re.I)
_PATTERNS.append(_URI_PASSWORD)              # the password inside a database address
_MASK = "***REDACTED***"

_lock = threading.Lock()
_known: set = set()


def register(secret: str) -> None:
    if secret and len(secret) >= 6:
        with _lock:
            _known.add(secret)


def refresh() -> None:
    """Reload the stored keys (and sensitive header values) into the mask list."""
    try:
        from providers import PRESETS
        import secrets_store
        import settings as _settings
        # tandem_proxy_client: the token Tandem's Claude Code sessions present to the local proxy
        ids = set(PRESETS) | set(_settings.get().providers.keys()) | {"tandem_proxy_client"}
        found = {k for pid in ids if (k := secrets_store.get_key(pid))}
        for h in _settings.get().sensitive_header_values():
            found.add(h)
        with _lock:
            _known.clear()
            _known.update(found)
    except Exception:
        pass


def redact(text) -> str:
    if not isinstance(text, str) or not text:
        return text if isinstance(text, str) else str(text)
    with _lock:
        known = sorted(_known, key=len, reverse=True)
    for s in known:
        if s in text:
            text = text.replace(s, _MASK)
    for pat in _PATTERNS:
        text = pat.sub(lambda m: m.group(1) + _MASK if m.groups() else _MASK, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:
            pass
        return True


def install_logging_filter() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, RedactingFilter) for f in root.filters):
        root.addFilter(RedactingFilter())
    for h in root.handlers:
        h.addFilter(RedactingFilter())
