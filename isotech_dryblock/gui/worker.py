"""Background thread that owns one instrument's serial port."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ..detect import ProbeConfig, connect


class DeviceWorker(QObject):
    reading = Signal(object)        # protocol.Reading
    info = Signal(object)           # protocol.InstrumentInfo
    error = Signal(str)
    connected = Signal(bool)
    setpoint_written = Signal(float)

    def __init__(self, port: str, probe: ProbeConfig, interval_s: float = 1.0):
        super().__init__()
        self.port = port
        self.probe = probe
        self.interval_ms = int(interval_s * 1000)
        self.driver = None
        self.timer: QTimer | None = None
        self.failures = 0
        self._last_reconnect = 0.0

    @Slot()
    def start(self):
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self._open()
        self.timer.start(self.interval_ms)

    def _open(self) -> bool:
        self._close()
        self._last_reconnect = time.monotonic()
        try:
            self.driver = connect(self.port, self.probe)
            self.driver.read_pv()
            self.info.emit(self.driver.read_info())
            self.failures = 0
            self.connected.emit(True)
            return True
        except Exception as e:  # noqa: BLE001
            self._close()
            self.error.emit(f"Connect failed on {self.port}: {e}")
            self.connected.emit(False)
            return False

    def _close(self):
        if self.driver:
            self.driver.close()
        self.driver = None

    @Slot()
    def poll(self):
        if self.driver is None:
            if time.monotonic() - self._last_reconnect > 5:
                self._open()
            return
        try:
            self.reading.emit(self.driver.poll())
            if self.failures >= 3:
                self.connected.emit(True)
            self.failures = 0
        except Exception as e:  # noqa: BLE001
            self.failures += 1
            if self.failures == 3:
                self.error.emit(f"Lost communication: {e}")
                self.connected.emit(False)
            if self.failures >= 10:
                self._close()

    @Slot(float)
    def write_sp(self, value: float):
        if self.driver is None:
            self.error.emit("Not connected - setpoint not sent")
            return
        try:
            self.driver.write_sp(value)
            self.setpoint_written.emit(value)
        except Exception as e:  # noqa: BLE001
            self.error.emit(f"Setpoint {value:g} °C rejected: {e}")

    @Slot()
    def refresh_info(self):
        if self.driver:
            try:
                self.info.emit(self.driver.read_info())
            except Exception as e:  # noqa: BLE001
                self.error.emit(f"Could not read settings: {e}")

    @Slot()
    def stop(self):
        if self.timer:
            self.timer.stop()
        self._close()
