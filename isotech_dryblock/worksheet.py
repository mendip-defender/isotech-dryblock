"""Calibration worksheet: Set Point / Applied / Measured / Deviation per captured point.

No Qt here. A *capture* is the average of every reading the app has (block,
master probe, every Pico channel) over the last N seconds at one set point,
plus any values typed in by hand for thermometers read by eye. The worksheet
view then picks which reading is *Applied* (the reference, normally the master
probe) and which is *Measured* (the unit under test), and
Deviation = Measured - Applied, as on the certificate.
"""

from __future__ import annotations

import bisect
import math
import statistics
from dataclasses import dataclass, field

BLOCK = "block"
TYPED = "typed:"        # prefix for hand-read thermometers


@dataclass
class Capture:
    t: float                          # when it was taken (end of the average)
    setpoint: float | None
    seconds: float                    # averaging window actually used
    values: dict[str, float | None] = field(default_factory=dict)   # name -> mean
    sds: dict[str, float | None] = field(default_factory=dict)
    note: str = ""


def _mean_sd(vals):
    vals = [v for v in vals if v is not None and not math.isnan(v)]
    if not vals:
        return None, None
    return statistics.fmean(vals), (statistics.stdev(vals) if len(vals) > 1 else 0.0)


def capture(t_now: float, window_s: float, ts: list[float], series: dict[str, list[float]],
            setpoints: list[float]) -> Capture:
    """Average every series over the last ``window_s`` seconds of ``ts``.

    ``series`` and ``setpoints`` are aligned with ``ts`` (NaN = no reading).
    """
    i0 = bisect.bisect_left(ts, t_now - window_s)
    sp = next((v for v in reversed(setpoints) if v is not None and not math.isnan(v)), None)
    used = (ts[-1] - ts[i0]) if len(ts) > i0 else 0.0
    cap = Capture(t_now, sp, used)
    for name, hist in series.items():
        m, sd = _mean_sd(hist[i0:len(ts)])
        cap.values[name] = m
        cap.sds[name] = sd
    return cap


@dataclass
class Row:
    n: int
    setpoint: float | None
    applied: float | None
    measured: float | None

    @property
    def deviation(self) -> float | None:
        if self.applied is None or self.measured is None:
            return None
        return self.measured - self.applied


class Worksheet:
    def __init__(self):
        self.captures: list[Capture] = []
        self.typed_names: list[str] = []          # hand-read thermometers

    def add(self, cap: Capture) -> int:
        self.captures.append(cap)
        return len(self.captures) - 1

    def remove(self, i: int):
        if 0 <= i < len(self.captures):
            del self.captures[i]

    def add_typed(self, name: str) -> str:
        name = name.strip()
        if not name:
            raise ValueError("Give the thermometer a name")
        if name in self.typed_names:
            raise ValueError(f"'{name}' is already in the list")
        self.typed_names.append(name)
        return TYPED + name

    def set_typed(self, i: int, key: str, value: float | None):
        self.captures[i].values[key] = value

    def set_setpoint(self, i: int, value: float | None):
        self.captures[i].setpoint = value

    def rows(self, applied: str, measured: str) -> list[Row]:
        return [Row(i + 1, c.setpoint, c.values.get(applied), c.values.get(measured))
                for i, c in enumerate(self.captures)]

    def measured_names(self) -> list[str]:
        """Every reading that appears in any capture, typed ones last."""
        seen: list[str] = []
        for c in self.captures:
            for k in c.values:
                if k not in seen and not k.startswith(TYPED):
                    seen.append(k)
        return seen + [TYPED + n for n in self.typed_names]


def display_name(key: str) -> str:
    if key == BLOCK:
        return "Block (controller)"
    if key.startswith(TYPED):
        return f"{key[len(TYPED):]} (typed in)"
    return key


def export_xlsx(path: str, ws_data: Worksheet, applied: str, measured: list[str],
                block_name: str, decimals: int = 2) -> None:
    """One sheet per measured channel laid out like the certificate worksheet,
    plus a sheet with every captured average."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    bold = Font(bold=True)
    fill = PatternFill("solid", fgColor="DDEBF7")
    fmt = "0" if decimals <= 0 else "0." + "0" * decimals
    first = True
    for key in measured or [BLOCK]:
        title = display_name(key)
        safe = "".join(ch for ch in title if ch not in '[]:*?/\\')[:31] or "Sheet"
        ws = wb.active if first else wb.create_sheet()
        first = False
        name, k = safe, 2
        while name in [w.title for w in wb.worksheets if w is not ws]:
            name = f"{safe[:28]} {k}"
            k += 1
        ws.title = name
        ws["A1"] = f"{block_name}: {title}"
        ws["A1"].font = Font(bold=True, size=13)
        ws["A2"] = f"Applied = {display_name(applied)}.  Deviation = Measured - Applied."
        for c, h in enumerate(["", "Set Points (°C)", "Applied (°C)", "Measured (°C)",
                               "Deviation (°C)"], 1):
            cell = ws.cell(row=4, column=c, value=h)
            cell.font = bold
            cell.fill = fill
            cell.alignment = Alignment(horizontal="center")
        for i, r in enumerate(ws_data.rows(applied, key)):
            row = 5 + i
            vals = [r.n, r.setpoint, r.applied, r.measured, r.deviation]
            for c, v in enumerate(vals, 1):
                cell = ws.cell(row=row, column=c,
                               value=None if v is None else (round(v, 6) if c > 1 else v))
                if c > 1:
                    cell.number_format = fmt
        for col, w in zip("ABCDE", (5, 16, 16, 16, 16)):
            ws.column_dimensions[col].width = w

    ws = wb.create_sheet("All readings")
    names = [BLOCK] + [k for k in ws_data.measured_names() if k != BLOCK]
    head = ["#", "Time", "Set point (°C)", "Averaged over (s)"] + \
           [display_name(k) for k in names] + [f"SD {display_name(k)}" for k in names
                                               if not k.startswith(TYPED)]
    for c, h in enumerate(head, 1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = bold
        cell.fill = fill
    from datetime import datetime
    for i, cap in enumerate(ws_data.captures, 1):
        row = [i, datetime.fromtimestamp(cap.t).strftime("%Y-%m-%d %H:%M:%S"), cap.setpoint,
               round(cap.seconds, 1)]
        row += [None if cap.values.get(k) is None else round(cap.values[k], 6) for k in names]
        row += [None if cap.sds.get(k) is None else round(cap.sds[k], 6) for k in names
                if not k.startswith(TYPED)]
        ws.append(row)
    ws.column_dimensions["B"].width = 20
    wb.save(path)
