"""Find dry blocks by scanning serial ports and probing each one."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .protocol import DRIVERS, Driver, InstrumentInfo, PortSettings, ProtocolError
from .simulator import SIM_PROFILES, SimulatedSerial


@dataclass
class ProbeConfig:
    protocol: str      # key into DRIVERS
    baudrate: int
    bytesize: int
    parity: str
    address: int

    def label(self) -> str:
        return f"{DRIVERS[self.protocol].protocol_name} {self.baudrate} " \
               f"{self.bytesize}{self.parity}1 addr {self.address}"


# Tried in order; the first that answers wins. The documented IsoTech settings
# (Modbus, 9600, no parity, address 1) come first.
DEFAULT_PROBES = [
    ProbeConfig("modbus", 9600, 8, "N", 1),
    ProbeConfig("modbus", 19200, 8, "N", 1),
    ProbeConfig("modbus", 9600, 8, "N", 2),
    ProbeConfig("modbus", 4800, 8, "N", 1),
    ProbeConfig("bisynch", 9600, 7, "E", 1),
    ProbeConfig("bisynch", 4800, 7, "E", 1),
    ProbeConfig("bisynch", 19200, 7, "E", 1),
]


MASTER_ADDRESS = 2   # IsoTech "Site" models: built-in indicator / master probe


@dataclass
class Found:
    port: str
    description: str
    probe: ProbeConfig
    pv: float
    info: InstrumentInfo

    def summary(self) -> str:
        model = self.info.model_guess or "unknown controller"
        txt = f"{self.port}: {model}, {self.probe.label()}, PV {self.pv:.2f} °C"
        if "master_pv" in self.info.extra:
            txt += f", master probe (addr {self.info.extra['master_address']}) " \
                   f"{self.info.extra['master_pv']:.3f} °C"
        return txt


def list_ports(include_sim: bool = False) -> list[tuple[str, str]]:
    ports = []
    try:
        from serial.tools import list_ports as lp
        for p in sorted(lp.comports(), key=lambda p: p.device):
            ports.append((p.device, p.description or ""))
    except Exception:
        pass
    if include_sim:
        ports += [(name, "Simulated dry block") for name in SIM_PROFILES]
    return ports


def open_port(settings: PortSettings, address: int = 1):
    if settings.port.upper().startswith("SIM"):
        return SimulatedSerial(settings.port, settings.baudrate, settings.bytesize,
                               settings.parity, settings.stopbits, settings.timeout,
                               address=address)
    import serial
    return serial.Serial(settings.port, baudrate=settings.baudrate,
                         bytesize=settings.bytesize, parity=settings.parity,
                         stopbits=settings.stopbits, timeout=settings.timeout)


def connect(port: str, probe: ProbeConfig, timeout: float = 0.5) -> Driver:
    settings = PortSettings(port, probe.baudrate, probe.bytesize, probe.parity, 1, timeout)
    ser = open_port(settings, probe.address)
    return DRIVERS[probe.protocol](ser, probe.address)


def probe_port(port: str, probes=None, timeout: float = 0.25,
               log: Callable[[str], None] | None = None) -> tuple[ProbeConfig, float, InstrumentInfo] | None:
    for pc in probes or DEFAULT_PROBES:
        drv = None
        try:
            drv = connect(port, pc, timeout)
            pv = drv.read_pv()
            if not (-100.0 < pv < 1500.0):
                raise ProtocolError(f"implausible PV {pv}")
            pv2 = drv.read_pv()   # a second good read guards against flukes
            info = drv.read_info()
            if log:
                log(f"  {port}: answered on {pc.label()}")
            if pc.address != MASTER_ADDRESS:
                try:
                    mv = DRIVERS[pc.protocol](drv.ser, MASTER_ADDRESS).read_pv()
                    if -100.0 < mv < 1500.0:
                        info.extra["master_address"] = MASTER_ADDRESS
                        info.extra["master_pv"] = mv
                        if log:
                            log(f"  {port}: indicator (master probe) answered on address "
                                f"{MASTER_ADDRESS}: {mv:.3f} °C")
                except Exception as e:  # noqa: BLE001
                    if log:
                        log(f"  {port}: no indicator on address {MASTER_ADDRESS} ({e})")
            return pc, pv2, info
        except Exception as e:  # noqa: BLE001 - any failure means "not this config"
            if log:
                log(f"  {port}: {pc.label()} - {e}")
            if "could not open port" in str(e).lower() or "access is denied" in str(e).lower():
                return None
        finally:
            if drv:
                drv.close()
    return None


def scan(include_sim: bool = False, probes=None,
         log: Callable[[str], None] | None = None,
         ports: list[str] | None = None) -> list[Found]:
    found = []
    all_ports = list_ports(include_sim)
    if ports is not None:
        all_ports = [(p, d) for p, d in all_ports if p in ports] or [(p, "") for p in ports]
    for port, desc in all_ports:
        if log:
            log(f"Probing {port} ({desc})")
        r = probe_port(port, probes, log=log)
        if r:
            pc, pv, info = r
            found.append(Found(port, desc, pc, pv, info))
    return found
