"""Extra temperature sources: Pico TC-08 (USB) and the original RS232 Pico PT-104.

Every source is polled in its own thread by the GUI. ``read()`` returns the
latest value of each channel in degC (None while not available). Channel names
are unique across the app, e.g. "TC-08 A1234/56 ch3" or "PT-104 COM7 ch1".

Hardware notes (see README section "Probe loggers" for what is unconfirmed):

* TC-08: uses Pico's official driver, usbtc08.dll (install "PicoSDK" or
  PicoLog 6 on the PC). Called through ctypes, so no extra Python package.
* PT-104 (old RS232 model): spoken to directly over the COM port, using the
  protocol in the PT-104 User's Guide (2400 8N1, powered from RTS/DTR,
  5-byte readings streamed continuously). No DLL needed.
"""

from __future__ import annotations

import math
import os
import random
import struct
import sys
import time

# ---------------------------------------------------------------------------
# Platinum resistance -> temperature (IEC 60751 Callendar-Van Dusen)
# ---------------------------------------------------------------------------
CVD_A, CVD_B, CVD_C = 3.9083e-3, -5.775e-7, -4.183e-12


def prt_resistance(t: float, r0: float = 100.0) -> float:
    c = CVD_C if t < 0 else 0.0
    return r0 * (1 + CVD_A * t + CVD_B * t * t + c * (t - 100.0) * t ** 3)


def prt_temperature(r: float, r0: float = 100.0) -> float:
    """Inverse Callendar-Van Dusen. Exact above 0 degC, Newton iteration below."""
    ratio = r / r0
    t = (-CVD_A + math.sqrt(CVD_A ** 2 - 4 * CVD_B * (1 - ratio))) / (2 * CVD_B)
    if t >= 0:
        return t
    for _ in range(20):
        f = prt_resistance(t, r0) - r
        h = 1e-4
        d = (prt_resistance(t + h, r0) - prt_resistance(t - h, r0)) / (2 * h)
        step = f / d
        t -= step
        if abs(step) < 1e-9:
            break
    return t


class ProbeError(Exception):
    pass


class ProbeSource:
    kind = "probe"
    interval_s = 1.0

    def __init__(self):
        self.label = self.kind
        self.names: dict[int, str] = {}     # user's own channel names, e.g. {1: "DUT 1"}

    def custom(self, ch: int, default: str) -> str:
        """Channel ``ch``'s name: the user's own if they gave one, else ``default``."""
        n = (self.names.get(ch) or "").strip()
        return n or default

    def open(self) -> None: ...

    def channels(self) -> list[str]:
        raise NotImplementedError

    def read(self) -> dict[str, float | None]:
        raise NotImplementedError

    def close(self) -> None: ...

    def describe(self) -> str:
        return self.label


# ---------------------------------------------------------------------------
# Pico TC-08 (USB thermocouple logger) via usbtc08.dll
# ---------------------------------------------------------------------------
TC_TYPES = ["K", "J", "T", "N", "E", "R", "S", "B"]
_tc08_dll = None


def load_tc08_dll():
    global _tc08_dll
    if _tc08_dll is not None:
        return _tc08_dll
    import ctypes
    import ctypes.util
    names = ["usbtc08.dll"] if sys.platform == "win32" else ["libusbtc08.so", "libusbtc08.dylib"]
    dirs = ["", r"C:\Program Files\Pico Technology\SDK\lib",
            r"C:\Program Files\Pico Technology\PicoLog 6",
            r"C:\Program Files (x86)\Pico Technology\SDK\lib",
            "/opt/picoscope/lib"]
    errs = []
    for d in dirs:
        for n in names:
            path = os.path.join(d, n) if d else (ctypes.util.find_library(n.split(".")[0]) or n)
            try:
                if sys.platform == "win32" and d and os.path.isdir(d):
                    os.add_dll_directory(d)
                lib = ctypes.WinDLL(path) if sys.platform == "win32" else ctypes.CDLL(path)
                _tc08_dll = lib
                return lib
            except OSError as e:
                errs.append(f"{path}: {e}")
    raise ProbeError("Pico TC-08 driver (usbtc08.dll) not found. Install the PicoSDK "
                     "(64-bit) from picotech.com/downloads, then try again.")


class PicoTC08(ProbeSource):
    """One TC-08. ``types`` maps channel 1..8 to a thermocouple letter ('K', ...)."""

    kind = "Pico TC-08"
    interval_s = 1.0

    def __init__(self, types: dict[int, str], sixty_hz: bool = False):
        super().__init__()
        self.types = {ch: t for ch, t in types.items() if t in TC_TYPES}
        self.sixty_hz = sixty_hz
        self.handle = 0
        self.serial = ""
        self.lib = None

    def open(self):
        import ctypes
        self.lib = load_tc08_dll()
        h = self.lib.usb_tc08_open_unit()
        if h <= 0:
            raise ProbeError("No Pico TC-08 found (is it plugged in, and closed in PicoLog?)"
                             if h == 0 else "TC-08 failed to open")
        self.handle = h
        buf = ctypes.create_string_buffer(256)
        if self.lib.usb_tc08_get_unit_info2(h, buf, 256, 4):   # 4 = batch and serial
            self.serial = buf.value.decode(errors="replace").strip()
        self.lib.usb_tc08_set_mains(h, 1 if self.sixty_hz else 0)
        self.lib.usb_tc08_set_channel(h, 0, ord(" "))          # cold junction
        for ch in range(1, 9):
            t = self.types.get(ch)
            if not self.lib.usb_tc08_set_channel(h, ch, ord(t) if t else ord(" ")):
                raise ProbeError(f"TC-08: could not set channel {ch} "
                                 f"(error {self.lib.usb_tc08_get_last_error(h)})")
        self.label = f"TC-08 {self.serial or h}"
        # a conversion takes ~100 ms per enabled channel
        self.interval_s = max(1.0, 0.12 * (len(self.types) + 1))

    def _name(self, ch: int) -> str:
        return self.custom(ch, f"{self.label} ch{ch} ({self.types[ch]})")

    def channels(self):
        return [self._name(ch) for ch in sorted(self.types)]

    def read(self):
        import ctypes
        temps = (ctypes.c_float * 9)()
        overflow = ctypes.c_short()
        ok = self.lib.usb_tc08_get_single(self.handle, temps, ctypes.byref(overflow), 0)
        if not ok:
            raise ProbeError(f"TC-08 read failed (error {self.lib.usb_tc08_get_last_error(self.handle)})")
        out = {}
        for ch in sorted(self.types):
            bad = overflow.value & (1 << ch) or math.isnan(temps[ch])
            out[self._name(ch)] = None if bad else float(temps[ch])
        return out

    def close(self):
        if self.handle and self.lib:
            self.lib.usb_tc08_close_unit(self.handle)
        self.handle = 0


# ---------------------------------------------------------------------------
# Pico PT-104, original RS232 model
# ---------------------------------------------------------------------------
PT104_MODES = {               # mode -> (gain x21?, R0 for temperature, label)
    "PT100": (True, 100.0, "PT100"),
    "PT1000": (False, 1000.0, "PT1000"),
    "ohms500": (True, None, "0-500 Ω"),
    "ohms10k": (False, None, "0-10 kΩ"),
}
SCALED_MIN, SCALED_MAX = 0x20000000, 0xE0000000


def parse_pt104_frames(buf: bytearray) -> list[tuple[int, int, int]]:
    """Pull complete 5-byte readings out of ``buf`` (consumed in place).

    Returns (channel 0-3, measurement 0-3, raw 32-bit value). Bytes that do
    not look like a reading (e.g. the power-up version block) are skipped.
    """
    out = []
    while len(buf) >= 5:
        b0 = buf[0]
        raw = struct.unpack(">I", bytes(buf[1:5]))[0]
        if b0 & 0xF0 == 0 and SCALED_MIN <= raw <= SCALED_MAX:
            out.append(((b0 >> 2) & 3, b0 & 3, raw))
            del buf[:5]
        else:
            del buf[0]
    return out


def pick_calibration(four: bytes) -> int:
    """EEPROM calibration words are 'resistance x 1e6'; the byte order is not
    documented, so take whichever order gives a plausible reference resistor."""
    be, le = struct.unpack(">I", four)[0], struct.unpack("<I", four)[0]
    ok = [v for v in (be, le) if 10e6 <= v <= 100_000e6]
    if not ok:
        raise ProbeError(f"PT-104 calibration value {four.hex()} looks invalid")
    return ok[0]


class PicoPT104Serial(ProbeSource):
    """The old RS232 PT-104. ``modes`` maps channel 1..4 to a PT104_MODES key."""

    kind = "Pico PT-104"
    interval_s = 0.5

    def __init__(self, port: str, modes: dict[int, str], sixty_hz: bool = False, ser=None):
        super().__init__()
        self.port = port
        self.modes = {ch: m for ch, m in modes.items() if m in PT104_MODES}
        self.sixty_hz = sixty_hz
        self.ser = ser
        self.cal: dict[int, int] = {}
        self.version = b""
        self.buf = bytearray()
        self.meas: dict[int, dict[int, int]] = {}
        self.latest: dict[str, float | None] = {}
        self.resistance: dict[int, float] = {}
        self.label = f"PT-104 {port}"

    def describe(self) -> str:
        if not self.cal:
            return self.label
        cal = ", ".join(f"ch{ch} {v / 1e6:.4f} Ω" for ch, v in sorted(self.cal.items())
                        if ch in self.modes)
        return f"{self.label} (firmware {self.version[-1:].hex()}, reference cal {cal})"

    def _name(self, ch: int) -> str:
        return self.custom(ch, f"{self.label} ch{ch} ({PT104_MODES[self.modes[ch]][2]})")

    def channels(self):
        return [self._name(ch) for ch in sorted(self.modes)]

    def _read_exact(self, n: int, timeout: float = 2.0) -> bytes:
        data = b""
        end = time.monotonic() + timeout
        while len(data) < n and time.monotonic() < end:
            data += self.ser.read(n - len(data))
        return data

    def open(self):
        if self.ser is None:
            import serial
            self.ser = serial.Serial(self.port, 2400, 8, "N", 1, timeout=0.3)
        # The PT-104 is powered from the handshake lines: RTS positive, DTR negative.
        self.ser.rts = True
        self.ser.dtr = False
        time.sleep(0.5)
        self.ser.reset_input_buffer()          # drop the power-up version block
        self.ser.write(b"\x00")
        v = self._read_exact(5)
        if len(v) < 5 or v[:3] != b"\xff\xaa\x55":
            raise ProbeError(f"No PT-104 on {self.port} (version reply {v.hex() or 'none'})")
        self.version = v
        self.ser.write(b"\x01")
        ee = self._read_exact(64)
        if len(ee) < 64:
            raise ProbeError("PT-104: could not read calibration EEPROM")
        for ch in range(1, 5):
            off = 18 + 4 * (ch - 1)
            try:
                self.cal[ch] = pick_calibration(ee[off:off + 4])
            except ProbeError:
                if ch in self.modes:
                    raise
        self.ser.write(bytes([0x03, 1 if self.sixty_hz else 0]))
        mask = 0
        for ch, mode in self.modes.items():
            mask |= 1 << (ch - 1)
            if PT104_MODES[mode][0]:
                mask |= 1 << (ch + 3)
        self.ser.write(bytes([0x02, mask]))
        self.interval_s = 0.5

    def read(self):
        n = getattr(self.ser, "in_waiting", 0) or 1
        self.buf += self.ser.read(max(n, 1))
        for ch0, m, raw in parse_pt104_frames(self.buf):
            ch = ch0 + 1
            if ch not in self.modes:
                continue
            d = self.meas.setdefault(ch, {})
            if m == 0:
                d.clear()
            d[m] = raw
            if m == 3 and len(d) == 4 and d[1] != d[0]:
                r = self.cal[ch] * (d[3] - d[2]) / (d[1] - d[0]) / 1e6
                self.resistance[ch] = r
                r0 = PT104_MODES[self.modes[ch]][1]
                try:
                    self.latest[self._name(ch)] = prt_temperature(r, r0) if r0 else r
                except (ValueError, ZeroDivisionError):
                    self.latest[self._name(ch)] = None
        return {name: self.latest.get(name) for name in self.channels()}

    def close(self):
        try:
            if self.ser:
                self.ser.write(bytes([0x02, 0]))
                self.ser.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Simulated loggers (follow a simulated dry block)
# ---------------------------------------------------------------------------
class SimulatedTC08(ProbeSource):
    kind = "Simulated TC-08"

    def __init__(self, block: str = "SIM-VENUS", n: int = 4, offsets=(0.3, -0.4, 0.8, -1.1)):
        super().__init__()
        self.block, self.n, self.offsets = block, n, offsets
        self.label = "TC-08 SIM"

    def channels(self):
        return [self.custom(i + 1, f"{self.label} ch{i + 1} (K)") for i in range(self.n)]

    def read(self):
        from .simulator import sim_model
        t = sim_model(self.block).t
        return {name: t + self.offsets[i % len(self.offsets)] + random.gauss(0, 0.05)
                for i, name in enumerate(self.channels())}


class FakePT104Serial:
    """Byte-level stand-in for an RS232 PT-104, used by the simulator and tests."""

    REF = 400.0                     # reference resistor, ohms (invented)

    def __init__(self, temp_fn, big_endian_cal=True):
        self.temp_fn = temp_fn          # callable(channel 1-4) -> degC
        self.timeout = 0.3
        self.rts = self.dtr = False
        self._out = bytearray(b"\xff\xaa\x55\x68\x10")
        self._mask = 0
        self._next = time.monotonic()
        self._ch = 0
        self._m = 0
        self.big = big_endian_cal

    @property
    def in_waiting(self):
        self._produce()
        return len(self._out)

    def reset_input_buffer(self):
        self._out.clear()

    def write(self, data: bytes):
        if not (self.rts and not self.dtr):
            return len(data)            # unpowered
        if data[:1] == b"\x00":
            self._out += b"\xff\xaa\x55\x68\x10"
        elif data[:1] == b"\x01":
            ee = bytearray(64)
            ee[0:2] = b"\x55\xab"
            ee[2] = 1
            ee[4:11] = b"010108\x00"
            for i in range(4):
                fmt = ">I" if self.big else "<I"
                ee[18 + 4 * i:22 + 4 * i] = struct.pack(fmt, int(self.REF * 1e6))
            self._out += ee
        elif data[:1] == b"\x02" and len(data) > 1:
            self._mask = data[1] & 0x0F
            self._next = time.monotonic()
        return len(data)

    def _produce(self):
        if not self._mask:
            return
        now = time.monotonic()
        while self._next <= now:
            self._next += 0.18
            chans = [c for c in range(4) if self._mask & (1 << c)]
            if self._ch not in chans:
                self._ch, self._m = chans[0], 0
            m0, span = 0x30000000, 0x40000000
            r = prt_resistance(self.temp_fn(self._ch + 1))
            sens = int(span * r / self.REF)
            raw = [m0, m0 + span, 0x28000000, 0x28000000 + sens][self._m]
            self._out += bytes([(self._ch << 2) | self._m]) + struct.pack(">I", raw)
            self._m += 1
            if self._m == 4:
                self._m = 0
                i = chans.index(self._ch)
                self._ch = chans[(i + 1) % len(chans)]

    def read(self, n=1):
        self._produce()
        if not self._out:
            time.sleep(0.02)
            return b""
        d = bytes(self._out[:n])
        del self._out[:n]
        return d

    def close(self):
        pass


def simulated_pt104(block: str = "SIM-VENUS", modes=None) -> PicoPT104Serial:
    from .simulator import sim_master
    ind = sim_master(block)
    offs = {1: 0.012, 2: -0.020, 3: 0.05, 4: -0.07}
    fake = FakePT104Serial(lambda ch: ind.v + offs[ch] + random.gauss(0, 0.003))
    src = PicoPT104Serial("SIM", modes or {1: "PT100", 2: "PT100"}, ser=fake)
    src.label = "PT-104 SIM"
    return src
