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

    def __init__(self, folder: str, device_name: str):
        os.makedirs(folder, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", device_name).strip("_") or "device"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(folder, f"{safe}_{stamp}.csv")
        self._f = open(self.path, "w", newline="", encoding="utf-8")
        self._w = csv.writer(self._f)
        self._w.writerow(self.HEADER)
        self._t0: float | None = None

    def write(self, t, pv, sp, wsp, out, stable, step="", event=""):
        if self._t0 is None:
            self._t0 = t
        dev = (pv - sp) if (pv is not None and sp is not None) else None
        self._w.writerow([datetime.fromtimestamp(t).isoformat(timespec="seconds"),
                          f"{t - self._t0:.1f}", _fmt(pv), _fmt(sp), _fmt(wsp),
                          _fmt(out, 1), _fmt(dev), int(bool(stable)), step, event])
        self._f.flush()

    def close(self):
        try:
            self._f.close()
        except Exception:
            pass
