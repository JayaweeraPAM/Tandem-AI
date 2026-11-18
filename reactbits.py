"""React Bits integration: manifest + on-demand install.

React Bits is MIT + Commons Clause, which forbids redistributing the components in a bundle,
so Tandem AI ships NO component source. assets/reactbits/manifest.json is our own metadata;
the source is downloaded at run time, on the user's machine, from the official registry into
the generated project (see assets/reactbits/NOTICE.md).
"""
from __future__ import annotations

import json
import os
import re
import threading
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

import paths

ASSET_DIR = Path(__file__).resolve().parent / "assets" / "reactbits"
MANIFEST_FILE = ASSET_DIR / "manifest.json"
CACHE_DIR = paths.DATA_DIR / "cache" / "reactbits"
LICENSE_URL = "https://raw.githubusercontent.com/DavidHDev/react-bits/main/LICENSE.md"
USER_AGENT = "TandemAI/1.0"
MAX_SOURCE_BYTES = 600_000
# Packages the registry may ask for. Anything else is refused: the install step runs `npm install`,
# so a changed or tampered registry must not be able to add arbitrary dependencies.
BASE_ALLOWED_DEPS = {"react", "react-dom", "gsap", "@gsap/react", "motion",
                     "@hugeicons/react", "@hugeicons/core-free-icons"}

_lock = threading.Lock()
_manifest: Optional[dict] = None


class ReactBitsError(Exception):
    pass


# ── manifest ──────────────────────────────────────────────────────────────

def load_manifest(force: bool = False) -> dict:
    global _manifest
    with _lock:
        if _manifest is None or force:
            try:
                _manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
            except Exception:
                _manifest = {"components": []}
        return _manifest


def components() -> List[dict]:
    return load_manifest().get("components", [])


def get(cid: str) -> Optional[dict]:
    return next((c for c in components() if c["id"] == cid), None)


def ids() -> List[str]:
    return [c["id"] for c in components()]


def split_dep(dep: str):
    """'@gsap/react@^2.1.2' -> ('@gsap/react', '^2.1.2'); 'gsap' -> ('gsap', '*')."""
    i = dep.rfind("@")
    return (dep[:i], dep[i + 1:]) if i > 0 else (dep, "*")


def is_heavy(cid: str) -> bool:
    c = get(cid)
    return bool(c and c["weight"] == "heavy")


# ── fetching (user's machine, at run time) ──────────────────────────────────

def registry_base() -> str:
    return os.environ.get("TANDEM_REACTBITS_BASE") or load_manifest().get(
        "registry_base", "https://reactbits.dev/r")


def _http_get(url: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ReactBitsError(f"{url} is larger than {MAX_SOURCE_BYTES} bytes; refusing it")
    return data


def fetch_item(cid: str, use_cache: bool = True) -> dict:
    """The registry item for a manifest component (cached per user, never shipped)."""
    c = get(cid)
    if c is None:
        raise ReactBitsError(f"'{cid}' is not in the component manifest")
    cache = CACHE_DIR / f"{c['registry']}.json"
    if use_cache and cache.is_file():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            pass
    try:
        item = json.loads(_http_get(f"{registry_base()}/{c['registry']}.json"))
    except ReactBitsError:
        raise
    except Exception as e:
        raise ReactBitsError(f"could not download {cid} from the React Bits registry "
                             f"({type(e).__name__}: {e})")
    _validate_item(cid, item)
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(item), encoding="utf-8")
    except OSError:
        pass
    return item


def _validate_item(cid: str, item: dict) -> None:
    files = item.get("files") if isinstance(item, dict) else None
    if not files or not isinstance(files[0].get("content"), str) or not files[0]["content"].strip():
        raise ReactBitsError(f"registry item for {cid} has no source file")
    if len(files) != 1:
        raise ReactBitsError(f"registry item for {cid} has {len(files)} files; only single-file "
                             "components are supported (refresh the manifest)")
    c = get(cid)
    known = {split_dep(d)[0] for d in c["deps"]} | BASE_ALLOWED_DEPS
    extra = [d for d in item.get("dependencies") or [] if split_dep(d)[0] not in known]
    if extra:
        raise ReactBitsError(f"registry now asks {cid} to install {extra}, which Tandem AI does not "
                             "recognise; refusing (update assets/reactbits/manifest.json)")


def fetch_license() -> str:
    cache = CACHE_DIR / "LICENSE.md"
    if cache.is_file():
        return cache.read_text(encoding="utf-8")
    try:
        text = _http_get(LICENSE_URL).decode("utf-8", "replace")
    except Exception:
        return ""
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(text, encoding="utf-8")
    except OSError:
        pass
    return text


# ── installing into a generated project ──────────────────────────────────────

def merge_deps(project_dir, deps: List[str]) -> List[str]:
    """Add deps to package.json (never downgrading). Returns the packages that were added."""
    pj = Path(project_dir) / "package.json"
    if not pj.is_file():
        raise ReactBitsError("package.json does not exist yet; write it first (see the React Bits "
                             "project scaffold) and then call add_component again")
    try:
        data = json.loads(pj.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ReactBitsError(f"package.json is not valid JSON: {e}")
    cur = data.setdefault("dependencies", {})
    dev = data.get("devDependencies", {})
    added = []
    for d in deps:
        name, spec = split_dep(d)
        if name in cur or name in dev:
            continue
        cur[name] = spec
        added.append(name)
    if added:
        pj.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return added


def install(cid: str, project_dir) -> dict:
    """Copy one component into <project>/src/components/reactbits/ and merge its deps.
    The destination comes from our manifest, never from the remote response."""
    c = get(cid)
    if c is None:
        raise ReactBitsError(f"'{cid}' is not in the component manifest")
    item = fetch_item(cid)
    root = Path(project_dir).resolve()
    dest = (root / c["file"]).resolve()
    if root not in dest.parents:
        raise ReactBitsError("refusing to write outside the project")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(item["files"][0]["content"], encoding="utf-8")
    deps = list(dict.fromkeys(list(c["deps"]) + list(item.get("dependencies") or [])))
    added = merge_deps(root, deps)
    notice = dest.parent / "LICENSE-react-bits.md"
    if not notice.exists():
        text = fetch_license()
        notice.write_text(
            "React Bits components in this folder are (c) David Haz, MIT + Commons Clause.\n"
            "Source: https://github.com/DavidHDev/react-bits\n\n" + text, encoding="utf-8")
    return {"id": cid, "file": c["file"], "deps_added": added, "deps": deps,
            "import": c["import"], "usage_snippet": c["usage_snippet"], "weight": c["weight"]}


# ── prompt text ────────────────────────────────────────────────────────────

def planner_summary(enabled: Optional[List[str]] = None) -> str:
    """id, weight and use_when only; compact enough for a small context."""
    rows = [c for c in components() if enabled is None or c["id"] in enabled]
    return "\n".join(f"- {c['id']} [{c['weight']}]: {c['use_when']}" for c in rows)


def coder_reference(cid: str) -> str:
    c = get(cid)
    if not c:
        return ""
    props = ", ".join(p["name"] for p in c["props"][:12])
    return f"{c['id']} ({c['weight']}): {c['import']}\n  props: {props}\n  usage: {c['usage_snippet']}"


def package_name_ok(name: str) -> bool:
    return bool(re.match(r"^(@[a-z0-9-~][a-z0-9-._~]*/)?[a-z0-9-~][a-z0-9-._~]*$", name))


# ── project scaffold (only files that do not exist yet are created) ─────────────────────────
SCAFFOLD: Dict[str, str] = {
    "package.json": json.dumps({
        "name": "site", "private": True, "version": "0.0.0", "type": "module",
        "scripts": {"dev": "vite", "build": "vite build", "preview": "vite preview"},
        "dependencies": {"react": "^19.0.0", "react-dom": "^19.0.0"},
        "devDependencies": {
            "@tailwindcss/vite": "^4.0.0", "@types/react": "^19.0.0",
            "@types/react-dom": "^19.0.0", "@vitejs/plugin-react": "^4.3.4",
            "tailwindcss": "^4.0.0", "typescript": "^5.6.0", "vite": "^6.0.0"}}, indent=2) + "\n",
    "vite.config.ts": (
        "import { defineConfig } from 'vite'\n"
        "import react from '@vitejs/plugin-react'\n"
        "import tailwindcss from '@tailwindcss/vite'\n\n"
        "// base './' so dist/index.html also opens straight from the filesystem\n"
        "export default defineConfig({ base: './', plugins: [react(), tailwindcss()] })\n"),
    "tsconfig.json": json.dumps({"compilerOptions": {
        "target": "ES2020", "lib": ["ES2020", "DOM", "DOM.Iterable"], "module": "ESNext",
        "moduleResolution": "bundler", "jsx": "react-jsx", "strict": False, "skipLibCheck": True,
        "noEmit": True, "isolatedModules": True, "esModuleInterop": True,
        "resolveJsonModule": True}, "include": ["src"]}, indent=2) + "\n",
    "index.html": (
        '<!doctype html>\n<html lang="en">\n  <head>\n    <meta charset="UTF-8" />\n'
        '    <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        "    <title>Site</title>\n  </head>\n  <body>\n    <div id=\"root\"></div>\n"
        '    <script type="module" src="/src/main.tsx"></script>\n  </body>\n</html>\n'),
    "src/main.tsx": (
        "import { StrictMode } from 'react'\n"
        "import { createRoot } from 'react-dom/client'\n"
        "import './index.css'\nimport App from './App'\n\n"
        "createRoot(document.getElementById('root')!).render(\n"
        "  <StrictMode>\n    <App />\n  </StrictMode>,\n)\n"),
    "src/index.css": (
        '@import "tailwindcss";\n\n'
        "html { scroll-behavior: smooth; }\n"
        "@media (prefers-reduced-motion: reduce) { html { scroll-behavior: auto; } }\n"),
    "src/App.tsx": (
        # @engine-placeholder marks this as a stand-in so the engine REPLACES it (file_mode.is_placeholder)
        # instead of appending the real page under it - two `export default` and the build dies.
        "// @engine-placeholder - Replace this placeholder with the real page.\n"
        "export default function App() {\n"
        "  return <main className=\"min-h-screen p-8\">Building...</main>\n}\n"),
    "src/lib/useMotionOk.ts": (
        "import { useEffect, useState } from 'react'\n\n"
        "function useQuery(query: string) {\n"
        "  const [matches, setMatches] = useState(() =>\n"
        "    typeof window === 'undefined' ? false : window.matchMedia(query).matches)\n"
        "  useEffect(() => {\n"
        "    const mq = window.matchMedia(query)\n"
        "    const on = () => setMatches(mq.matches)\n"
        "    on()\n    mq.addEventListener('change', on)\n"
        "    return () => mq.removeEventListener('change', on)\n"
        "  }, [query])\n  return matches\n}\n\n"
        "export const useReducedMotion = () => useQuery('(prefers-reduced-motion: reduce)')\n"
        "export const useIsMobile = () => useQuery('(max-width: 767px), (pointer: coarse)')\n"),
    "src/components/MotionGate.tsx": (
        "import type { ReactNode } from 'react'\n"
        "import { useIsMobile, useReducedMotion } from '../lib/useMotionOk'\n\n"
        "/** Renders `children` only when motion is welcome (no prefers-reduced-motion, not a phone or\n"
        " *  touch device unless allowMobile). Otherwise renders the static `fallback`. */\n"
        "export default function MotionGate({ children, fallback = null, allowMobile = false }: {\n"
        "  children: ReactNode\n  fallback?: ReactNode\n  allowMobile?: boolean\n}) {\n"
        "  const reduced = useReducedMotion()\n  const mobile = useIsMobile()\n"
        "  return <>{reduced || (mobile && !allowMobile) ? fallback : children}</>\n}\n"),
}


def ensure_scaffold(project_dir) -> List[str]:
    """Create the Vite + React + TypeScript + Tailwind scaffold files that are missing.
    Never overwrites. Returns the relative paths created. If the project already has a Vite
    config of its own (.js/.mjs/.ts) the config and package.json are left to the coder."""
    root = Path(project_dir)
    has_vite_cfg = any((root / n).exists() for n in ("vite.config.ts", "vite.config.js", "vite.config.mjs"))
    created = []
    for rel, text in SCAFFOLD.items():
        if has_vite_cfg and rel == "vite.config.ts":
            continue
        p = root / rel
        if p.exists():
            continue
        if rel == "src/App.tsx" and any((root / "src" / n).exists() for n in ("App.jsx", "App.js")):
            continue
        if rel == "src/main.tsx" and any((root / "src" / n).exists() for n in ("main.jsx", "main.js")):
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        created.append(rel)
    return created


def tooling_problems(project_dir) -> List[str]:
    """Things in an existing (coder-written) project that stop React Bits components building."""
    root = Path(project_dir)
    probs = []
    cfg = next((root / n for n in ("vite.config.ts", "vite.config.js", "vite.config.mjs")
                if (root / n).is_file()), None)
    if cfg is None:
        probs.append("no vite.config found")
    elif "tailwindcss" not in cfg.read_text(encoding="utf-8", errors="replace"):
        probs.append(f"{cfg.name} has no tailwindcss() plugin: add "
                     "`import tailwindcss from '@tailwindcss/vite'` and put tailwindcss() in plugins")
    css = root / "src" / "index.css"
    if css.is_file() and "tailwindcss" not in css.read_text(encoding="utf-8", errors="replace"):
        probs.append('src/index.css must start with @import "tailwindcss";')
    return probs


NEEDED_DEV_DEPS = ["tailwindcss@^4.0.0", "@tailwindcss/vite@^4.0.0", "typescript@^5.6.0",
                   "@types/react@^19.0.0", "@types/react-dom@^19.0.0"]


def ensure_dev_deps(project_dir) -> List[str]:
    """Add the build-time packages React Bits needs to an existing package.json."""
    pj = Path(project_dir) / "package.json"
    data = json.loads(pj.read_text(encoding="utf-8"))
    dev = data.setdefault("devDependencies", {})
    have = set(dev) | set(data.get("dependencies", {}))
    added = []
    for d in NEEDED_DEV_DEPS:
        name, spec = split_dep(d)
        if name not in have:
            dev[name] = spec
            added.append(name)
    if added:
        pj.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return added


# ── prompt blocks ──────────────────────────────────────────────────────────────

CODER_RULES = """REACT BITS RULES (automatic; not optional):
1. NEVER hand-write or edit React Bits components. Install them with ONE call listing every id you need,
   e.g. {"tool":"add_component","ids":["Aurora","SplitText"]}. It creates the Vite + React + TypeScript +
   Tailwind scaffold if package.json does not exist yet, copies the files into src/components/reactbits/,
   merges their npm dependencies and runs npm install. Do this FIRST, before writing any page code.
2. Write src/App.tsx and your own section components as .tsx. Do not use the .jsx / JS template.
3. Import each component with the exact import line add_component returns (path relative to the importing
   file) and use the props from its usage example.
4. Lazy-load every HEAVY component: const Aurora = lazy(() => import('./components/reactbits/Aurora'))
   and render it inside <Suspense fallback={...}>.
5. Wrap every heavy component, cursor effect and animated background in
   <MotionGate fallback={<a static CSS equivalent>}> (src/components/MotionGate.tsx, created by the
   scaffold). It shows the fallback for prefers-reduced-motion and on phones/touch. No animated component
   may appear without a fallback. Text animations must render the plain text when motion is off.
6. Backgrounds sit in an absolutely positioned container behind the content:
   <div className="absolute inset-0 -z-10">...</div> inside a relative section. Text on top keeps 4.5:1 contrast.
7. Use components only where the plan puts them. At most one WebGL background per screen.
8. Done means the ENGINE's gate passes: it runs `npm run build` and checks the page in a real browser
   itself, and the Reviewer diagnoses any failure for you. Never run the build or open the browser
   yourself - write the code for your step and finish it.
"""


def planner_block(budget: dict, tier_label: str, enabled: Optional[List[str]] = None) -> str:
    return (
        "REACT BITS COMPONENT LIBRARY (ready-made animated components; the Coder installs them with a "
        "tool and never hand-writes them). id [weight]: when to use\n"
        f"{planner_summary(enabled)}\n\n"
        f"COMPONENT BUDGET ({tier_label} tier): use between {budget['min']} and {budget['max']} DISTINCT "
        f"components in total, at most {budget['max_heavy']} of them [heavy] (heavy = WebGL). Use ONLY ids "
        "from the list above; never invent one. Prefer light/medium; spend a heavy one only on a hero or "
        "background where it earns its cost, and never two backgrounds in the same section.\n"
        "Add a top-level \"sections\" array to the JSON listing, per page section, the component ids it "
        "uses, e.g. \"sections\": [{\"name\": \"hero\", \"components\": [\"Aurora\", \"SplitText\"]}, "
        "{\"name\": \"features\", \"components\": [\"SpotlightCard\"]}]. Use [] for sections with none.\n"
        "The FIRST step must install every planned component (the Coder's add_component tool also creates "
        "the Vite + React + TypeScript + Tailwind project). The LAST step must be ONE step titled 'Verify "
        "in the browser': the engine builds the project and checks it itself, so never add a step that "
        "tells the Coder to run the build or to open the browser.\n\n")


def coder_components_block(sections: List[dict]) -> str:
    seen, lines = [], []
    for s in sections or []:
        ids = [i for i in s.get("components", []) if i]
        if ids:
            lines.append(f"  {s.get('name', 'section')}: {', '.join(ids)}")
        for i in ids:
            if i not in seen:
                seen.append(i)
    if not seen:
        return ""
    refs = "\n".join(coder_reference(i) for i in seen)
    return ("COMPONENTS FOR THIS BUILD (planned per section):\n" + "\n".join(lines)
            + "\n\nREFERENCE (do not write these yourself; add_component installs them):\n" + refs + "\n\n")
