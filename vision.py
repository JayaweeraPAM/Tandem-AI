"""Optional Vision model (Settings > Images > Vision model). Used for: choosing between image candidates, alt text,
and the screenshot critique loop. When none is configured every caller is told so and skips; nothing is faked.

Images are sent in each provider's native shape: Ollama `images: [b64]`, OpenAI-compatible `image_url` data URIs,
Anthropic `image` blocks."""
from __future__ import annotations

import base64
import json
import re
import time
from typing import List, Optional, Tuple

import llm
import providers
import settings
from monitor import bus, estimate_tokens

SKIPPED = "skipped: no Vision model configured (Settings > Images)"
NO_IMAGES = "skipped: the configured Vision model rejected image input"
ROLE = "vision"          # Model Monitor / token accounting label; not one of the three agent roles

# The provider wording when a text-only model is handed an image. Checked case-insensitively.
_NO_IMAGE_RX = re.compile(r"image|vision|multi-?modal|not support|unsupported|invalid.{0,20}content", re.I)

_capable: dict = {}      # "provider/model" -> (True | False | None reason) for this app run


def config() -> dict:
    return dict((settings.get().data.get("images") or {}).get("vision") or {})


def configured() -> bool:
    c = config()
    return bool(c.get("provider") and c.get("model"))


def target() -> str:
    c = config()
    return f"{c.get('provider', '')}/{c.get('model', '')}"


def forget_capability() -> None:
    """Called when the Vision model setting changes, so the next call probes again."""
    _capable.clear()


def supports_images() -> bool:
    """True until a real call proves the model cannot take images. One probe result per model per run:
    never assumed from the model name, never re-probed after it answered once."""
    return _capable.get(target(), True) is not False


def _messages(kind: str, prompt: str, imgs: List[bytes], mime: str = "image/jpeg") -> list:
    b64 = [base64.b64encode(b).decode("ascii") for b in imgs]
    if kind == "ollama":
        return [{"role": "user", "content": prompt, "images": b64}]
    if kind == "anthropic":
        return [{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": mime,
                                                                          "data": d}} for d in b64]
                 + [{"type": "text", "text": prompt}]}]
    return [{"role": "user", "content": [{"type": "text", "text": prompt}]
             + [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{d}"}} for d in b64]}]


def ask(prompt: str, imgs: List[bytes], max_tokens: int = 1500, mime: str = "image/jpeg",
        label: str = "vision") -> Tuple[str, str]:
    """One vision call, reported on the Model Monitor bus so its tokens are tracked like any other call.

    Returns (text, error). error == SKIPPED when no model is configured, NO_IMAGES when this model has
    already been shown not to accept images."""
    if not configured():
        return "", SKIPPED
    if not supports_images():
        return "", NO_IMAGES
    c = config()
    key, t0 = target(), time.time()
    cid = bus.start_call(ROLE, c["provider"], c["model"],
                         f"[{label}: {len(imgs)} image(s), {sum(len(i) for i in imgs)} bytes]\n{prompt}")
    try:
        prov = llm.get_provider(c["provider"])
        res = prov.chat(c["model"], _messages(prov.cfg.kind, prompt, imgs, mime),
                        providers.ChatOptions(max_tokens=max_tokens, temperature=0.2, timeout=120))
    except Exception as e:
        msg = str(e)[:200]
        # A text-only model: remember it, so the rest of the run skips instead of paying for the same refusal.
        if isinstance(e, providers.ProviderError) and e.kind == "bad_request" and _NO_IMAGE_RX.search(msg):
            _capable[key] = False
            bus.end_call(cid, ROLE, False, total_ms=(time.time() - t0) * 1000, error=msg)
            bus.error(ROLE, "no_images", getattr(e, "status", 0), msg)
            return "", f"{NO_IMAGES}: {msg}"
        bus.end_call(cid, ROLE, False, total_ms=(time.time() - t0) * 1000, error=msg)
        bus.error(ROLE, getattr(e, "kind", "call"), getattr(e, "status", 0), msg)
        return "", f"vision call failed: {msg}"
    _capable[key] = True
    u = res.usage
    tin, tout = (u.prompt_tokens, u.completion_tokens) if u else (0, 0)
    est = not (tin or tout)
    if est:
        tin, tout = estimate_tokens(prompt), estimate_tokens(res.text or "")
    bus.end_call(cid, ROLE, True, res.text or "", getattr(res, "thinking", "") or "", tin, tout,
                 total_ms=res.latency_ms or (time.time() - t0) * 1000, estimated=est)
    return res.text or "", ""


def test() -> str:
    """Settings 'Test' button: one real call with a tiny generated image. Also the capability probe:
    its answer is what decides whether this model is sent screenshots for the rest of the run."""
    if not configured():
        return SKIPPED
    _capable.pop(target(), None)
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 64), (217, 140, 63)).save(b, "JPEG")
    text, err = ask("What single colour fills this image? Answer in two words.", [b.getvalue()], 30,
                    label="capability probe")
    return err or f"OK: {text.strip()[:60]}"


def _json(text: str):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except ValueError:
        return None


def choose(previews: List[bytes], need: dict, palette: dict) -> Optional[int]:
    """Pick the best candidate by relevance, composition, room for text and mood vs the palette."""
    prompt = (f"These {len(previews)} photos are candidates (numbered 0..{len(previews) - 1} in order) for the "
              f"{need.get('purpose')} image of a website. Wanted: {need.get('query')}; mood: {need.get('mood', '')}; "
              f"palette: {palette}; text will be placed over it: {bool(need.get('text_overlay'))}. Judge relevance, "
              'composition, empty space for text and colour fit. Reply ONLY JSON {"best": <index>, "alt": "<alt text, '
              'under 120 characters>"}')
    text, err = ask(prompt, previews, 200)
    d = _json(text) if not err else None
    if d and isinstance(d.get("best"), int):
        choose.last_alt = str(d.get("alt") or "")[:140]
        return d["best"]
    return None


choose.last_alt = ""


RUBRIC = ("hierarchy", "spacing rhythm", "typography", "color and contrast", "imagery quality", "component polish",
          "responsiveness", "brand fit")


def critique(shots: List[bytes], brief: str, skill: str, mime: str = "image/png",
             labels: Optional[List[str]] = None) -> Tuple[dict, str]:
    """Full-page screenshots -> {"scores": {...}, "fixes": [{"selector","property","value","why"}]}.

    `labels` are the viewports the screenshots were taken at, in order ("375x812", "1366x768", ...), so the
    model is told what it is looking at instead of assuming the old fixed 375/1440 pair."""
    shown = " then ".join(labels) if labels else "mobile 375px then desktop 1440px"
    prompt = (f"You are a senior visual designer reviewing a website. Screenshots, in order: {shown}.\n"
              f"DESIGN BRIEF:\n{brief}\n\nPLAYBOOK:\n{skill}\n\nScore 1-5 each: {', '.join(RUBRIC)}. Then list the most "
              "important concrete fixes as CSS changes. Reply ONLY JSON: "
              '{"scores": {"hierarchy": 3, ...}, "fixes": [{"selector": ".hero h1", "property": "font-size", '
              '"value": "clamp(2.5rem, 6vw, 4.5rem)", "why": "..."}]}')
    text, err = ask(prompt, shots, 2000, mime, label="design critique")
    if err:
        return {}, err
    d = _json(text)
    if not isinstance(d, dict):
        return {}, "vision reply was not JSON"
    fixes = [f for f in (d.get("fixes") or []) if isinstance(f, dict) and f.get("selector") and f.get("property")]
    return {"scores": d.get("scores") or {}, "fixes": fixes[:12]}, ""
