import struct

import pytest

from isotech_dryblock import simulator
from isotech_dryblock.detect import ProbeConfig, connect, probe_port, scan
from isotech_dryblock.program import Program, ProgramRunner, Step
from isotech_dryblock.protocol import (EurothermModbus, ProtocolError, bisynch_bcc,
                                       crc16_modbus, with_crc)
from isotech_dryblock.stability import StabilityConfig, StabilityMonitor


def test_crc_known_vector():
    # Standard Modbus example: 01 03 00 00 00 0A -> CRC C5 CD
    assert with_crc(bytes.fromhex("01030000000A"))[-2:] == bytes.fromhex("C5CD")
    assert crc16_modbus(b"") == 0xFFFF


def test_bisynch_bcc():
    assert bisynch_bcc(b"PV" + b"\x03") == ord("P") ^ ord("V") ^ 3


@pytest.fixture(autouse=True)
def fresh_sim():
    simulator._models.clear()
    simulator.set_sim_speed(1000.0)
    yield
    simulator._models.clear()


def test_modbus_read_write_float():
    d = connect("SIM-VENUS", ProbeConfig("modbus", 9600, 8, "N", 1))
    assert isinstance(d, EurothermModbus)
    assert 15 < d.read_pv() < 25
    d.write_sp(100.0)
    assert d.read_sp() == pytest.approx(100.0)
    assert d.use_float is True
    info = d.read_info()
    assert info.ident == "2216"
    assert info.sp_high == pytest.approx(650.0)


def test_modbus_integer_fallback():
    d = connect("SIM-VENUS", ProbeConfig("modbus", 9600, 8, "N", 1))
    d.use_float = False
    d.write_sp(123.45)
    assert d.read_sp() == pytest.approx(123.45)
    assert d.decimals == 2


def test_modbus_out_of_range_setpoint_raises():
    d = connect("SIM-VENUS", ProbeConfig("modbus", 9600, 8, "N", 1))
    with pytest.raises(ProtocolError, match="exception 3"):
        d.write_sp(2000.0)


def test_wrong_address_times_out():
    d = connect("SIM-VENUS", ProbeConfig("modbus", 9600, 8, "N", 5), timeout=0.05)
    with pytest.raises(ProtocolError, match="timeout"):
        d.read_pv()


def test_bisynch_driver():
    d = connect("SIM-BISYNCH", ProbeConfig("bisynch", 9600, 7, "E", 1))
    d.write_sp(200.0)
    assert d.read_sp() == pytest.approx(200.0)
    assert d.read_info().ident == ">2132"


def test_detection_finds_each_sim_with_right_protocol():
    found = {f.port: f for f in scan(include_sim=True, ports=list(simulator.SIM_PROFILES))}
    assert set(found) == set(simulator.SIM_PROFILES)
    assert found["SIM-VENUS"].probe.protocol == "modbus"
    assert found["SIM-BISYNCH"].probe.protocol == "bisynch"
    assert found["SIM-BISYNCH"].probe.parity == "E"


def test_probe_rejects_silent_port():
    simulator.SIM_PROFILES["SIM-DEAD"] = dict(protocol="modbus", baud=1200, parity="N",
                                              bytesize=8, model={})
    try:
        assert probe_port("SIM-DEAD", timeout=0.02) is None
    finally:
        del simulator.SIM_PROFILES["SIM-DEAD"]


def test_thermal_model_reaches_setpoint():
    m = simulator.ThermalModel(start=20, sp=20, speed=1, noise=0)
    m.sp = 100
    for _ in range(2000):        # 1000 s of simulated time
        m._last -= 0.5
        m.step()
    assert abs(m.t - 100) < 0.01


# --- stability --------------------------------------------------------------
def feed(mon, values, sp, dt=1.0, t0=0.0):
    st = None
    for i, v in enumerate(values):
        st = mon.update(t0 + i * dt, v, sp)
    return st


def test_stability_setpoint_mode():
    mon = StabilityMonitor(StabilityConfig(band=0.05, window_min=1.0, mode="setpoint"))
    st = feed(mon, [50.04] * 60, 50.0)
    assert not st.stable                     # 59 s only
    st = mon.update(60.0, 50.03, 50.0)
    assert st.stable and st.just_became_stable
    st = mon.update(61.0, 50.10, 50.0)       # excursion resets
    assert not st.stable and not st.in_band


def test_stability_resets_on_setpoint_change():
    mon = StabilityMonitor(StabilityConfig(0.05, 1.0, "setpoint"))
    feed(mon, [50.0] * 70, 50.0)
    assert mon.stable
    st = mon.update(71, 50.0, 60.0)
    assert not st.stable


def test_stability_spread_mode_ignores_offset():
    mon = StabilityMonitor(StabilityConfig(0.05, 1.0, "spread"))
    vals = [49.80 + (0.04 if i % 2 else 0.0) for i in range(62)]
    st = feed(mon, vals, 50.0)
    assert st.stable
    mon2 = StabilityMonitor(StabilityConfig(0.05, 1.0, "spread"))
    st = feed(mon2, [49.0 + i * 0.01 for i in range(120)], 50.0)   # still drifting
    assert not st.stable


# --- program ------------------------------------------------------------------
def run_program(steps, sim_values):
    r = ProgramRunner()
    mon = StabilityMonitor(StabilityConfig(0.05, 1.0, "setpoint"))
    sp = None
    log = []
    for a in r.start(Program("t", steps), 0):
        if a.kind == "set_sp":
            sp = a.value
        log.append(a)
    t = 0
    while r.state not in (r.DONE, r.IDLE) and t < 100000:
        t += 1
        pv = sim_values(t, sp)
        st = mon.update(t, pv, sp)
        for a in r.update(t, pv, sp, st, 0.05):
            if a.kind == "set_sp":
                sp = a.value
            log.append((t, a))
    return r, log, t


def test_program_dwell_after_stable():
    # block reaches each setpoint after 100 s
    started = {}

    def block(t, sp):
        started.setdefault(sp, t)
        return sp if t - started[sp] >= 100 else sp - 5
    r, log, t = run_program([Step(0, 2, "stable"), Step(50, 2, "stable")], block)
    assert r.state == r.DONE
    # each step: ~100 s approach + 60 s stability window + 120 s dwell
    assert 540 <= t <= 580
    notes = [a.text for _, a in log[2:] if hasattr(a, "kind") and a.kind == "notify"]
    assert any("dwell 2 min started" in n for n in notes)
    assert "complete" in notes[-1]


def test_program_immediate_and_pause():
    r = ProgramRunner()
    mon = StabilityMonitor()
    r.start(Program("t", [Step(10, 1, "immediate")]), 0)
    st = mon.update(1, 0, 10)
    r.update(1, 0, 10, st, 0.05)
    assert r.state == r.DWELL
    r.pause(31)
    assert r.dwell_remaining(500) == pytest.approx(30)
    r.resume(500)
    r.update(529, 0, 10, st, 0.05)
    assert r.state == r.DWELL
    r.update(531, 0, 10, st, 0.05)
    assert r.state == r.DONE


def test_program_json_roundtrip():
    p = Program("x", [Step(0, 20), Step(50, 20, "in_band", "hi")], end_setpoint=20)
    q = Program.from_json(p.to_json())
    assert q == p


def test_float_encoding_matches_eurotherm_word_order():
    words = struct.unpack(">HH", struct.pack(">f", 100.0))
    assert words == (0x42C8, 0x0000)
