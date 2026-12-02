"""Screenshot change detection for the visual QA loop.

Two jobs, both in service of the platform's mission (maximum quality, minimum cloud tokens):

1. An unchanged page is never sent to a vision model twice. Every screenshot is hashed; when the
   hash for a viewport matches the one stored from the last round, the stored critique result is
   reused and no call is made. A reused result is marked `cached` so nothing reports it as a
   fresh check.
2. Visual regression. The previous screenshot for a viewport is kept, so a later round can say how
   much actually changed. The comparison is a coarse perceptual one (32x32 greyscale mean
   difference), and anything under `NOISE` is treated as rendering noise, not a regression.

Screenshots are also downscaled and JPEG-encoded before they leave the machine: a full-page 1440px
PNG is several megabytes, which a cloud vision model charges for by the tile.

State lives in `<workspace>/.tandem/visual.json`, so it survives a restart and travels with the
project. It holds hashes and results only -- never image bytes.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MAX_WIDTH = 1024          # a vision model reads layout fine at this width; 1440 costs more for nothing
JPEG_QUALITY = 72
NOISE = 0.02              # perceptual difference at or below this is rendering noise, not a change
THUMB = 32                # comparison grid
STATE_DIR = ".tandem"
STATE_FILE = "visual.json"


def _settings_images() -> dict:
    """Settings > Images, for the screenshot size and quality. {} when settings cannot be read."""
    try:
        import settings
        return dict(settings.get().data.get("images") or {})
    except Exception:
        return {}


def _pil():
    try:
        from PIL import Image
        return Image
    except ImportError:
        return None


def digest(png: bytes) -> str:
    """Content hash of one screenshot. Exact: any pixel change is a new hash."""
    return hashlib.sha256(png or b"").hexdigest()


def shrink(png: bytes, max_width: int = MAX_WIDTH, quality: int = JPEG_QUALITY) -> Tuple[bytes, str]:
    """(bytes, mime) ready to send: downscaled to `max_width` and JPEG-encoded.

    Returns the original PNG unchanged when Pillow is missing or the image cannot be read, so a
    missing dependency costs tokens but never breaks the critique."""
    Image = _pil()
    if not Image or not png:
        return png, "image/png"
    import io
    try:
        im = Image.open(io.BytesIO(png))
        im.load()
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        if im.width > max_width:
            h = max(1, round(im.height * max_width / im.width))
            im = im.resize((max_width, h), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=int(quality), optimize=True)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return png, "image/png"


def _grid(png: bytes) -> Optional[List[int]]:
    """A 32x32 greyscale fingerprint, or None when the image cannot be read."""
    Image = _pil()
    if not Image or not png:
        return None
    import io
    try:
        im = Image.open(io.BytesIO(png))
        im.load()
        return list(im.convert("L").resize((THUMB, THUMB), Image.BILINEAR).getdata())
    except Exception:
        return None


def difference(a: bytes, b: bytes) -> Optional[float]:
    """How much two screenshots differ, 0.0 (identical) .. 1.0. None when it cannot be measured.

    Coarse on purpose: a shifted shadow or re-rasterised text moves this by a fraction of a percent,
    a changed layout or a vanished image moves it a lot."""
    if digest(a) == digest(b):
        return 0.0
    ga, gb = _grid(a), _grid(b)
    if not ga or not gb or len(ga) != len(gb):
        return None
    return sum(abs(x - y) for x, y in zip(ga, gb)) / (len(ga) * 255.0)


def is_regression(diff: Optional[float], noise: float = NOISE) -> bool:
    """True only for a difference big enough to be a real visual change (Scenario E)."""
    return diff is not None and diff > noise


class VisualCache:
    """Per-workspace screenshot state. Keys are viewport labels such as "375x812"."""

    def __init__(self, workspace, max_width: int = 0, quality: int = 0):
        cfg = _settings_images()
        max_width = max_width or int(cfg.get("vision_max_width") or MAX_WIDTH)
        quality = quality or int(cfg.get("vision_jpeg_quality") or JPEG_QUALITY)
        self.ws = Path(workspace)
        self.max_width, self.quality = int(max_width), int(quality)
        self.path = self.ws / STATE_DIR / STATE_FILE
        self.data: Dict[str, dict] = {}
        self.shots: Dict[str, bytes] = {}        # this run's bytes, for before/after comparison
        self.reused: List[str] = []              # viewports served from the cache this run
        self.load()

    # -- persistence ---------------------------------------------------------------------
    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.data = raw.get("viewports") or {}
        except (OSError, ValueError):
            self.data = {}

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"version": 1, "saved": time.time(), "viewports": self.data},
                                            indent=2), encoding="utf-8")
        except (OSError, ValueError):
            pass                                  # a read-only workspace loses caching, not correctness

    # -- the token saving ----------------------------------------------------------------
    def prepare(self, label: str, png: bytes) -> dict:
        """Register a freshly captured screenshot for `label`.

        Returns {"hash", "changed", "diff", "regression", "cached_result", "payload", "mime"}:
          changed       - False when this is byte-identical to the stored round (skip the model)
          diff          - perceptual difference against the stored round, None when unmeasurable
          regression    - diff above the noise floor
          cached_result - the result stored alongside that hash, when unchanged
          payload/mime  - the compressed bytes to send, when a call is needed
        """
        h, prev = digest(png), self.data.get(label) or {}
        self.shots[label] = png
        same = bool(prev.get("hash")) and prev["hash"] == h
        if same and label not in self.reused:
            self.reused.append(label)
        diff = 0.0 if same else None
        out = {"hash": h, "changed": not same, "diff": diff, "regression": False,
               "cached_result": prev.get("result") if same else None, "payload": b"", "mime": ""}
        if not same:
            payload, mime = shrink(png, self.max_width, self.quality)
            out["payload"], out["mime"] = payload, mime
        return out

    def compare(self, label: str, png: bytes, previous: bytes) -> dict:
        """Before/after for one viewport, with the noise floor applied."""
        d = difference(previous, png)
        return {"diff": d, "regression": is_regression(d),
                "measured": d is not None, "label": label}

    def store(self, label: str, png: bytes, result: Optional[dict] = None) -> None:
        """Record this round for `label`. The previous hash is kept so history is not lost."""
        prev = self.data.get(label) or {}
        h = digest(png)
        self.data[label] = {"hash": h, "prev_hash": prev.get("hash", ""), "at": time.time(),
                            "bytes": len(png or b""),
                            "result": result if result is not None else prev.get("result")}

    def hits(self) -> List[str]:
        """Viewports served from the cache this run: their screenshot was unchanged, so no model
        call was made for them."""
        return list(self.reused)
