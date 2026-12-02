"""Incremental NDJSON parser for Claude Code's `--output-format stream-json`.

Bytes arrive in arbitrary pieces: one read may hold half an event, several events, or the tail of one and
the head of the next. feed() keeps the partial line, yields every complete event in order, and turns a line
that is not JSON into a `_malformed` event (with the raw text) instead of raising - one bad line must never
stop the stream. A runaway line longer than MAX_LINE is cut off and reported, never buffered forever.
"""
from __future__ import annotations

import codecs
import json
from typing import Iterator

MAX_LINE = 64 * 1024 * 1024


class NDJSONParser:
    def __init__(self, max_line: int = MAX_LINE):
        self._buf = ""
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="replace")   # a split multi-byte char is fine
        self.max_line = max_line
        self.malformed = 0
        self.events = 0
        self._overflow = False

    def feed(self, data) -> Iterator[dict]:
        if isinstance(data, (bytes, bytearray)):
            data = self._dec.decode(bytes(data))
        if not data:
            return
        self._buf += data
        while True:
            nl = self._buf.find("\n")
            if nl < 0:
                break
            line, self._buf = self._buf[:nl], self._buf[nl + 1:]
            if self._overflow:                      # the rest of an over-long line: drop it
                self._overflow = False
                continue
            ev = self._parse(line)
            if ev is not None:
                yield ev
        if len(self._buf) > self.max_line:
            self.malformed += 1
            self._overflow = True
            head = self._buf[:300]
            self._buf = ""
            yield {"type": "_malformed", "raw": head, "error": f"line longer than {self.max_line} bytes"}

    def close(self) -> Iterator[dict]:
        """End of stream: whatever is left is the last line (or a cut-off one)."""
        rest = self._buf + self._dec.decode(b"", final=True)
        self._buf = ""
        if rest.strip() and not self._overflow:
            ev = self._parse(rest, final=True)
            if ev is not None:
                yield ev

    def _parse(self, line: str, final: bool = False):
        line = line.strip().lstrip("﻿")
        if not line:
            return None
        try:
            ev = json.loads(line)
        except ValueError as e:
            self.malformed += 1
            return {"type": "_malformed", "raw": line[:2000],
                    "error": ("the stream ended in the middle of an event: " if final else "") + str(e)}
        if not isinstance(ev, dict):
            self.malformed += 1
            return {"type": "_malformed", "raw": line[:2000], "error": "not a JSON object"}
        self.events += 1
        return ev
