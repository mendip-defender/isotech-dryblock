import struct
import time

import pytest

from isotech_dryblock import simulator
from isotech_dryblock.datalog import CsvLogger
from isotech_dryblock.detect import ProbeConfig, connect, scan
from isotech_dryblock.probes import (FakePT104Serial, PicoPT104Serial, ProbeError,
                                     parse_pt104_frames, pick_calibration, prt_resistance,
                                     prt_temperature)
from isotech_dryblock.protocol import EurothermModbus


@pytest.fixture(autouse=True)
def fresh_sim():
    simulator._models.clear()
    simulator._indicators.clear()
    simulator.set_sim_speed(1000.0)
    yield
    simulator._models.clear()
    simulator._indicators.clear()


def test_prt_round_trip_and_reference_points():
    assert prt_resistance(0) == pytest.approx(100.0)
    assert prt_resistance(100) == pytest.approx(138.5055, abs=1e-4)
    for t in (-50, -10.5, 0, 0.01, 25, 100, 231.928, 419.527):
        assert prt_temperature(prt_resistance(t)) == pytest.approx(t, abs=1e-6)
        assert prt_temperature(prt_resistance(t, 1000), 1000) == pytest.approx(t, abs=1e-6)


def test_master_probe_on_address_2_same_port():
    d = connect("SIM-VENUS", ProbeConfig("modbus", 9600, 8, "N", 1))
    block = d.read_pv()
    master = EurothermModbus(d.ser, 2).read_pv()
    assert abs(master - block) < 0.5
    # controller and indicator really are different devices
    with pytest.raises(Exception):
        EurothermModbus(d.ser, 2).write_sp(50.0)


def test_scan_reports_master_probe():
    found = scan(include_sim=True, ports=["SIM-VENUS"])
    assert found[0].info.extra.get("master_address") == 2
    assert "master probe" in found[0].summary()


def test_pt104_frame_parser_resyncs():
    frame = bytes([0b0110]) + struct.pack(">I", 0x30000000)   # ch 1 (0-based), meas 2
    buf = bytearray(b"\xff\xaa\x55\x68\x10" + frame + b"\x99" + frame)
    out = parse_pt104_frames(buf)
    assert out == [(1, 2, 0x30000000), (1, 2, 0x30000000)]
    assert not buf


def test_pt104_calibration_byte_order():
    v = int(400.0 * 1e6)
    assert pick_calibration(struct.pack(">I", v)) == v
    assert pick_calibration(struct.pack("<I", v)) == v
    with pytest.raises(ProbeError):
        pick_calibration(b"\x00\x00\x00\x00")


@pytest.mark.parametrize("big", [True, False])
def test_pt104_end_to_end_against_fake_serial(big):
    temps = {1: 23.456, 2: -12.0}
    fake = FakePT104Serial(lambda ch: temps[ch], big_endian_cal=big)
    src = PicoPT104Serial("COMX", {1: "PT100", 2: "PT100"}, ser=fake)
    src.open()
    vals = {}
    end = time.monotonic() + 5
    while time.monotonic() < end and (None in vals.values() or len(vals) < 2):
        vals = src.read()
        time.sleep(0.1)
    names = src.channels()
    assert vals[names[0]] == pytest.approx(23.456, abs=1e-3)
    assert vals[names[1]] == pytest.approx(-12.0, abs=1e-3)


def test_pt104_unpowered_port_reports_clearly():
    fake = FakePT104Serial(lambda ch: 20.0)
    src = PicoPT104Serial("COMX", {1: "PT100"}, ser=fake)
    fake.rts = False
    src.ser = fake
    # simulate an adapter that cannot raise RTS
    type(fake).rts = property(lambda self: False, lambda self, v: None)
    try:
        with pytest.raises(ProbeError, match="No PT-104"):
            src.open()
    finally:
        del type(fake).rts


def test_csv_extra_columns(tmp_path):
    log = CsvLogger(str(tmp_path), "x", ["Master probe", "TC-08 A1 ch1 (K)"])
    log.write(time.time(), 50.0, 50.0, 50.0, 10.0, True, "", "", [50.03, None])
    log.close()
    lines = open(log.path, encoding="utf-8").read().splitlines()
    assert lines[0].endswith("Master_probe_degC,Master_probe_minus_block_degC,"
                             "TC_08_A1_ch1_K_degC,TC_08_A1_ch1_K_minus_block_degC")
    assert lines[1].endswith("50.030,0.030,,")
