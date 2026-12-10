"""Best-effort repair of the usual model JSON mistakes. It only fixes SYNTAX; it never invents content.

Handled: raw newlines/tabs inside strings, invalid backslash escapes (a regex like \\s+ or \\d written into a
string), trailing commas, unescaped inner double quotes, a reply that was cut off
(open string, dangling key, unclosed brackets)."""
from __future__ import annotations

import json
import re


_VALID_ESC = set('"\\/bfnrtu')


def _escape_control(src: str) -> str:
    out, in_str, esc = [], False, False
    for i, ch in enumerate(src):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                nxt = src[i + 1:i + 2]
                if nxt and nxt not in _VALID_ESC:          # \s, \d, \. from code: keep the backslash literally
                    ch = "\\\\"
                else:
                    esc = True
            elif ch == '"':
                in_str = False
            elif ch == "\n":
                ch = "\\n"
            elif ch == "\t":
                ch = "\\t"
            elif ch == "\r":
                ch = ""
        elif ch == '"':
            in_str = True
        out.append(ch)
    return "".join(out)


def _escape_inner_quotes(src: str) -> str:
    """A double quote inside a string that is not followed by , : } ] or the end of a line ends nothing real."""
    out, in_str, esc = [], False, False
    n = len(src)
    for i, ch in enumerate(src):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                rest = src[i + 1:i + 40].lstrip()
                if rest[:1] in (",", ":", "}", "]", ""):
                    in_str = False
                else:
                    ch = '\\"'
        elif ch == '"':
            in_str = True
        out.append(ch)
    return "".join(out)


def close_open(text: str) -> str:
    """Close a JSON text that was cut off: finish the string, drop a dangling key/comma, balance brackets."""
    stack, in_str, esc = [], False, False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    out = text + ('"' if in_str else "")
    out = re.sub(r",\s*$", "", out)
    out = re.sub(r',?\s*"[^"]*"\s*:\s*$', "", out)          # a key with no value
    out = re.sub(r",\s*$", "", out)
    return out + "".join(reversed(stack))


def repair(text: str):
    """Returns a dict, or None when the text cannot be repaired."""
    base = re.sub(r",\s*([}\]])", r"\1", _escape_control(text))
    # a missing comma between two items on separate lines (newlines inside strings are already escaped, so a real
    # newline here is structure): value-end, newline, next key/value start
    nocomma = re.sub(r'("|\d|\btrue|\bfalse|\bnull|\]|\})([ \t]*\n\s*)(?=["{\[])', r"\1,\2", base)
    nocomma = re.sub(r'(\}|\])(\s*)(?=[{\[])', r"\1,\2", nocomma)
    tries = [base, nocomma, _escape_inner_quotes(base), _escape_inner_quotes(nocomma)]
    tries += [close_open(t) for t in tries]
    tries += [re.sub(r",\s*([}\]])", r"\1", t) for t in tries]
    for t in tries:
        try:
            d = json.loads(t)
        except ValueError:
            continue
        if isinstance(d, dict):
            return d
    return None
