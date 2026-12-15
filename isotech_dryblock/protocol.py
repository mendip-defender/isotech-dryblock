"""Serial protocol drivers for IsoTech dry blocks.

IsoTech FastCal and Venus (4000 series) dry blocks use a Eurotherm temperature
controller. The Venus 4951 manual states the instruments "use the Modbus
Protocol" at 9600 baud, no parity, controller address 1 (indicator address 2),
over RS422 with IsoTech's RS232<->RS422 converter lead (ISO-232-432).

Two drivers are provided:

* ``EurothermModbus``  - Modbus RTU (the documented protocol). Default.
* ``EurothermBisynch`` - Eurotherm EI-Bisynch ASCII, which some older Eurotherm
  controllers are configured for. Included as a fallback for auto-detection.

Anything marked UNCONFIRMED below comes from the general Eurotherm 2000-series
documentation rather than an IsoTech manual and should be checked against your
own units (see README "Protocol details to verify").
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field


class ProtocolError(Exception):
    """Bad, missing or exception response from the instrument."""


# ---------------------------------------------------------------------------
# Eurotherm 2000-series Modbus parameter addresses (UNCONFIRMED for IsoTech
# firmware; these are the standard Eurotherm 2116/2132/2216/2408 addresses).
# ---------------------------------------------------------------------------
REG_PV = 1            # Process variable (block temperature)
REG_TARGET_SP = 2     # Target setpoint (the setpoint you set)
REG_OUTPUT = 3        # Output power, %
REG_WORKING_SP = 5    # Working setpoint (ramping setpoint actually in use)
REG_SP_RATE = 35      # Setpoint rate limit (units/min, 0 = off)
REG_SP_HIGH = 111     # Setpoint 1 high limit
REG_SP_LOW = 112      # Setpoint 1 low limit
REG_IDENT = 122       # Instrument identity, e.g. 0x2132
REG_DECIMALS = 525    # Decimal places in displayed value (0, 1, 2)

FLOAT_BASE = 0x8000   # Eurotherm IEEE-754 float region: addr = 0x8000 + 2*param


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def with_crc(frame: bytes) -> bytes:
    return frame + struct.pack("<H", crc16_modbus(frame))


def check_crc(frame: bytes) -> bool:
    if len(frame) < 4:
        return False
    return struct.unpack("<H", frame[-2:])[0] == crc16_modbus(frame[:-2])


MODBUS_EXCEPTIONS = {
    1: "illegal function",
    2: "illegal data address (parameter not available)",
    3: "illegal data value (out of range / outside setpoint limits?)",
    4: "device failure",
}


@dataclass
class PortSettings:
    port: str
    baudrate: int = 9600
    bytesize: int = 8
    parity: str = "N"      # 'N', 'E', 'O'
    stopbits: int = 1
    timeout: float = 0.5

    def describe(self) -> str:
        return f"{self.port} {self.baudrate} {self.bytesize}{self.parity}{self.stopbits}"


@dataclass
class Reading:
    """One poll of the instrument."""
    t: float
    pv: float
    sp: float | None = None
    working_sp: float | None = None
    output: float | None = None
    master: float | None = None     # indicator / master probe on the same port


@dataclass
class InstrumentInfo:
    protocol: str = ""
    address: int = 1
    ident: str = ""
    model_guess: str = ""
    decimals: int | None = None
    sp_high: float | None = None
    sp_low: float | None = None
    sp_rate: float | None = None
    extra: dict = field(default_factory=dict)


class Driver:
    """Common interface. All methods block and must be called from one thread."""

    protocol_name = "base"

    def __init__(self, ser, address: int = 1):
        self.ser = ser
        self.address = address

    # -- required -----------------------------------------------------------
    def read_pv(self) -> float:
        raise NotImplementedError

    def read_sp(self) -> float:
        raise NotImplementedError

    def write_sp(self, value: float) -> None:
        raise NotImplementedError

    # -- optional -----------------------------------------------------------
    def read_working_sp(self) -> float | None:
        return None

    def read_output(self) -> float | None:
        return None

    def read_info(self) -> InstrumentInfo:
        return InstrumentInfo(protocol=self.protocol_name, address=self.address)

    def poll(self) -> Reading:
        pv = self.read_pv()
        sp = _try(self.read_sp)
        wsp = _try(self.read_working_sp)
        op = _try(self.read_output)
        return Reading(t=time.time(), pv=pv, sp=sp, working_sp=wsp, output=op)

    def close(self) -> None:
        try:
            self.ser.close()
        except Exception:
            pass


def _try(fn):
    try:
        return fn()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Modbus RTU
# ---------------------------------------------------------------------------
class ModbusRTU:
    def __init__(self, ser, address: int = 1):
        self.ser = ser
        self.address = address

    def _transact(self, pdu: bytes, expect_after_header) -> bytes:
        frame = with_crc(bytes([self.address]) + pdu)
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass
        self.ser.write(frame)
        hdr = self._read_exact(2)
        addr, func = hdr[0], hdr[1]
        if addr != self.address:
            raise ProtocolError(f"reply from address {addr}, expected {self.address}")
        if func & 0x80:
            rest = self._read_exact(3)
            code = rest[0]
            if not check_crc(hdr + rest):
                raise ProtocolError("CRC error in exception reply")
            raise ProtocolError(
                f"Modbus exception {code}: {MODBUS_EXCEPTIONS.get(code, 'unknown')}")
        if func != pdu[0]:
            raise ProtocolError(f"reply function {func}, expected {pdu[0]}")
        rest = expect_after_header(self)
        full = hdr + rest
        if not check_crc(full):
            raise ProtocolError("CRC error")
        return full

    def _read_exact(self, n: int) -> bytes:
        buf = b""
        deadline = time.monotonic() + max(0.05, self.ser.timeout or 0.5) * 2
        while len(buf) < n:
            chunk = self.ser.read(n - len(buf))
            if chunk:
                buf += chunk
            elif time.monotonic() > deadline:
                raise ProtocolError("no reply (timeout)" if not buf else "short reply")
        return buf

    def read_registers(self, start: int, count: int) -> list[int]:
        pdu = struct.pack(">BHH", 3, start, count)

        def tail(self_):
            bc = self_._read_exact(1)
            return bc + self_._read_exact(bc[0] + 2)

        full = self._transact(pdu, tail)
        bc = full[2]
        if bc != 2 * count:
            raise ProtocolError(f"byte count {bc}, expected {2 * count}")
        return list(struct.unpack(f">{count}H", full[3:3 + bc]))

    def write_register(self, reg: int, value: int) -> None:
        pdu = struct.pack(">BHH", 6, reg, value & 0xFFFF)
        full = self._transact(pdu, lambda s: s._read_exact(6))
        if full[1:6] != pdu:
            raise ProtocolError("write echo mismatch")

    def write_registers(self, start: int, values: list[int]) -> None:
        data = b"".join(struct.pack(">H", v & 0xFFFF) for v in values)
        pdu = struct.pack(">BHHB", 16, start, len(values), len(data)) + data
        self._transact(pdu, lambda s: s._read_exact(6))


class EurothermModbus(Driver):
    """Eurotherm controller over Modbus RTU.

    Temperatures are read from the IEEE float region (0x8000 + 2*param) which
    gives full resolution with no scaling. If the controller rejects that, we
    fall back to scaled 16-bit integers using the decimal-places parameter.
    """

    protocol_name = "Modbus RTU"

    def __init__(self, ser, address: int = 1, decimals: int | None = None):
        super().__init__(ser, address)
        self.mb = ModbusRTU(ser, address)
        self.use_float: bool | None = None   # decided on first read
        self.decimals = decimals

    # -- helpers ------------------------------------------------------------
    def _read_float(self, param: int) -> float:
        regs = self.mb.read_registers(FLOAT_BASE + 2 * param, 2)
        return struct.unpack(">f", struct.pack(">HH", regs[0], regs[1]))[0]

    def _read_int(self, param: int) -> int:
        v = self.mb.read_registers(param, 1)[0]
        return v - 0x10000 if v & 0x8000 else v

    def _scale(self) -> float:
        if self.decimals is None:
            try:
                d = self._read_int(REG_DECIMALS)
                self.decimals = d if 0 <= d <= 3 else 1
            except ProtocolError:
                self.decimals = 1   # UNCONFIRMED default
        return 10 ** self.decimals

    def read_param(self, param: int) -> float:
        if self.use_float is None:
            try:
                v = self._read_float(param)
                self.use_float = True
                return v
            except ProtocolError as e:
                if "timeout" in str(e):
                    raise
                self.use_float = False
        if self.use_float:
            return self._read_float(param)
        return self._read_int(param) / self._scale()

    def write_param(self, param: int, value: float) -> None:
        if self.use_float is None:
            self.read_pv()
        if self.use_float:
            raw = struct.unpack(">HH", struct.pack(">f", float(value)))
            self.mb.write_registers(FLOAT_BASE + 2 * param, list(raw))
        else:
            self.mb.write_register(param, int(round(value * self._scale())))

    # -- Driver API -------------------------------------------------------
    def read_pv(self) -> float:
        return self.read_param(REG_PV)

    def read_sp(self) -> float:
        return self.read_param(REG_TARGET_SP)

    def read_working_sp(self) -> float | None:
        return self.read_param(REG_WORKING_SP)

    def read_output(self) -> float | None:
        return self.read_param(REG_OUTPUT)

    def write_sp(self, value: float) -> None:
        self.write_param(REG_TARGET_SP, value)

    def read_info(self) -> InstrumentInfo:
        info = InstrumentInfo(protocol=self.protocol_name, address=self.address)
        try:
            ident = self.mb.read_registers(REG_IDENT, 1)[0]
            info.ident = f"{ident:04X}"
            info.model_guess = f"Eurotherm {ident:04X}" if ident else ""
        except ProtocolError:
            pass
        info.sp_high = _try(lambda: self.read_param(REG_SP_HIGH))
        info.sp_low = _try(lambda: self.read_param(REG_SP_LOW))
        info.sp_rate = _try(lambda: self.read_param(REG_SP_RATE))
        if not self.use_float:
            _try(self._scale)
        info.decimals = self.decimals
        info.extra["float_access"] = bool(self.use_float)
        return info


# ---------------------------------------------------------------------------
# Eurotherm EI-Bisynch (ASCII)
# ---------------------------------------------------------------------------
EOT, STX, ETX, ENQ, ACK, NAK = b"\x04", b"\x02", b"\x03", b"\x05", b"\x06", b"\x15"


def bisynch_bcc(data: bytes) -> int:
    bcc = 0
    for b in data:
        bcc ^= b
    return bcc


def bisynch_addr(address: int) -> bytes:
    g, u = divmod(address, 10)
    return f"{g}{g}{u}{u}".encode()


class EurothermBisynch(Driver):
    """Eurotherm EI-Bisynch. Mnemonics PV / SL / OP / II (UNCONFIRMED on IsoTech)."""

    protocol_name = "EI-Bisynch"
    MN_PV, MN_SP, MN_OUT, MN_IDENT = "PV", "SL", "OP", "II"

    def _read_until_etx(self) -> bytes:
        buf = b""
        deadline = time.monotonic() + max(0.05, self.ser.timeout or 0.5) * 2
        while True:
            c = self.ser.read(1)
            if not c:
                if time.monotonic() > deadline:
                    raise ProtocolError("no reply (timeout)" if not buf else "short reply")
                continue
            if not buf and c in (EOT, NAK):
                raise ProtocolError("instrument returned EOT/NAK (unknown mnemonic?)")
            buf += c
            if c == ETX:
                bcc = self.ser.read(1)
                if not bcc:
                    raise ProtocolError("missing BCC")
                return buf + bcc

    def read_mnemonic(self, mn: str) -> str:
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass
        self.ser.write(EOT + bisynch_addr(self.address) + mn.encode() + ENQ)
        reply = self._read_until_etx()
        if not reply.startswith(STX):
            raise ProtocolError("reply does not start with STX")
        body = reply[1:-1]            # mnemonic + data + ETX
        if bisynch_bcc(body) != reply[-1]:
            raise ProtocolError("BCC error")
        text = body[:-1].decode("ascii", "replace")
        if text[:2] != mn:
            raise ProtocolError(f"reply mnemonic {text[:2]!r}, expected {mn!r}")
        return text[2:].strip()

    def write_mnemonic(self, mn: str, value: str) -> None:
        body = mn.encode() + value.encode() + ETX
        frame = EOT + bisynch_addr(self.address) + STX + body + bytes([bisynch_bcc(body)])
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass
        self.ser.write(frame)
        r = self.ser.read(1)
        if r == ACK:
            return
        if r == NAK:
            raise ProtocolError("instrument rejected value (NAK)")
        raise ProtocolError("no reply to write (timeout)")

    def read_pv(self) -> float:
        return float(self.read_mnemonic(self.MN_PV))

    def read_sp(self) -> float:
        return float(self.read_mnemonic(self.MN_SP))

    def read_output(self) -> float | None:
        return float(self.read_mnemonic(self.MN_OUT))

    def write_sp(self, value: float) -> None:
        self.write_mnemonic(self.MN_SP, f"{value:.2f}")

    def read_info(self) -> InstrumentInfo:
        info = InstrumentInfo(protocol=self.protocol_name, address=self.address)
        ident = _try(lambda: self.read_mnemonic(self.MN_IDENT))
        if ident:
            info.ident = ident
            info.model_guess = f"Eurotherm {ident.lstrip('>')}"
        return info


DRIVERS = {
    "modbus": EurothermModbus,
    "bisynch": EurothermBisynch,
}
