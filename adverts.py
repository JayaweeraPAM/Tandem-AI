"""Adverts that a free provider puts inside a model's reply.

Seen in a build: a paragraph starting with "**Sponsored:**" and, below it, a line that is only a link to an ad
network. The coder then treats it as part of its own plan ("should I use the sponsored option?"). Only that shape is
removed: the marker at the start of a line AND a click-tracking link right after it. A page that really has a
"Sponsored" section keeps its text. Tool calls (the files being written) are never touched.
"""
from __future__ import annotations

import re

_LINK = (r"\[[^\]\n]*\]\(\s*https?://(?:[\w.-]*\btrygravity\.com/[^)\s]*"
         r"|[^)\s]*/(?:go|click|c|r)/[0-9a-f]{8}-[0-9a-f-]{27,}[^)\s]*)\s*\)")
_MARK = r"[ \t>]*(?:\*\*|__)?Sponsored:?(?:\*\*|__)?:?"
_BLOCK = re.compile(r"(?im)^" + _MARK + r"[^\n]*(?:\n(?![ \t]*\n)[^\n]*)*?(?:\n[ \t]*){0,3}" + _LINK + r"[ \t]*(?:\n[ \t]*)*")
_START = re.compile(r"(?im)^" + _MARK)
_HOLD = 2000                                     # an advert is short: longer text after the marker is let through


def strip(text: str) -> str:
    """`text` without adverts (unchanged, the same object, when there are none)."""
    if not text or "ponsored" not in text.lower():
        return text
    return _BLOCK.sub("", text)


class StreamFilter:
    """The same for a reply that arrives in pieces. Text is passed on at once; only a line that may begin an
    advert is held back until it is clear what it is."""

    def __init__(self):
        self.buf, self.bol, self.removed = "", True, 0

    def _emit(self, s: str) -> str:
        if s:
            self.bol = s.endswith("\n")
        return s

    def _clean(self, s: str) -> str:
        # a piece that continues a line cannot start an advert there
        out = strip(s) if self.bol else strip("\0" + s)[1:]
        self.removed += out != s
        return out

    def feed(self, text: str) -> str:
        self.buf += text or ""
        buf, lead = self.buf, "" if self.bol else "\0"
        m = _START.search(lead + buf)
        if m:
            at = m.start() - len(lead)
            head, rest = buf[:at], buf[at:]
            block = _BLOCK.match(rest)
            if block and block.end() < len(rest):          # the advert is over: something else follows
                self.buf = ""
                out = self._emit(head)
                self.removed += 1
                return out + self.feed(rest[block.end():])
            if len(rest) > _HOLD and not block:
                self.buf = ""
                return self._emit(buf)
            self.buf = rest
            return self._emit(head)
        nl = buf.rfind("\n") + 1                            # could the last line still become the marker?
        line = buf[nl:]
        if (nl or self.bol) and self._maybe(line):
            self.buf = line
            return self._emit(buf[:nl])
        self.buf = ""
        return self._emit(buf)

    @staticmethod
    def _maybe(line: str) -> bool:
        s = line.lstrip(" \t>").lower()
        return any(p.startswith(s) for p in ("**sponsored", "__sponsored", "sponsored"))

    def flush(self) -> str:
        s, self.buf = self.buf, ""
        return self._emit(self._clean(s))
