"""Editor document logic with no GUI: file classification, load/save, dirty state, on-disk change
detection and the large/binary guards. Used by code_editor.py and covered by tests."""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

LARGE_BYTES = 2 * 1024 * 1024            # above this: read-only "large file" mode (tail view)
TAIL_BYTES = 256 * 1024
IGNORE_DIRS = {"node_modules", ".git", "dist", "__pycache__", ".venv", "venv", ".tandem", "dist-ssr"}

LANGS = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript React", ".ts": "TypeScript",
         ".tsx": "TypeScript React", ".json": "JSON", ".html": "HTML", ".htm": "HTML", ".css": "CSS",
         ".md": "Markdown", ".yml": "YAML", ".yaml": "YAML", ".txt": "Plain Text", ".log": "Log",
         ".sh": "Shell", ".bat": "Batch", ".toml": "TOML", ".xml": "XML", ".svg": "SVG", ".sql": "SQL"}


class FileRefused(Exception):
    """Raised with a user-readable reason when a file must not be opened."""


def language_for(path: str) -> str:
    return LANGS.get(Path(path).suffix.lower(), "Plain Text")


def is_binary(sample: bytes) -> bool:
    if b"\x00" in sample:
        return True
    if not sample:
        return False
    # UTF-8 decodes -> text; otherwise judge by the share of control bytes
    try:
        sample.decode("utf-8")
        return False
    except UnicodeDecodeError:
        pass
    ctrl = sum(1 for b in sample if b < 9 or 13 < b < 32)
    return ctrl / len(sample) > 0.05


def detect_eol(text: str) -> str:
    crlf, lf = text.count("\r\n"), text.count("\n") - text.count("\r\n")
    return "CRLF" if crlf > lf else "LF"


def detect_indent(text: str) -> str:
    tabs = spaces = 0
    widths = {}
    for line in text.splitlines()[:400]:
        if line.startswith("\t"):
            tabs += 1
        elif line.startswith("  "):
            spaces += 1
            n = len(line) - len(line.lstrip(" "))
            widths[n] = widths.get(n, 0) + 1
    if tabs > spaces:
        return "Tabs"
    for w in (2, 4, 8):
        if widths and sum(c for n, c in widths.items() if n % w == 0) >= 0.9 * sum(widths.values()) and w in widths:
            return f"Spaces: {w}"
    return "Spaces: 4"


def file_sig(path: str) -> Tuple[float, int]:
    st = os.stat(path)
    return (st.st_mtime, st.st_size)


@dataclass
class Doc:
    path: str
    text: str = ""
    loaded_text: str = ""
    sig: Tuple[float, int] = (0.0, 0)
    readonly: bool = False
    note: str = ""                     # e.g. "Large file: showing the last 256 KB (read-only)"
    encoding: str = "UTF-8"
    eol: str = "LF"
    indent: str = "Spaces: 4"
    language: str = "Plain Text"
    locked_by: str = ""                # agent id currently writing this file
    owner: str = ""                    # agent that owns the path
    changed_lines: List[int] = field(default_factory=list)

    @property
    def dirty(self) -> bool:
        return not self.readonly and self.text != self.loaded_text

    def edit(self, new_text: str) -> None:
        if self.readonly:
            raise FileRefused("This file is open read-only.")
        self.text = new_text

    def disk_changed(self) -> bool:
        """True when the file on disk differs from what was loaded (an agent or another tool wrote it)."""
        try:
            return file_sig(self.path) != self.sig
        except OSError:
            return True

    def disk_deleted(self) -> bool:
        return not os.path.exists(self.path)


def load(path: str) -> Doc:
    """Read a file for the editor. Raises FileRefused for binary files / directories / missing."""
    p = Path(path)
    if not p.exists():
        raise FileRefused(f"{p.name} no longer exists.")
    if p.is_dir():
        raise FileRefused(f"{p.name} is a folder.")
    size = p.stat().st_size
    with open(p, "rb") as f:
        head = f.read(8192)
    if is_binary(head):
        raise FileRefused(f"{p.name} looks like a binary file ({size:,} bytes). "
                          "It can't be shown in the text editor.")
    doc = Doc(path=str(p), sig=file_sig(str(p)), language=language_for(str(p)))
    if size > LARGE_BYTES:
        with open(p, "rb") as f:
            f.seek(max(0, size - TAIL_BYTES))
            raw = f.read()
        text = raw.decode("utf-8", errors="replace")
        text = text[text.find("\n") + 1:] if "\n" in text else text      # drop a partial first line
        doc.readonly = True
        doc.note = (f"Large file ({size / 1048576:.1f} MB): showing the last {TAIL_BYTES // 1024} KB, read-only.")
    else:
        raw = p.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text, doc.encoding = raw.decode("latin-1"), "Latin-1"
        if raw.startswith(b"\xef\xbb\xbf"):
            doc.encoding = "UTF-8 with BOM"
            text = text.lstrip("﻿")
    doc.eol = detect_eol(text)
    doc.indent = detect_indent(text)
    text = text.replace("\r\n", "\n")
    doc.text = doc.loaded_text = text
    return doc


def save(doc: Doc, text: Optional[str] = None) -> None:
    if doc.readonly:
        raise FileRefused("Read-only: " + (doc.note or "this file can't be saved from the editor."))
    if text is not None:
        doc.text = text
    data = doc.text.replace("\n", "\r\n") if doc.eol == "CRLF" else doc.text
    enc = "utf-8-sig" if doc.encoding == "UTF-8 with BOM" else ("latin-1" if doc.encoding == "Latin-1" else "utf-8")
    tmp = doc.path + ".tandem-tmp"
    with open(tmp, "wb") as f:
        f.write(data.encode(enc, errors="replace"))
    os.replace(tmp, doc.path)
    doc.loaded_text = doc.text
    doc.sig = file_sig(doc.path)


def reload(doc: Doc) -> Doc:
    fresh = load(doc.path)
    fresh.locked_by, fresh.owner, fresh.changed_lines = doc.locked_by, doc.owner, doc.changed_lines
    return fresh


def changed_line_numbers(old: str, new: str) -> List[int]:
    """1-based line numbers in `new` that differ from `old` (for the gutter markers)."""
    import difflib
    a, b = old.splitlines(), new.splitlines()
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            out += list(range(j1 + 1, j2 + 1))
    return out


def within(path: str, root: str) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def list_files(root: str, limit: int = 400) -> List[str]:
    """Workspace files for 'Go to File', honouring the ignore list."""
    out = []
    for r, dirs, files in os.walk(root):
        dirs[:] = [d for d in sorted(dirs) if d not in IGNORE_DIRS and not d.startswith(".")]
        for f in sorted(files):
            out.append(os.path.relpath(os.path.join(r, f), root).replace("\\", "/"))
            if len(out) >= limit:
                return out
    return out


def owner_of(path_rel: str, owned: dict) -> str:
    """owned: {agent_id: [owned path prefixes]} -> the agent that owns this path ('' if none)."""
    p = path_rel.replace("\\", "/")
    for agent, paths in owned.items():
        for o in paths:
            o = o.replace("\\", "/")
            if p == o or (o.endswith("/") and p.startswith(o)) or p.startswith(o.rstrip("/") + "/"):
                return agent
    return ""
