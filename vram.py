"""Rough VRAM estimate for local models, for a non-blocking warning only."""
import re
from typing import Optional

# GB per billion parameters for common quantisations (weights only).
_QUANT = [("fp32", 4.0), ("fp16", 2.0), ("f16", 2.0), ("bf16", 2.0), ("q8", 1.06),
          ("q6", 0.82), ("q5", 0.70), ("q4", 0.60), ("q3", 0.48), ("q2", 0.36)]
_DEFAULT_Q = 0.60          # Ollama's default tag is Q4_K_M


def estimate_gb(model: str, num_ctx: int = 16384) -> Optional[float]:
    """Estimated GPU memory (GB), or None when the size can't be read from the name
    or the model is cloud-hosted."""
    name = (model or "").lower()
    if not name or "cloud" in name:
        return None
    m = re.search(r"(?<![a-z0-9])(\d+(?:\.\d+)?)b(?![a-z])", name)
    if not m:
        return None
    params = float(m.group(1))
    per = next((v for k, v in _QUANT if k in name), _DEFAULT_Q)
    kv = 0.25 * (num_ctx / 8192) * max(1.0, params / 7)      # crude KV-cache allowance
    return round(params * per + kv + 0.5, 1)


def warning(model: str, num_ctx: int, limit_gb: float = 8.0) -> str:
    est = estimate_gb(model, num_ctx)
    if est is None or est <= limit_gb:
        return ""
    return (f"{model} needs ~{est} GB, likely over your {limit_gb:g} GB of VRAM. "
            f"Try a Q4 quant or a smaller model, or lower num_ctx (now {num_ctx}).")
