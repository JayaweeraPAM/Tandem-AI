"""A Google Fonts @import has ';' inside its URL (wght@400;600;700). Moving it to the top (design tokens, autofix)
must keep it whole; it used to be cut at the first ';' and the complete file was rejected as 'cut off'.
Run: python tests/test_css_imports.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autofix  # noqa: E402
import design_brief  # noqa: E402
import write_guard  # noqa: E402

IMPORT = "@import url('https://fonts.googleapis.com/css2?family=Work+Sans:wght@400;600;700&display=swap');"
CSS = f"""/* Import Google Font */
{IMPORT}

*, *::before, *::after {{ box-sizing: border-box; }}
html {{ font-size: var(--fs-16); }}
.logo {{ font-family: var(--font-display); font-size: clamp(var(--fs-39), 6vw, var(--fs-61)); }}
@media (prefers-reduced-motion: reduce) {{ * {{ animation-duration: 0ms !important; }} }}
"""
brief, _, _ = design_brief.validate({}, [])
for variant in (CSS,
                CSS.replace(IMPORT, IMPORT.replace("'", '"')),
                CSS.replace(IMPORT, '@import "https://fonts.googleapis.com/css2?family=A:wght@4;7&display=swap";'),
                CSS.replace(IMPORT, "@import url(https://fonts.googleapis.com/css2?family=A:wght@4;7&display=swap);"),
                '@charset "utf-8";\n' + CSS):
    out = design_brief.apply_tokens(variant, brief)
    assert not write_guard.truncation_problem("style.css", out), out[:300]
    assert ":root {" in out and "display=swap" in out.split("/* design tokens")[0], out[:300]
    assert out.count("@import") == 1 and "600;700&display" not in out.split(":root")[1]
    if variant.startswith("@charset"):
        assert out.startswith('@charset "utf-8";')

# autofix moves a misplaced @import to the top without cutting it
late = ".a { color: red; }\n" + IMPORT + "\n.b { color: blue; }\n"
fixed, notes = autofix.fix_css(late)[:2]
assert fixed.lstrip().startswith(IMPORT) and not write_guard.truncation_problem("style.css", fixed), fixed
print("css @import tests passed")
