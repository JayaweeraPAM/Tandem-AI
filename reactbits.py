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
