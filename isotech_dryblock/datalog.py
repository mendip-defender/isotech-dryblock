"""CSV data logging."""

from __future__ import annotations

import csv
import os
import re
from datetime import datetime


def _fmt(v, nd=3):
    return "" if v is None else f"{v:.{nd}f}"


class CsvLogger:
    HEADER = ["timestamp", "elapsed_s", "pv_degC", "setpoint_degC", "working_sp_degC",
              "output_pct", "deviation_degC", "stable", "program_step", "event"]

    def __init__(self, folder: str, device_name: str, channels: list[str] | None = None):
        os.makedirs(folder, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", device_name).strip("_") or "device"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(folder, f"{safe}_{stamp}.csv")
        self._f = open(self.path, "w", newline="", encoding="utf-8")
        self._w = csv.writer(self._f)
        self.channels = list(channels or [])
        extra = []
        for c in self.channels:
            col = re.sub(r"[^A-Za-z0-9]+", "_", c).strip("_")
            extra += [f"{col}_degC", f"{col}_minus_block_degC"]
        self._w.writerow(self.HEADER + extra)
        self._t0: float | None = None
        self.rows = 0

    def write(self, t, pv, sp, wsp, out, stable, step="", event="", extras=None):
        if self._t0 is None:
            self._t0 = t
        dev = (pv - sp) if (pv is not None and sp is not None) else None
        self._w.writerow([datetime.fromtimestamp(t).isoformat(timespec="seconds"),
                          f"{t - self._t0:.1f}", _fmt(pv), _fmt(sp), _fmt(wsp),
                          _fmt(out, 1), _fmt(dev), int(bool(stable)), step, event]
                         + [x for v in (extras or [None] * len(self.channels))
                            for x in (_fmt(v), _fmt(None if v is None or pv is None else v - pv))])
        self._f.flush()
        self.rows += 1

    def close(self):
        try:
            self._f.close()
        except Exception:
            pass
