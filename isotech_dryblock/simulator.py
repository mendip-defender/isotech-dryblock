"""Hardware-free simulator.

``SimulatedSerial`` behaves like a pyserial port with a Eurotherm-controlled
dry block on the other end. It answers real Modbus RTU / EI-Bisynch frames, so
the app exercises exactly the same driver code as with real hardware.

Port names starting with ``SIM`` are routed here by ``detect.open_port``:
  SIM-FASTCAL  -> Modbus RTU, 9600 8N1, address 1
  SIM-VENUS    -> Modbus RTU, 9600 8N1, address 1
  SIM-BISYNCH  -> EI-Bisynch, 9600 7E1, address 1
"""

from __future__ import annotations

import random
import struct
import threading
import time

from .protocol import (ACK, ENQ, EOT, ETX, FLOAT_BASE, NAK, STX, REG_DECIMALS,
                       REG_IDENT, REG_OUTPUT, REG_PV, REG_SP_HIGH, REG_SP_LOW,
                       REG_SP_RATE, REG_TARGET_SP, REG_WORKING_SP, bisynch_bcc,
                       check_crc, with_crc)


class ThermalModel:
    """Second-order block response with rate limit, overshoot and noise."""

    def __init__(self, start=20.0, sp=20.0, lo=-35.0, hi=650.0, speed=1.0,
                 max_rate=12.0, settle_s=150.0, noise=0.004, ident=0x2132):
        self.t = start
        self.v = 0.0           # degC / s
        self.sp = sp
        self.wsp = sp
        self.sp_lo, self.sp_hi = lo, hi
        self.sp_rate = 0.0     # degC/min, 0 = off
        self.speed = speed
        self.max_rate = max_rate / 60.0
        self.wn = 4.0 / settle_s
        self.zeta = 0.65
        self.noise = noise
        self.ident = ident
        self.decimals = 2
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def step(self):
        with self._lock:
            now = time.monotonic()
            dt_total = (now - self._last) * self.speed
            self._last = now
            while dt_total > 0:
                dt = min(dt_total, 0.5)
                dt_total -= dt
                if self.sp_rate > 0:
                    d = self.sp - self.wsp
                    lim = self.sp_rate / 60.0 * dt
                    self.wsp += max(-lim, min(lim, d))
                else:
                    self.wsp = self.sp
                a = self.wn ** 2 * (self.wsp - self.t) - 2 * self.zeta * self.wn * self.v
                self.v += a * dt
                self.v = max(-self.max_rate, min(self.max_rate, self.v))
                self.t += self.v * dt

    @property
    def pv(self) -> float:
        self.step()
        return self.t + random.gauss(0.0, self.noise)

    @property
    def output(self) -> float:
        self.step()
        hold = (self.t - 20.0) / 6.0
        return max(-100.0, min(100.0, hold + self.v / self.max_rate * 80.0))

    def set_sp(self, value: float) -> bool:
        if not (self.sp_lo <= value <= self.sp_hi):
            return False
        self.step()
        self.sp = value
        return True

    def get(self, param: int) -> float | None:
        return {
            REG_PV: lambda: self.pv,
            REG_TARGET_SP: lambda: self.sp,
            REG_WORKING_SP: lambda: (self.step(), self.wsp)[1],
            REG_OUTPUT: lambda: self.output,
            REG_SP_RATE: lambda: self.sp_rate,
            REG_SP_HIGH: lambda: self.sp_hi,
            REG_SP_LOW: lambda: self.sp_lo,
            REG_IDENT: lambda: self.ident,
            REG_DECIMALS: lambda: self.decimals,
        }.get(param, lambda: None)()


class IndicatorModel:
    """The 'Site' indicator on address 2: a master probe that follows the block
    with a short lag and a small offset."""

    def __init__(self, block: ThermalModel, offset=0.035, tau_s=25.0, noise=0.002):
        self.block, self.offset, self.tau, self.noise = block, offset, tau_s, noise
        self.decimals = 3
        self.v = block.t + offset
        self._last = time.monotonic()

    def temperature(self) -> float:
        self.block.step()
        now = time.monotonic()
        dt = (now - self._last) * self.block.speed
        self._last = now
        k = 1.0 - pow(2.718281828, -dt / self.tau) if dt > 0 else 0.0
        self.v += (self.block.t + self.offset - self.v) * k
        return self.v + random.gauss(0.0, self.noise)

    def get(self, param: int):
        if param == REG_PV:
            return self.temperature()
        if param == REG_IDENT:
            return 0x2132
        if param == REG_DECIMALS:
            return self.decimals
        return None

    def set_sp(self, value: float) -> bool:
        return False


SIM_PROFILES = {
    "SIM-FASTCAL": dict(protocol="modbus", baud=9600, parity="N", bytesize=8,
                        model=dict(lo=-35.0, hi=140.0, max_rate=8.0, ident=0x2132)),
    "SIM-VENUS": dict(protocol="modbus", baud=9600, parity="N", bytesize=8,
                      model=dict(lo=35.0, hi=650.0, max_rate=15.0, ident=0x2216)),
    "SIM-BISYNCH": dict(protocol="bisynch", baud=9600, parity="E", bytesize=7,
                        model=dict(lo=35.0, hi=650.0, max_rate=15.0, ident=0x2132)),
}

_models: dict[str, ThermalModel] = {}
_indicators: dict[str, IndicatorModel] = {}


def sim_model(name: str) -> ThermalModel:
    """The thermal model behind a simulated port (created on first use)."""
    if name not in _models:
        _models[name] = ThermalModel(speed=_speed, **SIM_PROFILES[name]["model"])
    return _models[name]


def sim_master(name: str) -> IndicatorModel:
    if name not in _indicators:
        _indicators[name] = IndicatorModel(sim_model(name))
    return _indicators[name]
_speed = 1.0


def set_sim_speed(speed: float) -> None:
    global _speed
    _speed = speed
    for m in _models.values():
        m.step()
        m.speed = speed


def sim_port_names() -> list[str]:
    return list(SIM_PROFILES)


class SimulatedSerial:
    """Minimal pyserial stand-in."""

    def __init__(self, name, baudrate=9600, bytesize=8, parity="N", stopbits=1,
                 timeout=0.5, address=1):
        prof = SIM_PROFILES[name]
        self.port = name
        self.timeout = timeout
        self.address = prof.get("address", 1)   # the instrument's own address
        self.protocol = prof["protocol"]
        self.matched = (baudrate == prof["baud"] and parity == prof["parity"]
                        and bytesize == prof["bytesize"])
        self.model = sim_model(name)
        # Venus/FastCal "Site" models: indicator (master probe) on address 2
        self.extra = {2: sim_master(name)} if prof.get("indicator", True) else {}
        self._out = bytearray()
        self.is_open = True

    # pyserial API ---------------------------------------------------------
    def reset_input_buffer(self):
        self._out.clear()

    def close(self):
        self.is_open = False

    def read(self, n=1) -> bytes:
        if not self._out:
            time.sleep(min(self.timeout, 0.05))
            return b""
        data = bytes(self._out[:n])
        del self._out[:n]
        return data

    def write(self, data: bytes) -> int:
        time.sleep(0.005)
        if not self.matched:
            # wrong baud/parity: real hardware would see garbage and stay silent
            return len(data)
        if self.protocol == "modbus":
            self._out += self._modbus(bytes(data))
        else:
            self._out += self._bisynch(bytes(data))
        return len(data)

    # Modbus slave -----------------------------------------------------------
    def _modbus(self, f: bytes) -> bytes:
        if len(f) >= 4 and f[0] != self.address and f[0] in self.extra:
            saved = self.address, self.model
            self.address, self.model = f[0], self.extra[f[0]]
            try:
                return self._modbus(f)
            finally:
                self.address, self.model = saved
        if len(f) < 4 or not check_crc(f) or f[0] != self.address:
            return b""
        func = f[1]

        def exc(code):
            return with_crc(bytes([self.address, func | 0x80, code]))

        if func == 3:
            start, count = struct.unpack(">HH", f[2:6])
            words = []
            if start >= FLOAT_BASE:
                off = start - FLOAT_BASE
                if off % 2 or count % 2:
                    return exc(2)
                for i in range(count // 2):
                    v = self.model.get(off // 2 + i)
                    if v is None:
                        return exc(2)
                    words += struct.unpack(">HH", struct.pack(">f", float(v)))
            else:
                for i in range(count):
                    p = start + i
                    v = self.model.get(p)
                    if v is None:
                        return exc(2)
                    if p in (REG_IDENT, REG_DECIMALS):
                        words.append(int(v) & 0xFFFF)
                    else:
                        words.append(int(round(v * 10 ** self.model.decimals)) & 0xFFFF)
            data = b"".join(struct.pack(">H", w) for w in words)
            return with_crc(bytes([self.address, 3, len(data)]) + data)
        if func == 6:
            reg, raw = struct.unpack(">HH", f[2:6])
            if raw & 0x8000:
                raw -= 0x10000
            if not self._write(reg, raw / 10 ** self.model.decimals):
                return exc(3)
            return f
        if func == 16:
            start, count, _bc = struct.unpack(">HHB", f[2:7])
            words = struct.unpack(f">{count}H", f[7:7 + 2 * count])
            if start < FLOAT_BASE or count != 2:
                return exc(2)
            val = struct.unpack(">f", struct.pack(">HH", *words))[0]
            if not self._write((start - FLOAT_BASE) // 2, val):
                return exc(3)
            return with_crc(f[:6])
        return exc(1)

    def _write(self, param: int, value: float) -> bool:
        if param == REG_TARGET_SP:
            return self.model.set_sp(value)
        if param == REG_SP_RATE:
            self.model.sp_rate = max(0.0, value)
            return True
        return False

    # EI-Bisynch slave -------------------------------------------------------
    def _bisynch(self, f: bytes) -> bytes:
        if not f.startswith(EOT) or len(f) < 7:
            return b""
        addr = f[1:5].decode("ascii", "replace")
        if addr != f"{self.address // 10}" * 2 + f"{self.address % 10}" * 2:
            for a, ind in self.extra.items():
                if addr == f"{a // 10}" * 2 + f"{a % 10}" * 2 and f.endswith(ENQ) \
                        and f[5:7] == b"PV":
                    body = b"PV" + f"{ind.temperature():.3f}".encode() + ETX
                    return STX + body + bytes([bisynch_bcc(body)])
            return b""
        if f.endswith(ENQ):
            mn = f[5:7].decode()
            m = self.model
            vals = {"PV": m.pv, "SL": m.sp, "OP": m.output}
            if mn == "II":
                text = f">{m.ident:04X}"
            elif mn in vals:
                text = f"{vals[mn]:.2f}"
            else:
                return EOT
            body = mn.encode() + text.encode() + ETX
            return STX + body + bytes([bisynch_bcc(body)])
        if f[5:6] == STX:
            body = f[6:-1]
            if bisynch_bcc(body) != f[-1]:
                return NAK
            mn, val = body[:2].decode(), body[2:-1].decode()
            if mn == "SL":
                try:
                    return ACK if self.model.set_sp(float(val)) else NAK
                except ValueError:
                    return NAK
            return NAK
        return b""

