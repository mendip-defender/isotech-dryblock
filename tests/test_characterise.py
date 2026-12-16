"""Guided cg-13 block test: run the engine against a made-up block."""

import math
import os
import random

import pytest

from isotech_dryblock.characterise import (BUDGET_ROWS, LAYOUTS, BlockTest, PointPlan,
                                           BlockTestConfig, build_steps, default_layout,
                                           default_points, export_xlsx)

VENUS = "Venus (6-hole insert)"


def make_cfg(**kw):
    base = dict(block_name="Venus", layout=VENUS, wells=LAYOUTS[VENUS],
                measuring_well="A", reference_well="F", reference="Master probe",
                probe="TC ch1",
                points=[PointPlan(50.0), PointPlan(100.0, wells=False, loading=False)],
                stability_min=2, block_settle_min=1, probe_settle_min=0.5, average_s=20)
    base.update(kw)
    return BlockTestConfig(**base)


class FakeBlock:
    """Block whose temperature depends on where the test probe is."""
    AXIAL = {0: 0.0, 20: -0.03, 40: -0.10}             # degC, relative to bottom
    WELL = {"A": 0.0, "B": 0.01, "C": -0.02, "D": 0.015, "E": 0.005}
    PROBE_OFFSET = 0.4                                  # probe error, cancels out
    LOAD = -0.05                                        # loaded wells pull probe down

    def __init__(self):
        self.sp = 20.0
        self.t_block = 20.0
        self.height = 0
        self.well = "A"
        self.loaded = False

    def tick(self):
        self.t_block += max(-2.0, min(2.0, self.sp - self.t_block))
        wobble = 0.01 * math.sin(len(str(self.t_block)))  # small, slow-ish
        ref = self.t_block + wobble
        probe = (self.t_block + wobble + self.PROBE_OFFSET + self.AXIAL[self.height]
                 + self.WELL[self.well] + (self.LOAD if self.loaded else 0.0)
                 + random.gauss(0, 0.001))
        return self.t_block, ref, probe


def run(cfg, block):
    test = BlockTest(cfg)
    acts = test.start()
    t = 0.0
    alerts = []
    for _ in range(200000):
        for kind, val in acts:
            if kind == "setpoint":
                block.sp = val
            elif kind == "alert":
                alerts.append(val)
        if test.finished:
            break
        if test.waiting_for_user:
            text = test.step.text
            if "lift the test probe" in text:
                block.height = int(text.split("lift the test probe ")[1].split(" mm")[0])
            elif "back to the bottom" in text:
                block.height = 0
            elif "move the test probe to well" in text:
                block.well = text.split("well ")[1][0]
            elif "put the test probe back in well" in text:
                block.well = "A"
            elif "fill every other well" in text:
                block.loaded = True
            elif "take the extra probes out" in text:
                block.loaded = False
            acts = test.user_continue()
            continue
        pv, ref, probe = block.tick()
        acts = test.update(t, pv, ref, probe)
        t += 1.0
    assert test.finished and not test.aborted
    return test, alerts


def test_full_run_recovers_the_block_properties():
    random.seed(1)
    cfg = make_cfg()
    test, alerts = run(cfg, FakeBlock())
    res = test.results()
    assert [r.temperature for r in res] == [50.0, 100.0]
    r = res[0]
    assert r.axial[20.0] == pytest.approx(-0.03, abs=0.003)
    assert r.axial[40.0] == pytest.approx(-0.10, abs=0.003)
    assert r.axial_max == pytest.approx(0.10, abs=0.003)
    assert r.immersion_20mm == pytest.approx(0.03, abs=0.003)
    # wells A..E (F holds the reference): range 0.01 - (-0.02) ... 0.015 - (-0.02) = 0.035
    assert set(r.wells) == {"A", "B", "C", "D", "E"}
    assert r.well_to_well == pytest.approx(0.035, abs=0.003)
    assert r.loading == pytest.approx(0.05, abs=0.003)
    assert r.stability_half_range is not None and r.stability_half_range < 0.02
    # second point: no wells / loading asked for
    assert res[1].well_to_well is None and res[1].loading is None
    assert res[1].axial_max == pytest.approx(0.10, abs=0.003)
    assert any("Put the test probe" in a for a in alerts)


def test_steps_skip_reference_well_and_honour_switches():
    cfg = make_cfg(points=[PointPlan(0.0, stability=False, axial=False, wells=True,
                                     loading=False)])
    steps = build_steps(cfg)
    kinds = [s.kind for s in steps]
    assert "record" not in kinds
    texts = " ".join(s.text for s in steps)
    assert "well F" not in texts.replace("well F throughout", "")
    assert "lift" not in texts


def test_config_checks():
    assert make_cfg().check() == []
    assert make_cfg(probe="Master probe").check()          # same as reference
    assert make_cfg(reference_well="A").check()            # shares the measuring well
    assert make_cfg(points=[]).check()


def test_defaults_for_jacks_blocks():
    assert default_points(VENUS) == [-20, -10, 0, 50, 100]
    assert default_points("FastCal (standard insert)") == [50, 100, 200, 300, 400, 500]
    assert default_layout("FastCal (assumed)") == "FastCal (standard insert)"
    assert len(LAYOUTS[VENUS]) == 6 and all(w.depth_mm == 157 for w in LAYOUTS[VENUS])


def test_skip_wait_and_abort():
    cfg = make_cfg(points=[PointPlan(50.0, axial=False, wells=False, loading=False)],
                   stability_min=60)
    test = BlockTest(cfg)
    test.start()
    test.user_continue()                     # probe inserted
    test.skip_wait()                         # don't wait for the setpoint
    for t in range(5):
        test.update(float(t), 20.0, 20.0, 20.1)
    assert test.step.kind in ("settle", "record")
    test.abort()
    assert test.finished and test.aborted
    assert test.update(10.0, 20.0, 20.0, 20.0) == []


def test_export_workbook(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    random.seed(2)
    cfg = make_cfg()
    test, _ = run(cfg, FakeBlock())
    raw = [("2026-12-16 10:00:00", 0, 50.0, 50.0, 50.0, 50.4, "x")]
    path = os.path.join(tmp_path, "out.xlsx")
    export_xlsx(path, cfg, test, raw, "2026-12-16 10:00")
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["For budget workbook", "Summary", "Measurements", "Raw data"]
    ws = wb["For budget workbook"]
    labels = [ws.cell(row=5 + i, column=1).value for i in range(len(BUDGET_ROWS))]
    assert labels == [b[0] for b in BUDGET_ROWS]
    assert ws.cell(row=4, column=3).value == "50 °C"
    axial_row = 5 + [b[1] for b in BUDGET_ROWS].index("axial_max")
    assert ws.cell(row=axial_row, column=3).value == pytest.approx(0.10, abs=0.003)
