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


def gpu_temperature():
    """GPU temperature in degrees C, or None when nvidia-smi is unavailable."""
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu",
                            "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, check=True, timeout=5)
        return int(float(r.stdout.strip().splitlines()[0]))
    except Exception:
        return None


def cpu_temperature():
    """CPU temperature in degrees C, or None (Windows rarely exposes it)."""
    try:
        sensors = psutil.sensors_temperatures()          # not available on Windows
        for entries in sensors.values():
            for e in entries:
                if e.current:
                    return int(e.current)
    except Exception:
        pass
    return None


def gpu_snapshot() -> dict:
    """One nvidia-smi call: util %, VRAM used/total MB, power W, temperature C (None when n/a)."""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,power.draw,temperature.gpu",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, check=True, timeout=5)
        p = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        p += [""] * (5 - len(p))
        return {"util": _to_number(p[0], int, 0), "vram_used": _to_number(p[1], int, 0),
                "vram_total": _to_number(p[2], int, 0), "power": _to_number(p[3], float, 0.0),
                "temp": (lambda t: None if t is None else int(round(t)))(_to_number(p[4], float, None))}
    except Exception:
        return {"util": 0, "vram_used": 0, "vram_total": 0, "power": 0.0, "temp": None}
