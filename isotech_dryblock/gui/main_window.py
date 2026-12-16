"""Main window: device tabs, scanning, manual connect, simulator, notifications."""

from __future__ import annotations

import argparse
import os
import sys

from PySide6.QtCore import QSettings, QThread, Qt, Signal
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap, QColor
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QLabel,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QSpinBox, QSystemTrayIcon, QTabBar, QTabWidget,
                               QToolBar, QVBoxLayout, QWidget)

from .. import __version__
from ..detect import DEFAULT_PROBES, Found, ProbeConfig, list_ports, scan
from ..notify import play_sound
from ..simulator import SIM_PROFILES, set_sim_speed
from .block_test import BlockTestWindow
from .device_panel import DevicePanel
from .probe_hub import LoggersDialog, ProbeHub

APP = "IsoTech Dry Block Controller"


def make_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#1f5fbf"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(8, 4, 48, 56, 8, 8)
    p.setBrush(QColor("#ffffff"))
    for x in (20, 32, 44):
        p.drawEllipse(x - 4, 12, 8, 8)
    p.setBrush(QColor("#e8590c"))
    p.drawRect(14, 40, 36, 10)
    p.end()
    return QIcon(pm)


# ---------------------------------------------------------------------------
class ScanThread(QThread):
    line = Signal(str)
    done = Signal(list)

    def __init__(self, include_sim: bool):
        super().__init__()
        self.include_sim = include_sim

    def run(self):
        found = scan(self.include_sim, log=self.line.emit)
        self.done.emit(found)


class ScanDialog(QDialog):
    def __init__(self, parent, include_sim: bool, already: set[str]):
        super().__init__(parent)
        self.setWindowTitle("Scan for dry blocks")
        self.resize(640, 460)
        self.already = already
        v = QVBoxLayout(self)
        self.status = QLabel("Scanning serial ports... (each port is tried at several "
                             "baud rates, this can take a few seconds per port)")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.list = QListWidget()
        v.addWidget(self.list, 2)
        v.addWidget(QLabel("Details"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        v.addWidget(self.log, 1)
        self.bb = QDialogButtonBox()
        self.btn_ok = self.bb.addButton("Connect selected", QDialogButtonBox.AcceptRole)
        self.bb.addButton(QDialogButtonBox.Cancel)
        self.btn_ok.setEnabled(False)
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        v.addWidget(self.bb)
        self.found: list[Found] = []
        self.th = ScanThread(include_sim)
        self.th.line.connect(self.log.appendPlainText)
        self.th.done.connect(self._done)
        self.th.start()

    def _done(self, found):
        self.found = found
        for f in found:
            it = QListWidgetItem(f.summary())
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked if f.port in self.already else Qt.Checked)
            if f.port in self.already:
                it.setText(it.text() + "  (already open)")
            self.list.addItem(it)
        if found:
            self.status.setText(f"Found {len(found)} instrument(s). Tick the ones to connect.")
            self.btn_ok.setEnabled(True)
        else:
            self.status.setText(
                "No dry blocks answered. Check the unit is on, the IsoTech RS232/RS422 "
                "converter lead is fitted, and the USB adapter shows up in Device Manager. "
                "You can also use 'Connect manually' with known settings.")

    def selected(self) -> list[Found]:
        return [f for i, f in enumerate(self.found)
                if self.list.item(i).checkState() == Qt.Checked]

    def reject(self):
        if self.th.isRunning():
            self.th.wait(15000)
        super().reject()


class ManualDialog(QDialog):
    def __init__(self, parent, include_sim: bool):
        super().__init__(parent)
        self.setWindowTitle("Connect manually")
        f = QFormLayout(self)
        self.port = QComboBox()
        self.port.setEditable(True)
        for dev, desc in list_ports(include_sim):
            self.port.addItem(f"{dev}", dev)
            self.port.setItemData(self.port.count() - 1, desc, Qt.ToolTipRole)
        f.addRow("Port", self.port)
        self.proto = QComboBox()
        self.proto.addItem("Modbus RTU (documented for IsoTech)", "modbus")
        self.proto.addItem("Eurotherm EI-Bisynch (ASCII)", "bisynch")
        f.addRow("Protocol", self.proto)
        self.baud = QComboBox()
        for b in (9600, 19200, 4800, 2400):
            self.baud.addItem(str(b), b)
        f.addRow("Baud", self.baud)
        self.addr = QSpinBox()
        self.addr.setRange(1, 99)
        self.addr.setValue(1)
        f.addRow("Address", self.addr)
        f.addRow(QLabel("Modbus uses 8 data bits, no parity; EI-Bisynch uses 7 data bits, "
                        "even parity. Controller address is 1 by default (2 = indicator)."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def result_config(self) -> tuple[str, ProbeConfig]:
        proto = self.proto.currentData()
        port = self.port.currentText().strip()
        bits, par = (8, "N") if proto == "modbus" else (7, "E")
        return port, ProbeConfig(proto, self.baud.currentData(), bits, par, self.addr.value())


# ---------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self, sim: bool = False):
        super().__init__()
        self.settings = QSettings("IsoTechDryblock", "Controller")
        self.setWindowTitle(f"{APP} {__version__}")
        self.setWindowIcon(make_icon())
        self.resize(1400, 860)
        self.panels: list[DevicePanel] = []
        self.hub = ProbeHub(self)
        self.hub.error.connect(self._hub_msg)
        self.hub.info.connect(lambda m: self._hub_msg(m, error=False))

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.setCentralWidget(self.tabs)
        self._welcome()

        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)
        a = QAction("🔍 Scan for dry blocks", self)
        a.triggered.connect(self.scan)
        tb.addAction(a)
        a = QAction("Connect manually...", self)
        a.triggered.connect(self.manual)
        tb.addAction(a)
        tb.addSeparator()
        self.chk_sim = QCheckBox("Include simulators")
        self.chk_sim.setChecked(sim or self.settings.value("sim/enabled", False, bool))
        self.chk_sim.toggled.connect(lambda on: self.settings.setValue("sim/enabled", on))
        tb.addWidget(self.chk_sim)
        tb.addWidget(QLabel(" Sim speed "))
        self.cmb_speed = QComboBox()
        for s in (1, 10, 30, 60):
            self.cmb_speed.addItem(f"{s}×", s)
        self.cmb_speed.currentIndexChanged.connect(
            lambda: set_sim_speed(float(self.cmb_speed.currentData())))
        tb.addWidget(self.cmb_speed)
        tb.addSeparator()
        a = QAction("Data folder...", self)
        a.triggered.connect(self.choose_folder)
        tb.addAction(a)
        a = QAction("🌡 Probe loggers...", self)
        a.triggered.connect(self.loggers)
        tb.addAction(a)
        a = QAction("🧪 Block test (cg-13)...", self)
        a.setToolTip("Guided EURAMET cg-13 characterisation of the block in the current tab: "
                     "axial, well-to-well, loading and stability")
        a.triggered.connect(self.block_test)
        tb.addAction(a)
        a = QAction("Test alert", self)
        a.triggered.connect(lambda: self.notify("Test", "This is how a stability alert looks.",
                                                True, True))
        tb.addAction(a)

        self.tray = QSystemTrayIcon(make_icon(), self)
        self.tray.setToolTip(APP)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self.statusBar().showMessage("Click 'Scan for dry blocks' to find your FastCal / Venus.")

    def _welcome(self):
        w = QWidget()
        v = QVBoxLayout(w)
        lab = QLabel(
            "<h2>IsoTech Dry Block Controller</h2>"
            "<p>Connect your FastCal / Venus via the IsoTech RS232 lead and a USB-RS232 "
            "adapter, then click <b>Scan for dry blocks</b>.</p>"
            "<p>No hardware? Tick <b>Include simulators</b> and scan, to try everything "
            "against a simulated block (use <b>Sim speed</b> to fast-forward).</p>")
        lab.setWordWrap(True)
        lab.setAlignment(Qt.AlignCenter)
        v.addWidget(lab)
        i = self.tabs.addTab(w, "Welcome")
        self.tabs.tabBar().setTabButton(i, QTabBar.ButtonPosition.RightSide, None)

    # ---------------------------------------------------------------- notify
    def notify(self, title: str, text: str, popup: bool, sound: bool):
        if popup:
            if self.tray.isVisible():
                self.tray.showMessage(title, text, QSystemTrayIcon.Information, 15000)
            else:
                QMessageBox.information(self, title, text)
        if sound:
            wav = self.settings.value("notify/wav", "", str) or None
            play_sound(wav)
        self.statusBar().showMessage(f"{title}: {text}", 60000)

    # ----------------------------------------------------------------- open
    def open_ports(self) -> set[str]:
        return {p.port for p in self.panels}

    def scan(self):
        dlg = ScanDialog(self, self.chk_sim.isChecked(), self.open_ports())
        if dlg.exec() == QDialog.Accepted:
            for f in dlg.selected():
                if f.port not in self.open_ports():
                    self.add_device(f.port, f.probe, f.info.model_guess,
                                    f.info.extra.get("master_address", 0))

    def manual(self):
        dlg = ManualDialog(self, self.chk_sim.isChecked())
        if dlg.exec() == QDialog.Accepted:
            port, pc = dlg.result_config()
            if not port:
                return
            if port in self.open_ports():
                QMessageBox.information(self, APP, f"{port} is already open.")
                return
            self.add_device(port, pc, "")

    def add_device(self, port: str, probe: ProbeConfig, model: str,
                   master_address: int | None = None):
        default = {"SIM-FASTCAL": "FastCal (sim)", "SIM-VENUS": "Venus (sim)",
                   "SIM-BISYNCH": "Bisynch (sim)"}.get(port, port)
        name = self.settings.value(f"names/{port}", default, str)
        panel = DevicePanel(port, probe, name, self.notify, self.settings, hub=self.hub,
                            master_address=master_address)
        panel.title_changed.connect(self._retitle)
        self.panels.append(panel)
        for i in reversed(range(self.tabs.count())):
            if not isinstance(self.tabs.widget(i), DevicePanel):
                self.tabs.removeTab(i)
        self.tabs.addTab(panel, name)
        self.tabs.setCurrentWidget(panel)

    def _retitle(self, panel, name):
        i = self.tabs.indexOf(panel)
        if i >= 0:
            self.tabs.setTabText(i, name)

    def _close_tab(self, i: int):
        w = self.tabs.widget(i)
        if isinstance(w, DevicePanel):
            if w.runner.running and QMessageBox.question(
                    self, APP, "A programmed run is in progress on this unit. Disconnect "
                               "anyway? (The block keeps its current setpoint.)") != QMessageBox.Yes:
                return
            w.shutdown()
            self.panels.remove(w)
        self.tabs.removeTab(i)
        w.deleteLater()
        if self.tabs.count() == 0:
            self._welcome()

    def choose_folder(self):
        cur = self.settings.value("log/folder", os.path.join(
            os.path.expanduser("~"), "Documents", "IsoTech Dryblock"), str)
        d = QFileDialog.getExistingDirectory(self, "Folder for logs and programs", cur)
        if d:
            self.settings.setValue("log/folder", d)
            QMessageBox.information(self, APP, "New logs will be written to\n" + d +
                                    "\n(logs already open continue where they are).")

    def loggers(self):
        used = lambda: self.open_ports() | {getattr(s, "port", "") for s in self.hub.sources()}
        LoggersDialog(self, self.hub, self.chk_sim.isChecked(), used).exec()

    def block_test(self):
        panel = self.tabs.currentWidget()
        if not isinstance(panel, DevicePanel):
            QMessageBox.information(self, APP, "Connect a dry block first (Scan for dry "
                                               "blocks), then open the block test from its tab.")
            return
        if panel.block_test is None:
            panel.block_test = BlockTestWindow(panel)
            panel.block_test.setWindowIcon(self.windowIcon())
            self.hub.channels_changed.connect(panel.block_test.refresh_channels)
        elif not panel.block_test.is_running() and panel.block_test.stack.currentIndex() == 0:
            panel.block_test.refresh_channels()
        panel.block_test.show()
        panel.block_test.raise_()
        panel.block_test.activateWindow()

    def _hub_msg(self, text: str, error: bool = True):
        self.statusBar().showMessage(text, 30000)
        for p in self.panels:
            p.log_event(text, error=error)
        if error and not self.panels:
            QMessageBox.warning(self, "Probe logger", text)

    def closeEvent(self, e):
        if any(p.runner.running for p in self.panels):
            if QMessageBox.question(self, APP, "A programmed run is in progress. Quit anyway? "
                                               "The blocks keep their current setpoints.") \
                    != QMessageBox.Yes:
                e.ignore()
                return
        for p in self.panels:
            p.shutdown()
        self.hub.shutdown()
        self.tray.hide()
        e.accept()


def main(argv=None):
    ap = argparse.ArgumentParser(description=APP)
    ap.add_argument("--sim", action="store_true", help="include simulated dry blocks")
    ap.add_argument("--connect", nargs="*", metavar="PORT",
                    help="connect straight away (e.g. --connect SIM-VENUS COM4, using the "
                         "default Modbus settings)")
    args, qt_args = ap.parse_known_args(argv)
    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName(APP)
    app.setQuitOnLastWindowClosed(True)
    w = MainWindow(sim=args.sim)
    w.show()
    for port in args.connect or []:
        probe = DEFAULT_PROBES[0]
        if port.upper() in SIM_PROFILES and SIM_PROFILES[port.upper()]["protocol"] == "bisynch":
            probe = ProbeConfig("bisynch", 9600, 7, "E", 1)
        sim = port.upper().startswith("SIM")
        w.add_device(port.upper() if sim else port, probe, "", 2 if sim else None)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
