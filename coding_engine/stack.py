"""The technology the user named (Next.js, Nuxt, SvelteKit, Vue, Svelte, Angular, Astro) is part of the request.

A CineVault build asked for Next.js with MongoDB and ended as a browser-only Vite site: Tandem's own rules spoke only
of src/main.jsx, the coder saw no Next.js in the empty folder and picked Vite, and the checklist then asked for the
missing Next.js files, which nothing ever ran. So:

  wanted(goal, hints, goal_type)     {'id', 'name', 'mongo'} or None
  planner_rules / coder_rules        the layout of that technology, instead of the Vite one
  tidy_plan(st, plan, file_map)      the Planner's file names as the technology really reads them
  gate(st, state, tool, tin)         refuses the first file or install of another technology, while it is cheap
  findings(ws, st)                   what the finished project is built with, when it is not what was asked for
  fix_prompt(st, found)              the message that sends the coder back

React needs nothing here: Tandem's general rules are written for it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

from .completeness import CODE_EXT, _read, _source_files, next_pages, project_root

# id: (name, how people write it, the package that proves it, the other build tools it may bring along)
STACKS = {
    "next": ("Next.js", r"next\.?js", "next", ()),
    "nuxt": ("Nuxt", r"nuxt(?:\.?js)?", "nuxt", ("vite",)),
    "sveltekit": ("SvelteKit", r"svelte ?kit", "@sveltejs/kit", ("svelte", "vite")),
    "astro": ("Astro", r"astro(?:\.?js)?", "astro", ("svelte", "vite")),
    "angular": ("Angular", r"angular(?:\.?js)?", "@angular/core", ("vite",)),
    "vue": ("Vue", r"vue(?:\.?js)?", "vue", ("vite", "nuxt")),
    "svelte": ("Svelte", r"svelte(?:\.?js)?", "svelte", ("vite", "sveltekit")),
}
WITH_SERVER = ("next", "nuxt", "sveltekit")          # these can talk to a database themselves
#: packages and config files that say "this project is built with ..."
_PACKAGE = {"vite": ("vite", "@vitejs/plugin-react", "@vitejs/plugin-vue"), "cra": ("react-scripts",), "next": ("next",),
            "nuxt": ("nuxt",), "sveltekit": ("@sveltejs/kit",), "svelte": ("svelte",), "astro": ("astro",),
            "angular": ("@angular/core",)}
_CONFIG = {"vite": r"vite\.config\.\w+$", "next": r"next\.config\.\w+$", "nuxt": r"nuxt\.config\.\w+$",
           "svelte": r"svelte\.config\.\w+$", "astro": r"astro\.config\.\w+$", "angular": r"angular\.json$"}
_LABEL = {"vite": "Vite", "cra": "Create React App", **{k: v[0] for k, v in STACKS.items()}}
MAX_DENIALS = 4                                      # a coder that insists is not blocked for ever; findings() follows
MAX_ROUNDS = 2

_ALL = "|".join(v[1] for v in STACKS.values()) + r"|react(?:\.?js)?|vite|typescript|tailwind(?: ?css)?|node(?:\.?js)?|mongo(?:db)?"
_NOT_BEFORE = re.compile(r"(?:\b(?:no|not|without|avoid|never|don'?t|do not|instead of|rather than|unlike|like|than|vs\.?|versus|"
                         r"from|about|learn(?:ing)?|teach(?:es|ing)?)\b(?:\s+(?:use|using|want|need|a|an|any|the))*)\s*$", re.I)
_NOT_AFTER = re.compile(r"^\W{0,3}(?:\s*(?:and|or|,)\s*[\w.]+)?\s*(?:courses?|tutorials?|developers?|devs?\b|engineers?|training|"
                        r"conference|meetup|agency|jobs?|experts?|consult\w*|books?|lessons?|bootcamp|community|news|docs|templates?\b)", re.I)
_USE_BEFORE = re.compile(r"(?:\b(?:using|uses?|with|in|on|via|to|by|framework|stack|front[- ]?end|technolog(?:y|ies)|tech)\b\s*(?:is|:|-)?\s*"
                         r"(?:the |a |an |latest |modern )*|\b(?:build|create|make|develop|write|generate|scaffold|design)\s+(?:me\s+)?(?:a|an|the|this|my)?\s*"
                         r"(?:[\w-]+\s+){0,4})$", re.I)
_USE_AFTER = re.compile(r"^(?:-based\b|-powered\b)|^\s*(?:v?\d[\d.]*\s*)?(?:apps?\b|applications?\b|projects?\b|web ?sites?\b|web ?apps?\b|sites?\b|front[- ]?end|dashboard|"
                        r"\(|app router|route handlers?|server (?:actions?|components?)|pages router)", re.I)


def _named(text: str, rx: str) -> bool:
    """The technology is what to build with, not a topic ("a course about Vue") or a refusal ("no Next.js")."""
    word = re.search(r"angular|astro|svelte\(", rx)          # also ordinary words: "angular shapes", "a svelte look"
    for m in re.finditer(r"(?<![\w.@-])(?:" + rx + r")(?![\w]|-(?!based|powered))", text, re.I):
        before, after = text[max(0, m.start() - 70):m.start()], text[m.end():m.end() + 50]
        line = before.rsplit("\n", 1)[-1]
        if _NOT_BEFORE.search(line) or _NOT_AFTER.search(after):
            continue
        item = re.fullmatch(r"\s*(?:[-*\u2022]|\d+[.)])\s*(?:\**[\w /-]{2,20}:\**\s*)?\**\s*", line)      # "- Next.js", "- Frontend: Next.js"
        listed = re.search(r"\b(?:" + _ALL + r")\s*(?:,|\+|&|/|and|with)\s*$", line, re.I) or \
            re.match(r"\s*(?:,|\+|&|/|and|with)\s*(?:and\s+)?(?:" + _ALL + r")\b", after, re.I)
        if item or listed:
            return True
        if line.endswith("/") or after.startswith("/"):       # a path or an address, not a choice
            continue
        if _USE_AFTER.search(after) or (_USE_BEFORE.search(line) and
                                        not (word and not re.match(r"\s*(?:$|[.,;:)!\n]|and\b|v?\d)", after))):
            return True
    return False


def wanted(goal: str, hints: str = "", goal_type: str = "") -> Optional[dict]:
    """The one technology the request names, else None (nothing named, or two that exclude each other)."""
    from . import fullstack
    if goal_type and goal_type not in fullstack.BUILD_TYPES:
        return None
    text = f"{goal or ''}\n{hints or ''}"
    full = bool(fullstack.detect(goal, hints, goal_type))      # Express does the server; the front end can still be Vue
    ids = [k for k, v in STACKS.items() if _named(text, v[1])]
    for whole, part in (("nuxt", "vue"), ("sveltekit", "svelte")):
        if whole in ids and part in ids:
            ids.remove(part)
    if "astro" in ids:                               # Astro pages may hold Vue or Svelte components
        ids = ["astro"] + [i for i in ids if i in ("next", "nuxt", "sveltekit", "angular")]
    if len(ids) != 1:
        return None
    sid = ids[0]
    mongo = sid in WITH_SERVER and not full and bool(fullstack._MONGO.search(text)) and not fullstack._NO_DB.search(text)
    return {"id": sid, "name": STACKS[sid][0], "mongo": mongo, "express": full}


_CONVERT = re.compile(r"\b(?:convert|migrate|move|port|rebuild|rewrite|redo|switch|change|turn)\b", re.I)


def wanted_in_followup(message: str) -> Optional[dict]:
    """A message to a finished build names the technology only when it asks for the change ("convert it to Next.js"),
    not in a question ("why didn't you use Next.js?")."""
    return wanted(message) if _CONVERT.search(message or "") and not (message or "").strip().endswith("?") else None


# ── before the build ────────────────────────────────────────────────────────────────────────────────────
_VITE_LINES = ("""Write package.json, vite.config.js,
  index.html and src/main.jsx yourself (a few short files), then install.""",
               "package.json, index.html, vite.config.* and src/ go directly in it", "(import it first in src/main.jsx; never edit it)")


def adapt_rules(rules: str, st: Optional[dict]) -> str:
    """Tandem's general rules without the lines that only fit a React project on Vite."""
    if not st:
        return rules
    # the web build rules are for a page without packages; a framework has to be installed and built
    rules = re.sub(r"do not run servers, tests, linters or python checks for a static site, and do\s+not install anything\.",
                   "do not run linters.", rules)
    if st["id"] in ("vue", "svelte"):
        return rules.replace("src/main.jsx", "src/main.js")
    for old, new in zip(_VITE_LINES, (f"Write package.json and the {st['name']} files yourself, then install.",
                                      "package.json and src/ go directly in it",
                                      "(import it first in src/app/layout.tsx; never edit it)" if st["id"] == "next" else
                                      "(import it first in the app's entry or root layout; never edit it)")):
        rules = rules.replace(old, new)
    return rules


_NEXT_LAYOUT = """  package.json                      next, react, react-dom; scripts: dev `next dev`, build `next build`, start `next start`
  next.config.ts, tsconfig.json     (these exact names: Next.js reads no others)
  src/app/layout.tsx, page.tsx      the root layout and the home page
  src/app/<route>/page.tsx          one folder per page; src/app/<route>/[id]/page.tsx for one record
  src/app/api/<name>/route.ts       the API: route handlers (export async function GET / POST ...)
  src/components/, src/lib/, src/models/
"""


def planner_rules(st: Optional[dict]) -> str:
    if not st:
        return ""
    if st["express"]:
        return f"TECHNOLOGY: the user asked for {st['name']} for the front end (client/). Plan no other front-end framework.\n\n"
    s = (f"TECHNOLOGY: the user asked for {st['name']}. Plan a {st['name']} project and nothing else; every path in files and "
         "file_map is a real path of such a project.\n")
    if st["id"] == "next":
        s += _NEXT_LAYOUT + ("There is no index.html, no src/main.jsx, no router file and no src/pages/. The Auth.js handler is "
                             "src/app/api/auth/[...nextauth]/route.ts.\n")
    return s + "\n"


def coder_rules(st: Optional[dict]) -> str:
    if not st:
        return ""
    n = st["name"]
    r = [f"\n- TECHNOLOGY (decided by the user; overrides the general rules above): build this with {n}.",
         f"  - Never swap it for another framework or build tool, also not \"for now\" or as a simpler version. An empty folder "
         f"or packages that are not installed yet are no reason: write package.json with `{STACKS[st['id']][2]}` and install it.",
         f"  - Tandem refuses files and installs of another framework and checks the finished project: a project that is not "
         f"{n} counts as not delivered, however good it looks."]
    if st["express"]:
        r += [f"  - {n} is the front end, in client/; the Express API stays in server/."]
    elif st["id"] == "next":
        r += ["  - Layout:", "```", _NEXT_LAYOUT.rstrip(), "```",
              "  - No index.html, no src/main.jsx, no Vite, no react-router: a page is a folder with page.tsx, links are "
              "<Link> from next/link. Components with hooks or click handlers start with 'use client'.",
              "  - Data a page shows comes from server components or from the route handlers. Secrets are read on the server "
              "only (never NEXT_PUBLIC_).",
              "  - Before you finish run `npm run build` and fix what it reports."]
    if st["mongo"]:
        r += ["  - DATABASE: the user asked for MongoDB. Accounts and everything users create are stored there through the "
              "server, never in localStorage. Use mongoose with one connectDb() that caches its connection; EVERY route "
              "handler, server component and auth callback awaits it before its first query.",
              "  - Without MONGODB_URI the site still opens: what needs the database says so (503 with a clear message). "
              "Do not imitate the database in the browser.",
              "  - Passwords are hashed on the server with bcryptjs."]
    return "\n".join(r)


_IN_SRC = {"app", "pages", "components", "lib", "libs", "models", "utils", "hooks", "types", "services", "context", "contexts",
           "styles", "data", "store", "stores", "actions", "features"}
_SRC_ROOT = {"middleware", "proxy", "instrumentation"}


def next_path(p: str, root_app: bool = False) -> str:
    """A planned path as Next.js reads it: 'nextjs-config.ts' -> 'next.config.ts', 'app/x/page.tsx' -> 'src/app/x/page.tsx'
    (one root: with both app/ and src/app/ Next.js ignores the second). '' = a file a Next.js project does not have."""
    p = p.replace("\\", "/")
    p = p[2:] if p.startswith("./") else p.lstrip("/")
    name = p.rsplit("/", 1)[-1]
    m = re.fullmatch(r"(next|nextjs|next\.js|tailwind|postcss)[-_.]config\.(\w+)", name, re.I)
    if m:
        kind = "next" if m.group(1).lower().startswith("next") else m.group(1).lower()
        return f"{kind}.config.{m.group(2)}"
    if re.fullmatch(r"index\.html|vite\.config\.\w+|src/(?:main|App|index)\.[jt]sx?", p):
        return ""
    p = p.replace("[...]", "[...nextauth]" if "auth" in p.lower() else "[...slug]")
    if root_app or p.startswith("src/"):
        return p
    first = p.split("/", 1)[0]
    if "/" in p:
        return "src/" + p if first in _IN_SRC else p
    stem, _, ext = name.partition(".")
    if "." + ext in CODE_EXT:                        # a loose module at the root: tmdb-service.ts, middleware.ts
        return f"src/{p}" if stem in _SRC_ROOT else f"src/lib/{p}"
    return p


def tidy_plan(st: Optional[dict], goal: str, plan, file_map: Optional[List[dict]]) -> Dict[str, str]:
    """Rewrites the plan's paths in place (Next.js only). Returns {old: new}; new is '' for a file that was dropped."""
    if not st or st["id"] != "next" or st["express"]:
        return {}
    root_app = bool(re.search(r"(?<![\w/.-])app/(?:page|layout|globals|api/|\(|\[|\w+/page)", goal or "")) and "src/app" not in goal
    notes: Dict[str, str] = {}

    def fix(p):
        new = next_path(str(p), root_app)
        if new != p:
            notes[str(p)] = new
        return new

    for s in getattr(plan, "steps", None) or []:
        if getattr(s, "files", None):
            s.files = list(dict.fromkeys(x for x in map(fix, s.files) if x))
    rows, seen = [], set()
    for r in file_map or []:
        r["path"] = fix(r.get("path") or "")
        r["links_to"] = [x if str(x).startswith(("http:", "https:", "//")) else y
                         for x in r.get("links_to") or [] for y in [next_path(str(x), root_app)] if y]
        if r["path"] and r["path"] not in seen:
            seen.add(r["path"])
            rows.append(r)
    if file_map is not None:
        file_map[:] = rows
    return notes


def rename_in(text: str, renamed: Dict[str, str]) -> str:
    """The spec's prose with the corrected paths."""
    for old, new in sorted(renamed.items(), key=lambda kv: -len(kv[0])):
        if new:
            text = re.sub(r"(?<![\w/.\-])" + re.escape(old) + r"(?![\w/\-])", lambda m: new, text)
    return text


# ── while the coder works ───────────────────────────────────────────────────────────────────────────────
def _json(text: str) -> dict:
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def _deps(pkg: dict) -> set:
    return {k for sec in ("dependencies", "devDependencies") if isinstance(pkg.get(sec), dict) for k in pkg[sec]}


def _foreign(st: dict, packages) -> List[str]:
    """Ids of other build tools among these package names."""
    own = {st["id"], *STACKS[st["id"]][3]}
    # vitest needs vite, also in a Next.js project
    return [k for k, names in _PACKAGE.items() if k not in own and set(names) & set(packages)
            and not (k == "vite" and "vitest" in packages)]


_INSTALL = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:install|i|add)\b([^|;&\n]*)", re.I)
_SCAFFOLD = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:create|init)\s+(vite|react-app|astro|svelte|vue|nuxt)\b|\bnpx\s+(?:-y\s+|--yes\s+)?"
                       r"create-(vite|react-app|astro|svelte|vue|nuxt)\b", re.I)


def gate(st: Optional[dict], state: Optional[dict], tool: str, tin: dict) -> Optional[str]:
    """A deny reason when this tool call starts a project of another technology, else None. state: {'denials': n}."""
    if not st or state is None or state.get("denials", 0) >= MAX_DENIALS:
        return None
    tin = tin or {}
    need, what = STACKS[st["id"]][2], ""
    if tool == "Bash":
        cmd = str(tin.get("command") or "")
        names = [re.sub(r"(?<=.)@[^/]*$", "", t.strip("\"'")) for m in _INSTALL.finditer(cmd) for t in m.group(1).split()
                 if not t.startswith("-")]
        other = [] if need in names else _foreign(st, names)
        m = _SCAFFOLD.search(cmd)
        if m and not other:
            tool_id = {"react-app": "cra"}.get((m.group(1) or m.group(2)).lower(), (m.group(1) or m.group(2)).lower())
            other = [tool_id] if tool_id not in (st["id"], *STACKS[st["id"]][3]) else []
        if other:
            what = f"this command sets up {_LABEL[other[0]]}"
    elif tool == "Write":
        path = str(tin.get("file_path") or tin.get("path") or "").replace("\\", "/")
        text = str(tin.get("content") or "")
        name = path.rsplit("/", 1)[-1]
        own = {st["id"], *STACKS[st["id"]][3]}
        if name == "package.json" and "/node_modules/" not in path:
            deps = _deps(_json(text))
            other = [] if need in deps else _foreign(st, deps)
            if other:
                what = f"this package.json is a {_LABEL[other[0]]} project without `{need}`"
        else:
            other = [k for k, rx in _CONFIG.items() if k not in own and re.search(r"(?:^|/)" + rx, path)]
            if other and not (other[0] == "vite" and re.search(r"\btest\s*:|vitest", text)):
                what = f"{name} belongs to {_LABEL[other[0]]}"
            elif st["id"] == "next" and re.search(r"(?:^|/)src/main\.[jt]sx?$", path):
                what = f"src/{name} is the entry of a Vite project"
    if not what:
        return None
    state["denials"] = state.get("denials", 0) + 1
    hint = ("package.json with next, react and react-dom, next.config.ts, src/app/layout.tsx and src/app/page.tsx"
            if st["id"] == "next" else f"package.json with `{need}` and the {st['name']} files")
    return (f"Tandem: {what}, but the user asked for {st['name']}. Do not switch the technology. Write {hint}, then install. "
            f"{st['name']} not being installed yet is no reason to use something else.")


# ── after the coder ─────────────────────────────────────────────────────────────────────────────────────
def findings(ws, st: Optional[dict]) -> List[str]:
    """['wrong technology: ...'] when the project is not built with what the user asked for. Empty for an empty
    workspace: nothing written is another check's business."""
    if not st:
        return []
    ws = Path(ws)
    root = project_root(ws)
    pkgs = [d / "package.json" for d in dict.fromkeys([root, ws, *(
        sorted(d for d in ws.iterdir() if d.is_dir() and d.name != "node_modules" and not d.name.startswith(".")) if ws.is_dir() else [])])
        if (d / "package.json").is_file()]
    deps = {p.parent: _deps(_json(_read(p))) for p in pkgs}
    need, name = STACKS[st["id"]][2], st["name"]
    code = [f for f in _source_files(ws) if f.suffix in CODE_EXT + (".html", ".astro") and "images" not in f.relative_to(ws).parts]
    home = next((d for d, names in deps.items() if need in names), None)
    if home is None:
        if not code:
            return []
        other = [_LABEL[k] for names in deps.values() for k in _foreign(st, names)]
        if st["id"] == "next" and not other and next_pages(root):
            is_now = "Next.js pages without the package"
        else:
            is_now = f"a {other[0]} project" if other else "another kind of project" if deps else "plain files without a package.json"
        out = [f"wrong technology: the request asks for {name}, but the project is {is_now} (`{need}` is in no package.json)"]
    else:
        out = []
        if st["id"] == "next":
            if not next_pages(home):
                out.append("wrong technology: `next` is installed, but there is no Next.js page (src/app/page.tsx)")
            entry = next((f for e in ("jsx", "tsx", "js", "ts") for f in [home / "src" / f"main.{e}"] if f.is_file()), None)
            if entry and (home / "index.html").is_file():
                out.append(f"wrong technology: a second, Vite-style app is still in the project (index.html and src/{entry.name}); "
                           "move what is good into the Next.js pages and delete it")
            scripts = _json(_read(home / "package.json")).get("scripts") or {}
            bad = [k for k in ("dev", "build", "start") if re.match(r"\s*vite\b", str(scripts.get(k) or ""))]
            if bad:
                out.append(f"wrong technology: the script(s) {', '.join(bad)} in package.json start Vite, not Next.js")
    if st["mongo"]:
        uses = re.compile(r"""(?:from|require\(|import\()\s*['"](?:mongoose|mongodb)['"]""")
        if not any({"mongoose", "mongodb"} & names for names in deps.values()):
            local = any("localStorage.setItem" in _read(f) for f in code)
            out.append("wrong technology: the request asks for MongoDB, but no package.json has mongoose or mongodb"
                       + ("; user data is kept in the browser's localStorage instead" if local else ""))
        elif not any(uses.search(_read(f)) for f in code):
            out.append("wrong technology: the request asks for MongoDB; the package is installed, but no code uses it")
    return out


def fix_prompt(st: dict, found: List[str]) -> str:
    need = STACKS[st["id"]][2]
    lines = [f"Tandem checked what the project is built with. The user asked for {st['name']}"
             + (" with MongoDB" if st["mongo"] else "") + ", and that is not what is there:", ""]
    lines += [f"- {f}" for f in found]
    lines += ["", f"Turn it into a real {st['name']} project now. Nobody can answer questions, and no other technology will be "
              "accepted.",
              f"1. package.json: add `{need}` with what it needs, use its scripts, remove the other framework's packages; "
              "then install (as in the first message).",
              "2. Keep the design: move the finished components, styles, texts and images over. Do not start the look again."]
    if st["id"] == "next":
        lines += ["3. Every page becomes src/app/<route>/page.tsx; the shared header and footer go into src/app/layout.tsx, which "
                  "also imports the stylesheets. Replace react-router's Link, NavLink and useNavigate with next/link and "
                  "next/navigation, and import.meta.env with process.env on the server. Interactive components start with "
                  "'use client'.",
                  "4. The API is src/app/api/<name>/route.ts. Use one root only: with both app/ and src/app/ Next.js ignores "
                  "src/app/, so merge them.",
                  "5. Delete index.html, vite.config.*, src/main.* and the old router and pages once their content has moved."]
    else:
        lines += [f"3. Move the pages into {st['name']}'s own structure and delete the old entry files and config."]
    if st["mongo"]:
        lines += ["- Data: accounts and everything users create go through the server into MongoDB (mongoose, one cached "
                  "connectDb() awaited before every query). Remove the localStorage stand-in for them, and hash passwords on the "
                  "server with bcryptjs."]
    lines += ["", "Finish with the project's build (`npm run build`) and fix every error it reports."]
    return "\n".join(lines)
