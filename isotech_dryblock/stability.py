"""Stability detection.

Two criteria (choose one):

* ``setpoint`` - every reading in the last *window* is within +/-band of the
  setpoint. Good when you trust the controller is tracking its setpoint.
* ``spread``   - max-min of readings in the last *window* is <= 2*band, i.e.
  the block has stopped moving, wherever it settled. Useful when the block
  settles with a small offset from the setpoint.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass
class StabilityConfig:
    band: float = 0.05          # degC, +/-
    window_min: float = 5.0     # minutes
    mode: str = "setpoint"      # 'setpoint' or 'spread'


@dataclass
class StabilityStatus:
    stable: bool
    in_band: bool               # current reading inside the band
    progress: float             # 0..1 of the window satisfied so far
    seconds_in_band: float
    spread: float | None        # max-min over the window
    deviation: float | None     # pv - sp
    just_became_stable: bool = False


class StabilityMonitor:
    def __init__(self, config: StabilityConfig | None = None):
        self.config = config or StabilityConfig()
        self.samples: deque[tuple[float, float]] = deque()
        self._band_since: float | None = None
        self._stable = False
        self._sp: float | None = None

    def reset(self) -> None:
        self.samples.clear()
        self._band_since = None
        self._stable = False

    def set_config(self, config: StabilityConfig) -> None:
        self.config = config
        self.reset()

    @property
    def stable(self) -> bool:
        return self._stable

    def update(self, t: float, pv: float, sp: float | None) -> StabilityStatus:
        cfg = self.config
        window = cfg.window_min * 60.0
        if sp is not None and self._sp is not None and abs(sp - self._sp) > 1e-6:
            self.reset()                      # setpoint changed: start again
        self._sp = sp if sp is not None else self._sp

        self.samples.append((t, pv))
        # keep one sample at or before the start of the window
        while len(self.samples) > 1 and self.samples[1][0] <= t - window:
            self.samples.popleft()

        recent = [v for ts, v in self.samples if ts >= t - window]
        spread = max(recent) - min(recent) if recent else None
        dev = (pv - self._sp) if self._sp is not None else None

        if cfg.mode == "spread" or self._sp is None:
            # longest trailing run of readings whose max-min fits in 2*band
            pts = self.samples
            i = len(pts) - 1
            lo = hi = pts[i][1]
            while i > 0:
                v = pts[i - 1][1]
                if max(hi, v) - min(lo, v) > 2 * cfg.band:
                    break
                lo, hi = min(lo, v), max(hi, v)
                i -= 1
            self._band_since = pts[i][0]
            in_band_now = i < len(pts) - 1
        else:
            in_band_now = abs(dev) <= cfg.band
            if in_band_now:
                if self._band_since is None:
                    self._band_since = t
            else:
                self._band_since = None

        secs = (t - self._band_since) if self._band_since is not None else 0.0
        progress = min(1.0, secs / window) if window > 0 else 1.0
        now_stable = secs >= window and in_band_now
        just = now_stable and not self._stable
        self._stable = now_stable
        return StabilityStatus(now_stable, in_band_now, progress, secs, spread, dev, just)
