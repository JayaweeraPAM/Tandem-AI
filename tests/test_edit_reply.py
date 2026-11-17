"""Replay of the gpt-oss:20b style.css fix replies that were 'Blocked (rejected): edit markers'.
Edit-block replies are applied to the file (closing >>> optional, fences, <<<END>>>), and are never written as the
file's content. Run: python tests/test_edit_reply.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import file_mode  # noqa: E402
import fixer  # noqa: E402
import write_guard  # noqa: E402

CSS = """:root { --accent: #c96; }
.sm\\:grid-cols-2 { @media (min-width:640px) { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.lg\\:grid-cols-4 { @media (min-width:1024px) { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
.card { padding: 1rem; }
"""
SEARCH = """.sm\\:grid-cols-2 { @media (min-width:640px) { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.lg\\:grid-cols-4 { @media (min-width:1024px) { grid-template-columns: repeat(4, minmax(0, 1fr)); } }"""
REPL = """@media (min-width:640px){
  .sm\\:grid-cols-2{ grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (min-width:1024px){
  .lg\\:grid-cols-4{ grid-template-columns: repeat(4, minmax(0, 1fr)); }
}"""

variants = {
    "closed": f"<<<EDIT style.css>>>\n<<<SEARCH\n{SEARCH}\n===\n{REPL}\n>>>",
    "no closing >>>": f"<<<EDIT style.css>>>\n<<<SEARCH\n{SEARCH}\n===\n{REPL}\n",
    "<<<END>>>": f"<<<EDIT style.css>>>\n<<<SEARCH\n{SEARCH}\n===\n{REPL}\n<<<END>>>",
    "fenced": f"```css\n<<<EDIT style.css>>>\n<<<SEARCH\n{SEARCH}\n===\n{REPL}\n>>>\n```",
    "path name": f"<<<EDIT css/style.css>>>\n<<<SEARCH\n{SEARCH}\n===\n{REPL}\n>>>",
    "thinking first": f"Let me fix the media queries. <<<SEARCH maybe</think>\n<<<EDIT style.css>>>\n<<<SEARCH\n{SEARCH}\n===\n{REPL}\n>>>",
    "git style": f"<<<<<<< SEARCH\n{SEARCH}\n=======\n{REPL}\n>>>>>>> REPLACE",
}
for name, reply in variants.items():
    rel = "css/style.css" if name == "path name" else "style.css"
    new, n, total = fixer.apply_edit_reply(CSS, reply, rel)
    assert (n, total) == (1, 1), (name, n, total)
    assert "@media (min-width:640px){\n  .sm\\:grid-cols-2" in new and ".card { padding: 1rem; }" in new, name
    assert not write_guard.EDIT_MARKER_RX.search(new) and ">>>" not in new and "```" not in new, name
    assert file_mode.salvage(reply, rel) == ("", "edit"), name          # never a file body

# two blocks, the last without its closing marker
two = (f"<<<EDIT style.css>>>\n<<<SEARCH\n.card {{ padding: 1rem; }}\n===\n.card {{ padding: 1.5rem; }}\n>>>\n"
       f"<<<SEARCH\n:root {{ --accent: #c96; }}\n===\n:root {{ --accent: #d97; }}\n")
new, n, total = fixer.apply_edit_reply(CSS, two, "style.css")
assert (n, total) == (2, 2) and "1.5rem" in new and "#d97" in new

# a SEARCH that is not in the file applies nothing (the caller then does not save)
miss = "<<<EDIT style.css>>>\n<<<SEARCH\n.nope { color: red; }\n===\n.nope { color: blue; }\n>>>"
assert fixer.apply_edit_reply(CSS, miss, "style.css")[1:] == (0, 1)

# a normal full-file reply is still salvaged as a file
body, how = file_mode.salvage("```css\n" + CSS + "```", "style.css")
assert how == "fence" and ".card" in body

# second real run (gpt-oss:20b): "append" written as <<<EMPTY, or as a SEARCH of "(empty)" with no closing >>>
r1 = "<<<EDIT style.css>>>\n<<<EMPTY\n/* Additional utility classes */\n.bg-black\\/40 { background-color: rgba(0, 0, 0, .4); }\n" \
     "@media (min-width: 768px) {\n  .md\\\\:grid-cols-2 { grid-template-columns: repeat(2, 1fr); }\n}\n\n.w-full { width: 100%; }\n>>>\n"
r2 = "<<<EDIT style.css>>>\n<<<SEARCH\n(empty)\n===\n.focus\\:outline-none:focus { outline: none; }\n.w-full { width: 100%; }"
for r in (r1, r2):
    assert file_mode.salvage(r, "style.css")[1] == "edit"
    new, n, total = fixer.apply_edit_reply(CSS, r, "style.css")
    assert (n, total) == (1, 1) and new.startswith(CSS.rstrip("\n")) and new.rstrip().endswith(".w-full { width: 100%; }")
    assert not write_guard.EDIT_MARKER_RX.search(new) and not write_guard.truncation_problem("style.css", new)
new = fixer.apply_edit_reply(CSS, r1, "style.css")[0]
assert ".md\\:grid-cols-2" in new and ".md\\\\:" not in new                    # double escape normalised

# the Reviewer's JSON patch wrote ".bg-black/40" for the file's ".bg-black\/40"
css2 = ".bg-black\\/40 { color: red; }\n.x { a: b; }\n"
assert fixer.apply_edits(css2, [(".bg-black/40 {color: red;}", ".bg-black\\/40 { color: blue; }")])[1] == 1
print("edit reply tests passed")
