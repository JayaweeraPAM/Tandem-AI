"""Unified-diff rows for the Diff tab (pure logic; the web UI renders them)."""
import difflib
import re


def build_diff(before, after):
    """-> (rows, added, removed). rows = [(kind, old_no, new_no, text)] with kind in
    add | del | hunk | ctx. `before=None` means a brand-new file."""
    a = [] if before is None else before.replace("\r\n", "\n").split("\n")
    b = after.replace("\r\n", "\n").split("\n")
    if a and a[-1] == "":
        a.pop()
    if b and b[-1] == "":
        b.pop()
    rows, added, removed = [], 0, 0
    old_no = new_no = 0
    for line in difflib.unified_diff(a, b, lineterm="", n=3):
        if line.startswith(("---", "+++")):
            continue
        if line.startswith("@@"):
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", line)
            old_no, new_no = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
            rows.append(("hunk", None, None, line))
        elif line.startswith("+"):
            rows.append(("add", None, new_no, line[1:]))
            new_no += 1
            added += 1
        elif line.startswith("-"):
            rows.append(("del", old_no, None, line[1:]))
            old_no += 1
            removed += 1
        else:
            rows.append(("ctx", old_no, new_no, line[1:]))
            old_no += 1
            new_no += 1
    return rows, added, removed
