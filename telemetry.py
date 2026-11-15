import psutil
import subprocess
from typing import Tuple


def cpu_power_estimate() -> Tuple[float, float]:
    """Rough CPU package power estimate (W) plus the CPU load percentage."""
    try:
        pct = psutil.cpu_percent()
        return round(pct / 100 * 65, 1), pct
    except Exception:
        return 0.0, 0.0


def _to_number(raw: str, cast, default):
    """nvidia-smi reports '[N/A]' / '[Not Supported]' for unavailable fields."""
    try:
        return cast(raw)
    except (TypeError, ValueError):
        return default


def gpu_stats() -> Tuple[int, int, int, float]:
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,power.draw",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True, timeout=5)
        parts = [p.strip() for p in r.stdout.strip().splitlines()[0].split(",")]
        parts += [""] * (4 - len(parts))
        return (_to_number(parts[0], int, 0),
                _to_number(parts[1], int, 0),
                _to_number(parts[2], int, 0),
                _to_number(parts[3], float, 0.0))
    except Exception:
        return 0, 0, 0, 0.0
