"""Shared Pico loggers: opened once, readable from every dry-block tab."""

from __future__ import annotations

import time

from PySide6.QtCore import QMetaObject, QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget,
                               QMessageBox, QPushButton, QStackedWidget, QVBoxLayout)

from ..detect import list_ports
from ..probes import (PT104_MODES, TC_TYPES, PicoPT104Serial, PicoTC08, SimulatedTC08,
                      simulated_pt104)
from .worker import ProbeWorker


class ProbeHub(QObject):
    channels_changed = Signal()
    error = Signal(str)
    info = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries: list[tuple[object, QThread, ProbeWorker]] = []
        self._names: dict[object, list[str]] = {}
        self._latest: dict[str, tuple[float, float | None]] = {}

    def add(self, source):
        th = QThread(self)
        w = ProbeWorker(source)
        w.moveToThread(th)
        th.started.connect(w.start)
        w.values.connect(self._on_values)
        w.error.connect(lambda src, msg: self.error.emit(msg))
        w.opened.connect(self._on_opened)
        th.finished.connect(w.deleteLater)
        self.entries.append((source, th, w))
        th.start()

    def _on_opened(self, source, names):
        self._names[source] = list(names)
        self.info.emit(f"{source.describe()} opened: {', '.join(names)}")
        self.channels_changed.emit()

    def _on_values(self, source, t, vals):
        for k, v in vals.items():
            self._latest[k] = (t, v)

    def remove(self, source):
        for i, (src, th, w) in enumerate(self.entries):
            if src is source:
                QMetaObject.invokeMethod(w, "stop", Qt.BlockingQueuedConnection)
                th.quit()
                th.wait(3000)
                del self.entries[i]
                for n in self._names.pop(src, []):
                    self._latest.pop(n, None)
                self.channels_changed.emit()
                return

    def replace(self, old, new):
        """Swap a logger for a re-configured one (closes the old one first, so a
        COM port can be reused)."""
        self.remove(old)
        self.add(new)

    def shutdown(self):
        for src, _, _ in list(self.entries):
            self.remove(src)

    def sources(self):
        return [e[0] for e in self.entries]

    def channel_names(self) -> list[str]:
        return [n for src, _, _ in self.entries for n in self._names.get(src, [])]

    def latest(self, name: str, max_age: float = 15.0) -> float | None:
        tv = self._latest.get(name)
        if tv is None or time.time() - tv[0] > max_age:
            return None
        return tv[1]


# ---------------------------------------------------------------------------
def source_kind(src) -> str:
    if isinstance(src, SimulatedTC08):
        return "sim_tc08"
    if isinstance(src, PicoTC08):
        return "tc08"
    if isinstance(src, PicoPT104Serial):
        return "sim_pt104" if src.port == "SIM" else "pt104"
    return ""


class AddLoggerDialog(QDialog):
    """Add a logger, or (with ``source``) change the settings of one already added."""

    def __init__(self, parent, include_sim: bool, used_ports: set[str], source=None):
        super().__init__(parent)
        self.setWindowTitle("Edit probe logger" if source is not None else "Add probe logger")
        v = QVBoxLayout(self)
        f = QFormLayout()
        self.kind = QComboBox()
        self.kind.addItem("Pico TC-08 (USB thermocouple)", "tc08")
        self.kind.addItem("Pico PT-104 (original RS232 model)", "pt104")
        if include_sim or (source is not None and source_kind(source).startswith("sim")):
            self.kind.addItem("Simulated TC-08", "sim_tc08")
            self.kind.addItem("Simulated PT-104", "sim_pt104")
        f.addRow("Logger", self.kind)
        self.mains = QComboBox()
        self.mains.addItem("50 Hz (UK/Europe)", False)
        self.mains.addItem("60 Hz", True)
        f.addRow("Mains", self.mains)
        v.addLayout(f)

        self.stack = QStackedWidget()
        tc_choices = [("Off", "")] + [(f"Type {t}", t) for t in TC_TYPES]
        pt_choices = [("Off", "")] + [(label, key) for key, (_, _, label) in PT104_MODES.items()]

        # TC-08 page
        p = QGroupBox("Thermocouple type and name per channel")
        pv = QVBoxLayout(p)
        self.tc, self.tc_names = self._channel_grid(pv, 8, tc_choices, on=4)
        pv.addWidget(QLabel("Needs Pico's driver: install PicoSDK (64-bit) or PicoLog 6. "
                            "Close PicoLog before adding the logger here."))
        self.stack.addWidget(p)
        # PT-104 page
        p = QGroupBox("PT-104 (RS232)")
        pv = QVBoxLayout(p)
        g = QFormLayout()
        self.port = QComboBox()
        self.port.setEditable(True)
        for dev, desc in list_ports(False):
            if dev not in used_ports:
                self.port.addItem(f"{dev}", dev)
        g.addRow("COM port", self.port)
        pv.addLayout(g)
        self.pt, self.pt_names = self._channel_grid(pv, 4, pt_choices, on=1)
        lab = QLabel("The old PT-104 is powered from the serial port, so use a USB "
                     "adapter that drives RTS/DTR to full RS232 levels (e.g. FTDI).")
        lab.setWordWrap(True)
        pv.addWidget(lab)
        self.stack.addWidget(p)
        # simulated TC-08
        p = QGroupBox("Simulated TC-08: 4 type K channels that follow the simulated Venus")
        pv = QVBoxLayout(p)
        _, self.simtc_names = self._channel_grid(pv, 4, None)
        self.stack.addWidget(p)
        # simulated PT-104
        p = QGroupBox("Simulated PT-104: follows the simulated Venus master probe, using the "
                      "real PT-104 protocol code against a fake serial port")
        pv = QVBoxLayout(p)
        self.pt_sim, self.pt_sim_names = self._channel_grid(pv, 4, pt_choices, on=2)
        self.stack.addWidget(p)
        for i in range(self.stack.count()):
            self.stack.widget(i).layout().addStretch(1)
        v.addWidget(self.stack)
        hint = QLabel("Name: optional, e.g. 'DUT 1' or the probe's serial number. It is shown "
                      "everywhere instead of the channel number, and used in the log columns.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555")
        v.addWidget(hint)
        self.kind.currentIndexChanged.connect(
            lambda: self.stack.setCurrentIndex(self._page(self.kind.currentData())))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        if source is not None:
            self._load(source)

    @staticmethod
    def _channel_grid(layout, n, choices, on=0):
        """Rows of: 'Ch n', [type combo], name box. Returns (combos, name boxes)."""
        g = QGridLayout()
        combos, names = [], []
        g.addWidget(QLabel("<b>Type</b>" if choices else ""), 0, 1)
        g.addWidget(QLabel("<b>Name</b> (optional)"), 0, 2)
        for ch in range(1, n + 1):
            g.addWidget(QLabel(f"Ch {ch}"), ch, 0)
            if choices:
                c = QComboBox()
                for label, data in choices:
                    c.addItem(label, data)
                c.setCurrentIndex(1 if ch <= on else 0)
                g.addWidget(c, ch, 1)
                combos.append(c)
            e = QLineEdit()
            e.setPlaceholderText("e.g. DUT 1")
            g.addWidget(e, ch, 2)
            names.append(e)
        g.setColumnStretch(2, 1)
        layout.addLayout(g)
        return combos, names

    @staticmethod
    def _page(kind) -> int:
        return {"tc08": 0, "pt104": 1, "sim_tc08": 2, "sim_pt104": 3}.get(kind, 0)

    @staticmethod
    def _pick(combo, data):
        i = combo.findData(data)
        combo.setCurrentIndex(max(0, i))

    def _name_boxes(self, kind):
        return {"tc08": self.tc_names, "pt104": self.pt_names, "sim_tc08": self.simtc_names,
                "sim_pt104": self.pt_sim_names}[kind]

    def _load(self, src):
        """Show the settings of an existing logger; its type can't be changed."""
        kind = source_kind(src)
        self._pick(self.kind, kind)
        self.kind.setEnabled(False)
        self.stack.setCurrentIndex(self._page(kind))
        self._pick(self.mains, bool(getattr(src, "sixty_hz", False)))
        if kind == "tc08":
            for ch, c in enumerate(self.tc, 1):
                self._pick(c, src.types.get(ch, ""))
        elif kind in ("pt104", "sim_pt104"):
            combos = self.pt if kind == "pt104" else self.pt_sim
            for ch, c in enumerate(combos, 1):
                self._pick(c, src.modes.get(ch, ""))
            if kind == "pt104":
                if self.port.findData(src.port) < 0:
                    self.port.insertItem(0, src.port, src.port)
                self._pick(self.port, src.port)
        for ch, e in enumerate(self._name_boxes(kind), 1):
            e.setText(src.names.get(ch, ""))

    def _names(self, kind, on: set[int] | None = None) -> dict[int, str]:
        out = {}
        for ch, e in enumerate(self._name_boxes(kind), 1):
            t = e.text().strip()
            if t and (on is None or ch in on):
                out[ch] = t
        if len(set(out.values())) != len(out):
            raise ValueError("Two channels have the same name. Give each its own name.")
        return out

    def make_source(self):
        kind = self.kind.currentData()
        sixty = self.mains.currentData()
        if kind == "tc08":
            types = {i + 1: c.currentData() for i, c in enumerate(self.tc) if c.currentData()}
            if not types:
                raise ValueError("Turn on at least one channel")
            src = PicoTC08(types, sixty)
            src.names = self._names(kind, set(types))
        elif kind == "pt104":
            modes = {i + 1: c.currentData() for i, c in enumerate(self.pt) if c.currentData()}
            port = self.port.currentText().strip()
            if not modes or not port:
                raise ValueError("Pick a COM port and turn on at least one channel")
            src = PicoPT104Serial(port, modes, sixty)
            src.names = self._names(kind, set(modes))
        elif kind == "sim_tc08":
            src = SimulatedTC08()
            src.names = self._names(kind)
        else:
            modes = {i + 1: c.currentData() for i, c in enumerate(self.pt_sim)
                     if c.currentData()}
            if not modes:
                raise ValueError("Turn on at least one channel")
            src = simulated_pt104(modes=modes)
            src.names = self._names(kind, set(modes))
        return src


class LoggersDialog(QDialog):
    def __init__(self, parent, hub: ProbeHub, include_sim: bool, used_ports_fn):
        super().__init__(parent)
        self.hub, self.include_sim, self.used_ports_fn = hub, include_sim, used_ports_fn
        self.setWindowTitle("Probe loggers")
        self.resize(520, 300)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Pico loggers are shared by all dry-block tabs. Choose which "
                           "channels each tab shows on its 'Probes / channels' tab."))
        self.list = QListWidget()
        v.addWidget(self.list)
        h = QHBoxLayout()
        b = QPushButton("Add...")
        b.clicked.connect(self._add)
        h.addWidget(b)
        self.btn_edit = QPushButton("Edit...")
        self.btn_edit.setToolTip("Change channel types, COM port or mains frequency "
                                 "(you can also double-click a logger)")
        self.btn_edit.clicked.connect(self._edit)
        h.addWidget(self.btn_edit)
        b = QPushButton("Remove")
        b.clicked.connect(self._remove)
        h.addWidget(b)
        h.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.accept)
        h.addWidget(bb)
        v.addLayout(h)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.itemDoubleClicked.connect(lambda _: self._edit())
        hub.channels_changed.connect(self._fill)
        self._fill()

    def _fill(self):
        row = self.list.currentRow()
        self.list.clear()
        for src in self.hub.sources():
            names = self.hub._names.get(src)
            self.list.addItem(f"{src.describe()}  -  "
                              f"{', '.join(names) if names else 'opening / not open'}")
        if self.list.count():
            self.list.setCurrentRow(min(max(row, 0), self.list.count() - 1))

    def _add(self):
        dlg = AddLoggerDialog(self, self.include_sim, self.used_ports_fn())
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            src = dlg.make_source()
            self._check_names(src, None)
        except ValueError as e:
            QMessageBox.warning(self, "Add probe logger", str(e))
            return
        self.hub.add(src)
        self._fill()

    def _check_names(self, src, replacing):
        """Channel names must be unique across all loggers and the master probe."""
        taken = {"Master probe", "block"}
        for other in self.hub.sources():
            if other is not replacing:
                taken |= set(self.hub._names.get(other) or [])
                taken |= {n for n in getattr(other, "names", {}).values()}
        clash = [n for n in src.names.values() if n in taken]
        if clash:
            raise ValueError(f"'{clash[0]}' is already used by another channel. "
                             "Give it a different name.")

    def _edit(self):
        i = self.list.currentRow()
        srcs = self.hub.sources()
        if not 0 <= i < len(srcs):
            QMessageBox.information(self, "Probe loggers", "Pick a logger in the list first.")
            return
        old = srcs[i]
        own = {getattr(old, "port", "")}
        dlg = AddLoggerDialog(self, self.include_sim, self.used_ports_fn() - own, source=old)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            new = dlg.make_source()
            self._check_names(new, old)
        except ValueError as e:
            QMessageBox.warning(self, "Edit probe logger", str(e))
            return
        self.hub.replace(old, new)
        self._fill()
        self.list.setCurrentRow(self.list.count() - 1)

    def _remove(self):
        i = self.list.currentRow()
        srcs = self.hub.sources()
        if 0 <= i < len(srcs):
            self.hub.remove(srcs[i])
            self._fill()

