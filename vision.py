"""Optional Vision model (Settings > Images > Vision model). Used for: choosing between image candidates, alt text,
and the screenshot critique loop. When none is configured every caller is told so and skips; nothing is faked.

Images are sent in each provider's native shape: Ollama `images: [b64]`, OpenAI-compatible `image_url` data URIs,
Anthropic `image` blocks."""
from __future__ import annotations

import base64
import json
import re
from typing import List, Optional, Tuple

import llm
import providers
import settings

SKIPPED = "skipped: no Vision model configured (Settings > Images)"


def config() -> dict:
    return dict((settings.get().data.get("images") or {}).get("vision") or {})


def configured() -> bool:
    c = config()
    return bool(c.get("provider") and c.get("model"))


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


def ask(prompt: str, imgs: List[bytes], max_tokens: int = 1500, mime: str = "image/jpeg") -> Tuple[str, str]:
    """Returns (text, error). error == SKIPPED when no model is configured."""
    if not configured():
        return "", SKIPPED
    c = config()
    try:
        prov = llm.get_provider(c["provider"])
        res = prov.chat(c["model"], _messages(prov.cfg.kind, prompt, imgs, mime),
                        providers.ChatOptions(max_tokens=max_tokens, temperature=0.2, timeout=120))
        return res.text or "", ""
    except Exception as e:
        return "", f"vision call failed: {str(e)[:200]}"


def test() -> str:
    """Settings 'Test' button: one real call with a tiny generated image."""
    if not configured():
        return SKIPPED
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 64), (217, 140, 63)).save(b, "JPEG")
    text, err = ask("What single colour fills this image? Answer in two words.", [b.getvalue()], 30)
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


def critique(shots: List[bytes], brief: str, skill: str) -> Tuple[dict, str]:
    """Full-page screenshots (375 and 1440) -> {"scores": {...}, "fixes": [{"selector","property","value","why"}]}."""
    prompt = (f"You are a senior visual designer reviewing a website. Screenshots: mobile 375px then desktop 1440px.\n"
              f"DESIGN BRIEF:\n{brief}\n\nPLAYBOOK:\n{skill}\n\nScore 1-5 each: {', '.join(RUBRIC)}. Then list the most "
              "important concrete fixes as CSS changes. Reply ONLY JSON: "
              '{"scores": {"hierarchy": 3, ...}, "fixes": [{"selector": ".hero h1", "property": "font-size", '
              '"value": "clamp(2.5rem, 6vw, 4.5rem)", "why": "..."}]}')
    text, err = ask(prompt, shots, 2000, "image/png")
    if err:
        return {}, err
    d = _json(text)
    if not isinstance(d, dict):
        return {}, "vision reply was not JSON"
    fixes = [f for f in (d.get("fixes") or []) if isinstance(f, dict) and f.get("selector") and f.get("property")]
    return {"scores": d.get("scores") or {}, "fixes": fixes[:12]}, ""
