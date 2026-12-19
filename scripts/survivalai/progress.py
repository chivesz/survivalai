"""Progress bars, time-remaining estimates and the shared progress file."""
from __future__ import annotations

import json
import os
import time
from collections import deque
from pathlib import Path


def human_bytes(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_duration(sec: float | None) -> str:
    if sec is None or sec != sec or sec < 0:
        return "--"
    sec = int(sec)
    if sec < 60:
        return f"{sec}s"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h}h {m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d {h}h"


def render_bar(frac: float, eta: float | None = None, width: int = 30) -> str:
    frac = min(max(frac, 0.0), 1.0)
    filled = int(round(frac * width))
    return f"[{'#' * filled}{'.' * (width - filled)}] {frac * 100:5.1f}%  {human_duration(eta)} left"


class RateWindow:
    """Loading rate over a sliding window (default 30 minutes).

    Time remaining uses the recent rate rather than the overall average, so it
    reacts when, say, embedding moves from GPU to CPU.
    """

    def __init__(self, window_sec: float = 1800, clock=time.monotonic):
        self.window = window_sec
        self.clock = clock
        self.samples: deque[tuple[float, float]] = deque()

    def add(self, done: float, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        self.samples.append((now, done))
        while len(self.samples) > 2 and now - self.samples[0][0] > self.window:
            self.samples.popleft()

    def rate(self) -> float | None:
        if len(self.samples) < 2:
            return None
        (t0, d0), (t1, d1) = self.samples[0], self.samples[-1]
        if t1 <= t0 or d1 <= d0:
            return None
        return (d1 - d0) / (t1 - t0)

    def eta(self, done: float, total: float) -> float | None:
        r = self.rate()
        if not r or total <= done:
            return 0.0 if total and done >= total else None
        return (total - done) / r


def write_status(path: Path, **data) -> None:
    data["updated"] = time.time()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def read_status(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
