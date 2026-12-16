"""Guided block characterisation test, following EURAMET cg-13 (v4.0).

This module has no Qt in it: the GUI feeds it one reading a second through
``BlockTest.update()`` and shows what it asks for. Everything is measured as a
difference, test probe minus reference, so that slow drift of the block
cancels out of the axial, well-to-well and loading results.

What is measured at each temperature point (each one can be switched off):

* **Stability** (cg-13 3.5): the reference is logged for a set time (30 min by
  default). Result: half the max-min range.
* **Axial homogeneity** (cg-13 3.2 / Annex B): the test probe is read at the
  bottom of the measuring well, lifted 20 mm and 40 mm, then put back to the
  bottom. Result: largest |(probe - ref) at height - (probe - ref) at bottom|.
  The 20 mm value is also reported as the immersion (stem conduction) term
  (cg-13 4.3).
* **Well-to-well (radial) homogeneity** (cg-13 3.3): the test probe is moved
  through the other wells in turn, then back to the measuring well. Result:
  largest minus smallest (probe - ref) over the wells.
* **Loading effect** (cg-13 3.4): (probe - ref) with the other wells empty,
  then with every other well filled with probes. Result: the change.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Well layouts of Jack's blocks
# ---------------------------------------------------------------------------


@dataclass
class Well:
    name: str
    diameter_mm: float
    depth_mm: float

    def label(self) -> str:
        return f"{self.name} ({self.diameter_mm:g} mm x {self.depth_mm:g} mm)"


LAYOUTS: dict[str, list[Well]] = {
    "Venus (6-hole insert)": [
        Well("A", 4.5, 157), Well("B", 4.5, 157), Well("C", 6.4, 157),
        Well("D", 6.4, 157), Well("E", 8.0, 157), Well("F", 9.5, 157)],
    "FastCal (standard insert)": [
        Well("A", 4.5, 140), Well("B", 4.5, 140), Well("C", 6.5, 140), Well("D", 8.0, 140)],
}

# Jack's usual calibration temperatures, filtered by each block's range.
GENERAL_POINTS = [-20, -10, 0, 50, 100, 200, 300, 400, 500]
BLOCK_RANGES = {"Venus (6-hole insert)": (-35.0, 140.0),
                "FastCal (standard insert)": (35.0, 650.0)}


def default_layout(model_guess: str, port: str = "") -> str:
    text = f"{model_guess} {port}".lower()
    if "fast" in text:
        return "FastCal (standard insert)"
    return "Venus (6-hole insert)"


def default_points(layout: str) -> list[float]:
    lo, hi = BLOCK_RANGES.get(layout, (-1e9, 1e9))
    return [float(p) for p in GENERAL_POINTS if lo <= p <= hi]


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class PointPlan:
    temperature: float
    stability: bool = True
    axial: bool = True
    wells: bool = True
    loading: bool = True


@dataclass
class BlockTestConfig:
    block_name: str
    layout: str
    wells: list[Well]
    measuring_well: str                 # well the test probe lives in
    reference_well: str = ""            # well holding the reference probe ("" = built in)
    reference: str = "block"            # channel name; "block" = controller reading
    probe: str = ""                     # test probe channel name
    points: list[PointPlan] = field(default_factory=list)
    heights_mm: list[float] = field(default_factory=lambda: [20.0, 40.0])
    stability_min: float = 30.0         # cg-13: 30 min
    block_settle_band: float = 0.05     # +/- degC, reference not moving
    block_settle_min: float = 10.0
    probe_settle_band: float = 0.02     # +/- degC, (probe - ref) not moving
    probe_settle_min: float = 3.0
    average_s: float = 60.0
    approach_c: float = 1.0             # block within this of setpoint before settling

    def other_wells(self) -> list[Well]:
        return [w for w in self.wells
                if w.name not in (self.measuring_well, self.reference_well)]

    def well(self, name: str) -> Well | None:
        return next((w for w in self.wells if w.name == name), None)

    def check(self) -> list[str]:
        errs = []
        if not self.points:
            errs.append("Add at least one temperature point.")
        if not self.probe:
            errs.append("Pick the channel of the test probe.")
        if self.probe and self.probe == self.reference:
            errs.append("The test probe and the reference must be different channels.")
        if self.well(self.measuring_well) is None:
            errs.append("Pick the measuring well.")
        if self.reference_well and self.reference_well == self.measuring_well:
            errs.append("The reference probe and the test probe can't share a well.")
        if any(p.wells for p in self.points) and not self.other_wells():
            errs.append("Well-to-well needs at least one other free well.")
        if any(p.loading for p in self.points) and not self.other_wells():
            errs.append("The loading test needs at least one other free well.")
        temps = [p.temperature for p in self.points]
        if len(set(temps)) != len(temps):
            errs.append("Each temperature point can only appear once.")
        return errs


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


@dataclass
class Step:
    kind: str                   # setpoint | prompt | settle | record | measure
    point: float
    text: str                   # what the user sees
    key: tuple = ()             # where a measurement is stored
    minutes: float = 0.0


def build_steps(cfg: BlockTestConfig) -> list[Step]:
    steps: list[Step] = []
    mw = cfg.well(cfg.measuring_well)
    mw_text = mw.label() if mw else cfg.measuring_well
    ref_where = (f"The reference probe stays in well {cfg.reference_well} throughout."
                 if cfg.reference_well else "")
    first = True
    for p in cfg.points:
        T = p.temperature
        if first:
            steps.append(Step("prompt", T,
                              f"Put the test probe ({cfg.probe}) in well {mw_text}, all "
                              f"the way to the bottom. Leave every other well empty, and "
                              f"fit the insulation plug if you use one. {ref_where}"))
            first = False
        steps.append(Step("setpoint", T, f"Going to {T:g} °C and waiting for the block to "
                                         f"settle (reference within ±{cfg.block_settle_band:g} "
                                         f"°C for {cfg.block_settle_min:g} min)."))
        steps.append(Step("settle", T, "Waiting for the test probe to settle."))
        if p.stability:
            steps.append(Step("record", T, f"Stability: logging for {cfg.stability_min:g} "
                                           f"min. Don't touch the probes.",
                              key=("stability",), minutes=cfg.stability_min))
        steps.append(Step("measure", T, "Measuring with the probe at the bottom.",
                          key=("bottom", 0)))
        if p.axial:
            for h in cfg.heights_mm:
                steps.append(Step("prompt", T, f"Axial: lift the test probe {h:g} mm off "
                                               f"the bottom of well {cfg.measuring_well} "
                                               f"and hold it there (a marked collar or "
                                               f"clip on the stem helps)."))
                steps.append(Step("settle", T, f"Waiting for the probe to settle at "
                                               f"{h:g} mm."))
                steps.append(Step("measure", T, f"Measuring at {h:g} mm.", key=("axial", h)))
            steps.append(Step("prompt", T, f"Axial: put the test probe back to the bottom "
                                           f"of well {cfg.measuring_well}."))
            steps.append(Step("settle", T, "Waiting for the probe to settle at the bottom."))
            steps.append(Step("measure", T, "Measuring at the bottom again.",
                              key=("bottom", 1)))
        if p.wells:
            for w in cfg.other_wells():
                steps.append(Step("prompt", T, f"Well-to-well: move the test probe to "
                                               f"well {w.label()}, all the way down."))
                steps.append(Step("settle", T, f"Waiting for the probe to settle in "
                                               f"well {w.name}."))
                steps.append(Step("measure", T, f"Measuring in well {w.name}.",
                                  key=("well", w.name)))
            steps.append(Step("prompt", T, f"Well-to-well: put the test probe back in well "
                                           f"{mw_text}, all the way down."))
            steps.append(Step("settle", T, "Waiting for the probe to settle."))
            steps.append(Step("measure", T, f"Measuring in well {cfg.measuring_well} again.",
                              key=("bottom", 2)))
        if p.loading:
            names = ", ".join(w.name for w in cfg.other_wells())
            steps.append(Step("prompt", T, f"Loading: fill every other well ({names}) "
                                           f"with probes like the ones you calibrate (the "
                                           f"test probe stays in well {cfg.measuring_well})."))
            steps.append(Step("settle", T, "Waiting for the block to recover from loading."))
            steps.append(Step("measure", T, "Measuring with the block loaded.",
                              key=("loaded",)))
            steps.append(Step("prompt", T, f"Loading: take the extra probes out of wells "
                                           f"{names}. Leave the test probe where it is."))
    return steps


# ---------------------------------------------------------------------------
# Measurements and results
# ---------------------------------------------------------------------------


@dataclass
class Measurement:
    point: float
    key: tuple
    t_start: float
    t_end: float
    n: int
    ref_mean: float
    probe_mean: float
    diff_mean: float            # probe - ref
    diff_sd: float
    ref_min: float = math.nan
    ref_max: float = math.nan
    probe_min: float = math.nan
    probe_max: float = math.nan

    def what(self) -> str:
        k = self.key
        if k[0] == "stability":
            return "Stability record"
        if k[0] == "bottom":
            return ["Bottom", "Bottom (after axial)", "Measuring well (after wells)"][k[1]]
        if k[0] == "axial":
            return f"Lifted {k[1]:g} mm"
        if k[0] == "well":
            return f"Well {k[1]}"
        if k[0] == "loaded":
            return "Other wells loaded"
        return str(k)


def _summarise(point, key, samples) -> Measurement:
    ts = [s[0] for s in samples]
    ref = [s[1] for s in samples]
    pr = [s[2] for s in samples]
    d = [b - a for a, b in zip(ref, pr)]
    return Measurement(point, key, ts[0], ts[-1], len(samples),
                       statistics.fmean(ref), statistics.fmean(pr), statistics.fmean(d),
                       statistics.stdev(d) if len(d) > 1 else 0.0,
                       min(ref), max(ref), min(pr), max(pr))


@dataclass
class PointResult:
    temperature: float
    stability_half_range: float | None = None   # reference, (max-min)/2
    stability_probe_half_range: float | None = None
    stability_sd: float | None = None
    axial: dict[float, float] = field(default_factory=dict)  # height -> delta vs bottom
    axial_max: float | None = None
    immersion_20mm: float | None = None
    bottom_repeat: float | None = None
    wells: dict[str, float] = field(default_factory=dict)    # well -> probe - ref
    well_to_well: float | None = None
    loading: float | None = None


def compute_results(cfg: BlockTestConfig, ms: list[Measurement]) -> list[PointResult]:
    out = []
    for p in cfg.points:
        T = p.temperature
        r = PointResult(T)
        mine = [m for m in ms if m.point == T]
        get = lambda key: next((m for m in reversed(mine) if m.key == key), None)  # noqa: E731
        st = get(("stability",))
        if st:
            r.stability_half_range = (st.ref_max - st.ref_min) / 2
            r.stability_probe_half_range = (st.probe_max - st.probe_min) / 2
            r.stability_sd = st.diff_sd
        b0, b1, b2 = get(("bottom", 0)), get(("bottom", 1)), get(("bottom", 2))
        if b0 and b1:
            base = (b0.diff_mean + b1.diff_mean) / 2
            r.bottom_repeat = abs(b1.diff_mean - b0.diff_mean)
        else:
            base = b0.diff_mean if b0 else None
        if base is not None:
            for h in cfg.heights_mm:
                m = get(("axial", h))
                if m:
                    r.axial[h] = m.diff_mean - base
            if r.axial:
                r.axial_max = max(abs(v) for v in r.axial.values())
                if 20.0 in r.axial:
                    r.immersion_20mm = abs(r.axial[20.0])
        # well-to-well: measuring well = mean of the readings either side of the tour
        before = b1 or b0
        wells = {k[1]: m.diff_mean for m in mine for k in [m.key] if k[0] == "well"}
        if wells:
            mw = [m.diff_mean for m in (before, b2) if m]
            if mw:
                wells = {cfg.measuring_well: statistics.fmean(mw), **wells}
            r.wells = wells
            r.well_to_well = max(wells.values()) - min(wells.values())
        loaded = get(("loaded",))
        unloaded = b2 or b1 or b0
        if loaded and unloaded:
            r.loading = abs(loaded.diff_mean - unloaded.diff_mean)
        out.append(r)
    return out


# Rows of the 'Inputs' sheet of Dry_block_uncertainty_budgets.xlsx that this
# test supplies, in the order they appear there.
BUDGET_ROWS = [
    ("Reference probe stem conduction (half-width)", "immersion_20mm",
     "Change in (probe - ref) when lifted 20 mm (cg-13 4.3)"),
    ("Well-to-well difference, largest measured", "well_to_well",
     "Largest minus smallest (probe - ref) over the wells (cg-13 3.3)"),
    ("Axial difference over lower 40 mm, largest measured", "axial_max",
     "Largest change in (probe - ref) between bottom and 20/40 mm (cg-13 3.2)"),
    ("Loading effect, largest measured", "loading",
     "Change in (probe - ref), other wells empty vs loaded (cg-13 3.4)"),
    ("Stability over reading period (half-width)", "stability_half_range",
     "Half the max-min range of the reference over the record (cg-13 3.5)"),
]


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------


class _Window:
    """Rolling window: is the series' max-min within 2*band for the whole window?"""

    def __init__(self, minutes: float, band: float):
        self.span, self.band = minutes * 60.0, band
        self.buf: deque[tuple[float, float]] = deque()

    def add(self, t: float, v: float):
        self.buf.append((t, v))
        while len(self.buf) > 1 and self.buf[1][0] <= t - self.span:
            self.buf.popleft()

    def progress(self) -> float:
        """0..1: how much of the window the latest quiet run covers."""
        if not self.buf:
            return 0.0
        pts = list(self.buf)
        i = len(pts) - 1
        lo = hi = pts[i][1]
        while i > 0:
            v = pts[i - 1][1]
            if max(hi, v) - min(lo, v) > 2 * self.band:
                break
            lo, hi = min(lo, v), max(hi, v)
            i -= 1
        quiet = pts[-1][0] - pts[i][0]
        return min(1.0, quiet / self.span) if self.span > 0 else 1.0

    def spread(self) -> float | None:
        if not self.buf:
            return None
        vals = [v for _, v in self.buf]
        return max(vals) - min(vals)


class BlockTest:
    """Feed it ``update(t, pv, ref, probe)`` once a second.

    ``update`` returns a list of actions for the GUI: ``("setpoint", T)``,
    ``("alert", text)`` (the user is needed) and ``("done", None)``.
    """

    def __init__(self, cfg: BlockTestConfig):
        self.cfg = cfg
        self.steps = build_steps(cfg)
        self.index = -1
        self.measurements: list[Measurement] = []
        self.finished = False
        self.aborted = False
        self.waiting_for_user = False
        self.progress = 0.0
        self.detail = ""
        self._t0: float | None = None
        self._samples: list[tuple[float, float, float]] = []
        self._win_a: _Window | None = None
        self._win_b: _Window | None = None
        self._skip = False
        self._pending: list = []
        self._approached = False

    # ------------------------------------------------------------ helpers
    @property
    def step(self) -> Step | None:
        return self.steps[self.index] if 0 <= self.index < len(self.steps) else None

    def start(self) -> list:
        return self._advance()

    def _advance(self) -> list:
        actions = self._pending
        self._pending = []
        self.index += 1
        self._t0 = None
        self._samples = []
        self._skip = False
        self.progress = 0.0
        self.detail = ""
        self._approached = False
        s = self.step
        if s is None:
            self.finished = True
            self.waiting_for_user = False
            return actions + [("done", None)]
        self.waiting_for_user = s.kind == "prompt"
        if s.kind == "setpoint":
            actions.append(("setpoint", s.point))
            self._win_a = _Window(self.cfg.block_settle_min, self.cfg.block_settle_band)
        elif s.kind == "settle":
            self._win_a = _Window(self.cfg.probe_settle_min, self.cfg.probe_settle_band)
            self._win_b = _Window(self.cfg.probe_settle_min, self.cfg.block_settle_band)
        elif s.kind == "prompt":
            actions.append(("alert", s.text))
        return actions

    def user_continue(self) -> list:
        """The user has done what the prompt asked."""
        if self.step is not None and self.step.kind == "prompt":
            return self._advance()
        return []

    def skip_wait(self):
        """Stop waiting for settling (or cut a stability record short) and go on."""
        self._skip = True

    def abort(self):
        self.aborted = True
        self.finished = True
        self.waiting_for_user = False

    def results(self) -> list[PointResult]:
        return compute_results(self.cfg, self.measurements)

    def remaining_s(self) -> float:
        """Rough lower bound of the time left, for the progress display."""
        c = self.cfg
        tot = 0.0
        for s in self.steps[max(self.index, 0):]:
            tot += {"setpoint": c.block_settle_min * 60, "settle": c.probe_settle_min * 60,
                    "record": s.minutes * 60, "measure": c.average_s}.get(s.kind, 0.0)
        return tot

    # ------------------------------------------------------------- update
    def update(self, t: float, pv: float | None, ref: float | None,
               probe: float | None) -> list:
        s = self.step
        if s is None or self.finished or s.kind == "prompt":
            return []
        if self._t0 is None:
            self._t0 = t
        elapsed = t - self._t0
        if s.kind == "setpoint":
            if not self._approached:
                if self._skip or (pv is not None and abs(pv - s.point) <= self.cfg.approach_c):
                    self._approached = True
                    self._t0 = t
                else:
                    self.detail = ("block " + (f"{pv:.2f}" if pv is not None else "?") +
                                   f" °C, heading for {s.point:g} °C")
                    return []
            if ref is not None:
                self._win_a.add(t, ref)
            self.progress = self._win_a.progress()
            sp = self._win_a.spread()
            self.detail = f"reference spread {sp:.3f} °C" if sp is not None else "no reference"
            if self.progress >= 1.0 or self._skip:
                return self._advance()
            return []
        if s.kind == "settle":
            if ref is not None and probe is not None:
                self._win_a.add(t, probe - ref)
                self._win_b.add(t, ref)
            self.progress = min(self._win_a.progress(), self._win_b.progress())
            sp = self._win_a.spread()
            self.detail = (f"probe - ref spread {sp:.3f} °C" if sp is not None
                           else "waiting for readings")
            if self.progress >= 1.0 or self._skip:
                return self._advance()
            return []
        # record / measure
        if ref is not None and probe is not None:
            self._samples.append((t, ref, probe))
        dur = s.minutes * 60.0 if s.kind == "record" else self.cfg.average_s
        self.progress = min(1.0, elapsed / dur) if dur > 0 else 1.0
        self.detail = f"{len(self._samples)} readings"
        if elapsed >= dur or (self._skip and len(self._samples) >= 2):
            if len(self._samples) < 2:
                self._t0 = t            # no data yet: keep going
                return [("alert", "No readings from the reference or the test probe.")] \
                    if elapsed > dur + 60 else []
            self.measurements.append(_summarise(s.point, s.key, self._samples))
            return self._advance()
        return []

    def overview(self) -> list[tuple[float, str, str]]:
        """(temperature, step text, state) for the step list in the GUI."""
        out = []
        for i, s in enumerate(self.steps):
            state = "done" if i < self.index or self.finished else (
                "now" if i == self.index else "")
            out.append((s.point, s.text, state))
        return out


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def _r(v, nd=4):
    return None if v is None else round(v, nd)


def export_xlsx(path: str, cfg: BlockTestConfig, test: BlockTest, raw: list[tuple],
                started: str, notes: str = "") -> None:
    """Write the results workbook. ``raw`` rows: (time str, elapsed s, pv, sp, ref, probe, step)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    res = test.results()
    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDEBF7")

    def header(ws, row, values):
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=row, column=c, value=v)
            cell.font = bold
            cell.fill = head_fill
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    # --- For budget workbook -------------------------------------------
    ws = wb.active
    ws.title = "For budget workbook"
    ws["A1"] = f"Block characterisation results for the uncertainty budget: {cfg.block_name}"
    ws["A1"].font = Font(bold=True, size=13)
    block_no = "Block 2 (Fast-Cal)" if "fast" in cfg.layout.lower() else "Block 1 (Venus)"
    ws["A2"] = (f"Copy each row's values into the matching row of {block_no} on the "
                "'Inputs' sheet of Dry_block_uncertainty_budgets.xlsx, under the point with "
                "the same temperature. All values in °C. Empty = not measured at that point. "
                "Where a budget point wasn't measured, use the nearest higher point "
                "(or the largest value) to stay on the safe side.")
    ws["A2"].alignment = Alignment(wrap_text=True)
    ws.merge_cells("A2:H2")
    ws.row_dimensions[2].height = 48
    header(ws, 4, ["Quantity", "Unit"] + [f"{r.temperature:g} °C" for r in res] +
           ["Largest", "How it was measured"])
    for i, (label, attr, how) in enumerate(BUDGET_ROWS):
        row = 5 + i
        ws.cell(row=row, column=1, value=label)
        ws.cell(row=row, column=2, value="C")
        vals = [getattr(r, attr) for r in res]
        for j, v in enumerate(vals):
            ws.cell(row=row, column=3 + j, value=_r(v))
        got = [v for v in vals if v is not None]
        ws.cell(row=row, column=3 + len(res), value=_r(max(got)) if got else None)
        ws.cell(row=row, column=4 + len(res), value=how)
    ws.column_dimensions["A"].width = 52
    ws.column_dimensions["B"].width = 6
    for j in range(len(res) + 1):
        ws.column_dimensions[chr(ord("C") + j)].width = 11
    ws.column_dimensions[chr(ord("C") + len(res) + 1)].width = 60

    # --- Summary --------------------------------------------------------
    ws = wb.create_sheet("Summary")
    info = [("Block", cfg.block_name), ("Insert layout", cfg.layout),
            ("Started", started), ("Reference", cfg.reference),
            ("Reference well", cfg.reference_well or "built in / not in a well"),
            ("Test probe", cfg.probe), ("Measuring well", cfg.measuring_well),
            ("Wells", ", ".join(w.label() for w in cfg.wells)),
            ("Stability record", f"{cfg.stability_min:g} min"),
            ("Averaging per reading", f"{cfg.average_s:g} s"),
            ("Probe settling", f"(probe - ref) within ±{cfg.probe_settle_band:g} °C "
                               f"for {cfg.probe_settle_min:g} min"),
            ("Block settling", f"reference within ±{cfg.block_settle_band:g} °C for "
                               f"{cfg.block_settle_min:g} min"),
            ("Completed", "no (aborted)" if test.aborted else
                          ("yes" if test.finished else "no (stopped early)")),
            ("Notes", notes)]
    for i, (k, v) in enumerate(info, 1):
        ws.cell(row=i, column=1, value=k).font = bold
        ws.cell(row=i, column=2, value=v)
    r0 = len(info) + 2
    heights = cfg.heights_mm
    cols = (["Temperature °C", "Stability ±°C (ref)", "Stability ±°C (probe)",
             "Stability SD of probe-ref °C"] +
            [f"Axial {h:g} mm °C" for h in heights] +
            ["Axial largest °C", "Immersion 20 mm °C", "Bottom repeat °C",
             "Well-to-well °C", "Loading °C"])
    header(ws, r0, cols)
    for i, r in enumerate(res, 1):
        vals = ([r.temperature, r.stability_half_range, r.stability_probe_half_range,
                 r.stability_sd] + [r.axial.get(h) for h in heights] +
                [r.axial_max, r.immersion_20mm, r.bottom_repeat, r.well_to_well, r.loading])
        for c, v in enumerate(vals, 1):
            ws.cell(row=r0 + i, column=c, value=_r(v))
    r1 = r0 + len(res) + 2
    names = [w.name for w in cfg.wells]
    ws.cell(row=r1, column=1, value="Probe - reference in each well, °C").font = bold
    header(ws, r1 + 1, ["Temperature °C"] + [f"Well {n}" for n in names])
    for i, r in enumerate(res, 1):
        ws.cell(row=r1 + 1 + i, column=1, value=r.temperature)
        for c, n in enumerate(names, 2):
            ws.cell(row=r1 + 1 + i, column=c, value=_r(r.wells.get(n)))
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 40
    for c in "CDEFGHIJKLMN":
        ws.column_dimensions[c].width = 14

    # --- Measurements ---------------------------------------------------
    ws = wb.create_sheet("Measurements")
    header(ws, 1, ["Temperature °C", "Measurement", "Readings", "Duration s",
                   "Reference mean °C", "Probe mean °C", "Probe - ref °C",
                   "SD of probe - ref °C", "Ref min", "Ref max", "Probe min", "Probe max"])
    for i, m in enumerate(test.measurements, 2):
        vals = [m.point, m.what(), m.n, round(m.t_end - m.t_start, 1), _r(m.ref_mean),
                _r(m.probe_mean), _r(m.diff_mean), _r(m.diff_sd), _r(m.ref_min),
                _r(m.ref_max), _r(m.probe_min), _r(m.probe_max)]
        for c, v in enumerate(vals, 1):
            ws.cell(row=i, column=c, value=v)
    ws.column_dimensions["B"].width = 28

    # --- Raw data -------------------------------------------------------
    ws = wb.create_sheet("Raw data")
    header(ws, 1, ["Time", "Elapsed s", "Block °C", "Setpoint °C", "Reference °C",
                   "Test probe °C", "Step"])
    for row in raw:
        ws.append(list(row))
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["G"].width = 60
    wb.save(path)
