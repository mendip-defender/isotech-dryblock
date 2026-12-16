"""Calibration worksheet (Set Point / Applied / Measured / Deviation) and channel names."""


import pytest

from isotech_dryblock.probes import PicoTC08, SimulatedTC08, simulated_pt104
from isotech_dryblock.worksheet import BLOCK, TYPED, Worksheet, capture, export_xlsx

NAN = float("nan")


def series(n, value, noise=0.0):
    return [value + (noise if i % 2 else -noise) for i in range(n)]


def test_capture_averages_the_last_window_only():
    ts = [float(i) for i in range(200)]
    master = [50.0] * 100 + series(100, 100.2, 0.01)
    dut = [49.0] * 100 + series(100, 99.33, 0.02)
    dut[150] = NAN                                   # a dropped reading is ignored
    sps = [50.0] * 100 + [100.0] * 100
    cap = capture(ts[-1], 60, ts, {"Master probe": master, "DUT 1": dut}, sps)
    assert cap.setpoint == pytest.approx(100.0)
    assert cap.values["Master probe"] == pytest.approx(100.2, abs=1e-3)
    assert cap.values["DUT 1"] == pytest.approx(99.33, abs=1e-3)
    assert cap.seconds == pytest.approx(60, abs=1)


def test_rows_match_certificate_layout():
    ws = Worksheet()
    for sp, applied, measured in [(0, 0.0, 0.99), (100, 100.0, 99.13), (200, 200.2, 199.22)]:
        cap = capture(1.0, 10, [0.0, 1.0], {"Master probe": [applied] * 2,
                                            "DUT 1": [measured] * 2}, [sp, sp])
        ws.add(cap)
    rows = ws.rows("Master probe", "DUT 1")
    assert [r.n for r in rows] == [1, 2, 3]
    assert [round(r.deviation, 2) for r in rows] == [0.99, -0.87, -0.98]   # Measured - Applied


def test_typed_thermometer():
    ws = Worksheet()
    ws.add(capture(1.0, 10, [0.0, 1.0], {BLOCK: [50.0, 50.0]}, [50, 50]))
    key = ws.add_typed("Dial 123")
    assert key == TYPED + "Dial 123"
    with pytest.raises(ValueError):
        ws.add_typed("Dial 123")
    ws.set_typed(0, key, 51.0)
    r = ws.rows(BLOCK, key)[0]
    assert r.deviation == pytest.approx(1.0)
    assert ws.measured_names()[-1] == key


def test_export(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    ws = Worksheet()
    ws.add(capture(1.0, 10, [0.0, 1.0], {"Master probe": [100.0] * 2, "DUT 1": [99.13] * 2,
                                        BLOCK: [99.9] * 2}, [100, 100]))
    path = str(tmp_path / "w.xlsx")
    export_xlsx(path, ws, "Master probe", ["DUT 1"], "Venus")
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["DUT 1", "All readings"]
    sh = wb["DUT 1"]
    assert [sh.cell(row=4, column=c).value for c in range(2, 6)] == \
        ["Set Points (°C)", "Applied (°C)", "Measured (°C)", "Deviation (°C)"]
    assert sh.cell(row=5, column=5).value == pytest.approx(-0.87)


def test_custom_channel_names():
    tc = PicoTC08({1: "K", 2: "T"})
    tc.label = "TC-08 A1"
    tc.names = {2: "DUT 1"}
    assert tc.channels() == ["TC-08 A1 ch1 (K)", "DUT 1"]
    sim = SimulatedTC08()
    sim.names = {1: "Ref TC"}
    assert sim.channels()[0] == "Ref TC" and "Ref TC" in sim.read()
    pt = simulated_pt104(modes={1: "PT100", 2: "PT100"})
    pt.names = {1: "  ", 2: "PRT 42"}            # blank = keep the default
    assert pt.channels() == ["PT-104 SIM ch1 (PT100)", "PRT 42"]
