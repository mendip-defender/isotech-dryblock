"""One tab per connected dry block: readings, setpoint, graph, stability, program."""

from __future__ import annotations

import os
import time
from datetime import datetime

import pyqtgraph as pg
from PySide6.QtCore import QMetaObject, QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
                               QSpinBox, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from ..datalog import CsvLogger
from ..detect import ProbeConfig
from ..program import START_LABELS, START_MODES, Program, ProgramRunner, Step
from ..protocol import InstrumentInfo, Reading
from ..stability import StabilityConfig, StabilityMonitor
from .worker import DeviceWorker
from .worksheet_tab import WorksheetTab

MASTER = "Master probe"
EXTRA_COLOURS = ["#d9480f", "#2b8a3e", "#862e9c", "#c2255c", "#0b7285", "#e67700",
                 "#5c940d", "#364fc7", "#a61e4d", "#087f5b", "#5f3dc4", "#495057"]
STALE_S = 15.0

SPANS = [("10 min", 600), ("30 min", 1800), ("1 hour", 3600), ("4 hours", 14400),
         ("12 hours", 43200), ("All", 0)]
MAX_POINTS = 200_000


class DevicePanel(QWidget):
    request_sp = Signal(float)
    request_info = Signal()
    request_master = Signal(int)
    title_changed = Signal(object, str)
    sample = Signal(float, object, object)      # t, Reading, {channel: value}

    def __init__(self, port: str, probe: ProbeConfig, name: str, notify, settings: QSettings,
                 hub=None, master_address: int | None = None, parent=None):
        super().__init__(parent)
        self.hub = hub
        if master_address is None:
            master_address = int(settings.value(f"master/{port}", 0))
        self.master_address = master_address
        self.extra_hist: dict[str, list[float]] = {}
        self.extra_curves: dict = {}
        self.channel_rows: dict[str, int] = {}
        self._log_cols: list[str] = []
        self._src_label = "Block"
        self.port, self.probe, self.notify_fn, self.settings = port, probe, notify, settings
        self.device_name = name
        self.info = InstrumentInfo()
        self.last: Reading | None = None
        self.ts: list[float] = []
        self.pvs: list[float] = []
        self.sps: list[float] = []
        self.monitor = StabilityMonitor(self._load_stability())
        self.runner = ProgramRunner()
        self.logger: CsvLogger | None = None
        self._pending_event = ""
        self._closed = False
        self.block_test = None                  # open guided block test window, if any
        self._build_ui()
        self._start_worker()
        self._refresh_channels()
        if hub is not None:
            hub.channels_changed.connect(self._refresh_channels)
        if self.chk_log.isChecked():
            self._start_log()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        root = QHBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        root.addWidget(split)

        # left column ------------------------------------------------------
        left = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(left)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)

        g = QGroupBox("Instrument")
        f = QFormLayout(g)
        self.ed_name = QLineEdit(self.device_name)
        self.ed_name.editingFinished.connect(self._rename)
        f.addRow("Name", self.ed_name)
        self.lbl_conn = QLabel(f"{self.port} - connecting...")
        f.addRow("Link", self.lbl_conn)
        self.lbl_info = QLabel("-")
        self.lbl_info.setWordWrap(True)
        f.addRow("Controller", self.lbl_info)
        hh = QHBoxLayout()
        self.chk_master = QCheckBox("Read master probe (ch2) at address")
        self.chk_master.setToolTip("IsoTech 'Site' models have a built-in indicator for the "
                                   "external master probe on address 2 of the same port.")
        self.spin_master = QSpinBox()
        self.spin_master.setRange(1, 99)
        self.spin_master.setValue(self.master_address or 2)
        self.chk_master.setChecked(bool(self.master_address))
        hh.addWidget(self.chk_master)
        hh.addWidget(self.spin_master)
        hh.addStretch(1)
        f.addRow(hh)
        self.chk_master.toggled.connect(self._master_changed)
        self.spin_master.valueChanged.connect(self._master_changed)
        lv.addWidget(g)

        g = QGroupBox("Readings")
        grid = QGridLayout(g)
        self.lbl_pv = QLabel("--.--- °C")
        big = QFont()
        big.setPointSize(28)
        big.setBold(True)
        self.lbl_pv.setFont(big)
        self.lbl_pv.setAlignment(Qt.AlignCenter)
        cap = QLabel("Block (controller, ch1)")
        cap.setStyleSheet("color:#1f5fbf;font-weight:bold")
        grid.addWidget(cap, 0, 0, 1, 2)
        grid.addWidget(self.lbl_pv, 1, 0, 1, 2)
        self.master_box = QWidget()
        mb = QGridLayout(self.master_box)
        mb.setContentsMargins(0, 0, 0, 0)
        cap = QLabel("Master probe (indicator, ch2)")
        cap.setStyleSheet(f"color:{EXTRA_COLOURS[0]};font-weight:bold")
        mb.addWidget(cap, 0, 0, 1, 2)
        self.lbl_master = QLabel("--.--- °C")
        self.lbl_master.setFont(big)
        self.lbl_master.setAlignment(Qt.AlignCenter)
        mb.addWidget(self.lbl_master, 1, 0, 1, 2)
        mb.addWidget(QLabel("Master − block"), 2, 0)
        self.lbl_master_dev = QLabel("-")
        self.lbl_master_dev.setAlignment(Qt.AlignRight)
        mb.addWidget(self.lbl_master_dev, 2, 1)
        self.master_box.setVisible(bool(self.master_address))
        grid.addWidget(self.master_box, 2, 0, 1, 2)
        self.lbl_state = QLabel("-")
        self.lbl_state.setAlignment(Qt.AlignCenter)
        self.lbl_state.setStyleSheet("padding:4px;border-radius:4px;background:#ddd;font-weight:bold")
        grid.addWidget(self.lbl_state, 3, 0, 1, 2)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        grid.addWidget(self.bar, 4, 0, 1, 2)
        self.vals = {}
        for i, (k, label) in enumerate([("sp", "Setpoint"), ("wsp", "Working setpoint"),
                                        ("dev", "Deviation"), ("spread", "Spread (window)"),
                                        ("out", "Output"), ("inband", "Time in band")]):
            grid.addWidget(QLabel(label), 5 + i, 0)
            lab = QLabel("-")
            lab.setAlignment(Qt.AlignRight)
            grid.addWidget(lab, 5 + i, 1)
            self.vals[k] = lab
        lv.addWidget(g)

        g = QGroupBox("Set temperature")
        h = QHBoxLayout(g)
        self.spin_sp = QDoubleSpinBox()
        self.spin_sp.setDecimals(2)
        self.spin_sp.setRange(-100, 1300)
        self.spin_sp.setSuffix(" °C")
        self.spin_sp.setSingleStep(1.0)
        h.addWidget(self.spin_sp, 1)
        b = QPushButton("Set")
        b.clicked.connect(self._on_set_clicked)
        h.addWidget(b)
        lv.addWidget(g)

        g = QGroupBox("Stability alert")
        f = QFormLayout(g)
        cfg = self.monitor.config
        self.spin_band = QDoubleSpinBox()
        self.spin_band.setDecimals(3)
        self.spin_band.setRange(0.001, 10)
        self.spin_band.setSingleStep(0.01)
        self.spin_band.setPrefix("± ")
        self.spin_band.setSuffix(" °C")
        self.spin_band.setValue(cfg.band)
        f.addRow("Band", self.spin_band)
        self.spin_win = QDoubleSpinBox()
        self.spin_win.setDecimals(1)
        self.spin_win.setRange(0.1, 240)
        self.spin_win.setSuffix(" min")
        self.spin_win.setValue(cfg.window_min)
        f.addRow("For at least", self.spin_win)
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("Within band of setpoint", "setpoint")
        self.cmb_mode.addItem("Not moving (spread ≤ 2×band)", "spread")
        self.cmb_mode.setCurrentIndex(0 if cfg.mode == "setpoint" else 1)
        f.addRow("Criterion", self.cmb_mode)
        self.cmb_src = QComboBox()
        self.cmb_src.addItem("Block (controller)", "block")
        self.cmb_src.currentIndexChanged.connect(self._stability_changed)
        f.addRow("Based on", self.cmb_src)
        self.chk_notify = QCheckBox("Desktop notification")
        self.chk_notify.setChecked(self.settings.value("notify/popup", True, bool))
        self.chk_sound = QCheckBox("Sound")
        self.chk_sound.setChecked(self.settings.value("notify/sound", True, bool))
        hh = QHBoxLayout()
        hh.addWidget(self.chk_notify)
        hh.addWidget(self.chk_sound)
        f.addRow(hh)
        for w in (self.spin_band, self.spin_win):
            w.valueChanged.connect(self._stability_changed)
        self.cmb_mode.currentIndexChanged.connect(self._stability_changed)
        lv.addWidget(g)

        g = QGroupBox("Logging")
        h = QHBoxLayout(g)
        self.chk_log = QCheckBox("Log to CSV")
        self.chk_log.setChecked(self.settings.value("log/enabled", True, bool))
        self.chk_log.toggled.connect(self._toggle_log)
        h.addWidget(self.chk_log)
        b = QPushButton("Open folder")
        b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self._log_dir())))
        h.addWidget(b)
        lv.addWidget(g)
        self.lbl_logfile = QLabel("")
        self.lbl_logfile.setWordWrap(True)
        self.lbl_logfile.setStyleSheet("color:#666;font-size:9pt")
        lv.addWidget(self.lbl_logfile)
        lv.addStretch(1)
        scroll.setMinimumWidth(390)
        split.addWidget(scroll)

        # right column -----------------------------------------------------
        right = QSplitter(Qt.Vertical)
        plotw = QWidget()
        pv_l = QVBoxLayout(plotw)
        pv_l.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(QLabel("Show"))
        self.cmb_span = QComboBox()
        for label, secs in SPANS:
            self.cmb_span.addItem(label, secs)
        self.cmb_span.setCurrentIndex(1)
        self.cmb_span.currentIndexChanged.connect(self._redraw)
        top.addWidget(self.cmb_span)
        self.chk_band = QCheckBox("Show stability band")
        self.chk_band.setChecked(True)
        self.chk_band.toggled.connect(self._redraw)
        top.addWidget(self.chk_band)
        self.chk_follow = QCheckBox("Auto-scale")
        self.chk_follow.setChecked(True)
        top.addWidget(self.chk_follow)
        top.addStretch(1)
        pv_l.addLayout(top)

        pg.setConfigOptions(antialias=True, background="w", foreground="k")
        self.plot = pg.PlotWidget(axisItems={"bottom": pg.DateAxisItem()})
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setLabel("left", "Temperature", units="°C")
        self.plot.addLegend(offset=(10, 10))
        self.plot.setClipToView(True)
        self.plot.setDownsampling(auto=True, mode="peak")
        self.curve_sp = self.plot.plot([], [], name="Setpoint",
                                       pen=pg.mkPen("#888", width=1.5, style=Qt.DashLine))
        self.curve_pv = self.plot.plot([], [], name="Block temperature",
                                       pen=pg.mkPen("#1f5fbf", width=2))
        band_pen = pg.mkPen("#2a9d4b", width=1, style=Qt.DotLine)
        self.curve_hi = self.plot.plot([], [], pen=band_pen)
        self.curve_lo = self.plot.plot([], [], pen=band_pen)
        pv_l.addWidget(self.plot)
        right.addWidget(plotw)

        tabs = QTabWidget()
        tabs.addTab(self._build_program_tab(), "Programmed run")
        self.tbl_ch = QTableWidget(0, 5)
        self.tbl_ch.setHorizontalHeaderLabels(["Channel", "°C", "− Block", "− Master", "Colour"])
        self.tbl_ch.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl_ch.verticalHeader().setVisible(False)
        self.tbl_ch.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_ch.itemChanged.connect(self._channel_toggled)
        chw = QWidget()
        cv = QVBoxLayout(chw)
        cv.addWidget(QLabel("Tick a channel to graph and log it on this tab. Add Pico loggers "
                            "with 'Probe loggers...' on the toolbar."))
        cv.addWidget(self.tbl_ch)
        tabs.addTab(chw, "Probes / channels")
        self.worksheet = WorksheetTab(self)
        tabs.addTab(self.worksheet, "Calibration worksheet")
        self.events = QPlainTextEdit()
        self.events.setReadOnly(True)
        self.events.setMaximumBlockCount(5000)
        tabs.addTab(self.events, "Events")
        right.addWidget(tabs)
        right.setSizes([520, 300])
        split.addWidget(right)
        split.setSizes([400, 1000])

    def _build_program_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Setpoint °C", "Dwell (min)", "Start dwell", "Note"])
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.addWidget(self.tbl)

        h = QHBoxLayout()
        for label, fn in [("Add step", self._add_row), ("Remove", self._remove_row),
                          ("Up", lambda: self._move_row(-1)), ("Down", lambda: self._move_row(1)),
                          ("Load...", self._load_program), ("Save...", self._save_program)]:
            b = QPushButton(label)
            b.clicked.connect(fn)
            h.addWidget(b)
        h.addStretch(1)
        self.chk_end = QCheckBox("At end, set")
        self.spin_end = QDoubleSpinBox()
        self.spin_end.setRange(-100, 1300)
        self.spin_end.setSuffix(" °C")
        self.spin_end.setValue(20.0)
        h.addWidget(self.chk_end)
        h.addWidget(self.spin_end)
        v.addLayout(h)

        h = QHBoxLayout()
        self.btn_start = QPushButton("▶ Start")
        self.btn_pause = QPushButton("⏸ Pause")
        self.btn_skip = QPushButton("⏭ Skip step")
        self.btn_stop = QPushButton("⏹ Stop")
        self.btn_start.clicked.connect(self._prog_start)
        self.btn_pause.clicked.connect(self._prog_pause)
        self.btn_skip.clicked.connect(self._prog_skip)
        self.btn_stop.clicked.connect(self._prog_stop)
        for b in (self.btn_start, self.btn_pause, self.btn_skip, self.btn_stop):
            h.addWidget(b)
        self.lbl_prog = QLabel("Idle")
        self.lbl_prog.setStyleSheet("font-weight:bold")
        h.addWidget(self.lbl_prog, 1)
        v.addLayout(h)
        self._update_prog_buttons()

        # a sensible example to start from
        for sp, dw in [(0, 20), (50, 20)]:
            self._add_row(Step(sp, dw))
        return w

    # -------------------------------------------------------------- worker
    def _start_worker(self):
        self.thread = QThread(self)
        self.worker = DeviceWorker(self.port, self.probe)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.start)
        self.worker.reading.connect(self._on_reading)
        self.worker.info.connect(self._on_info)
        self.worker.error.connect(lambda m: self.log_event(m, error=True))
        self.worker.connected.connect(self._on_connected)
        self.worker.setpoint_written.connect(
            lambda v: self.log_event(f"Setpoint {v:g} °C sent"))
        self.request_sp.connect(self.worker.write_sp)
        self.request_info.connect(self.worker.refresh_info)
        self.thread.finished.connect(self.worker.deleteLater)
        self.request_master.connect(self.worker.set_master)
        self.thread.start()
        self.request_master.emit(self.master_address)

    def shutdown(self):
        self._closed = True
        if self.block_test is not None:
            self.block_test.close()
        self.runner.stop()
        # stop the poll timer inside the worker thread and wait for it
        QMetaObject.invokeMethod(self.worker, "stop", Qt.BlockingQueuedConnection)
        self.thread.quit()
        self.thread.wait(3000)
        if self.logger:
            self.logger.close()
            self.logger = None

    # ------------------------------------------------------------- readings
    def _on_connected(self, ok: bool):
        self.lbl_conn.setText(f"{self.port} ({self.probe.label()}) - "
                              f"{'connected' if ok else 'NO COMMS'}")
        self.lbl_conn.setStyleSheet("" if ok else "color:#c00;font-weight:bold")
        if ok:
            self.log_event(f"Connected on {self.port}, {self.probe.label()}")

    def _on_info(self, info: InstrumentInfo):
        self.info = info
        bits = [info.model_guess or "unknown"]
        if info.sp_low is not None and info.sp_high is not None:
            bits.append(f"SP limits {info.sp_low:g} to {info.sp_high:g} °C")
            self.spin_sp.setRange(info.sp_low, info.sp_high)
            self.spin_end.setRange(info.sp_low, info.sp_high)
        if info.sp_rate:
            bits.append(f"SP ramp {info.sp_rate:g} °C/min")
        if info.decimals is not None and not info.extra.get("float_access"):
            bits.append(f"{info.decimals} dp")
        self.lbl_info.setText(", ".join(bits))

    def _on_reading(self, r: Reading):
        if self._closed:
            return
        first = self.last is None
        self.last = r
        if first and r.sp is not None:
            self.spin_sp.setValue(r.sp)
            self.log_event(f"Current setpoint {r.sp:g} °C, block {r.pv:.3f} °C")
        extras = self._collect_extras(r)
        src = self.cmb_src.currentData() or "block"
        val = r.pv if src == "block" else extras.get(src)
        if val is not None:
            st = self.monitor.update(r.t, val, r.sp)
            self._last_status = st
            # program engine
            if self.runner.running:
                self._do_actions(self.runner.update(r.t, val, r.sp, st,
                                                    self.monitor.config.band))
            if st.just_became_stable and not self.runner.running:
                cfg = self.monitor.config
                self._alert(f"{self.device_name}: {self._src_label} stable at {val:.3f} °C "
                            f"(±{cfg.band:g} °C for {cfg.window_min:g} min)")
        else:
            st = getattr(self, "_last_status", None) or self.monitor.update(r.t, r.pv, r.sp)
        self._show_extras(r, extras)
        self.sample.emit(r.t, r, extras)

        # readouts
        self.lbl_pv.setText(f"{r.pv:.3f} °C")
        self.vals["sp"].setText(_f(r.sp, 2, " °C"))
        self.vals["wsp"].setText(_f(r.working_sp, 2, " °C"))
        self.vals["dev"].setText(_f(st.deviation, 3, " °C", sign=True))
        self.vals["spread"].setText(_f(st.spread, 3, " °C"))
        self.vals["out"].setText(_f(r.output, 1, " %"))
        m, s = divmod(int(st.seconds_in_band), 60)
        self.vals["inband"].setText(f"{m}:{s:02d}")
        self.bar.setValue(int(st.progress * 1000))
        if st.stable:
            self._state("STABLE", "#2a9d4b", "white")
        elif st.in_band:
            self._state(f"SETTLING  {st.progress * 100:.0f}%", "#f0b429", "black")
        else:
            self._state("OUT OF BAND" if self.monitor.config.mode == "setpoint" else "MOVING",
                        "#d9534f", "white")
        self.lbl_prog.setText(self.runner.describe(r.t))
        self._update_prog_buttons()

        # history + log
        self.ts.append(r.t)
        self.pvs.append(r.pv)
        self.sps.append(r.sp if r.sp is not None else float("nan"))
        n = len(self.ts)
        for name, hist in self.extra_hist.items():
            v = extras.get(name)
            hist.append(float("nan") if v is None else v)
            if len(hist) < n:                       # keep aligned with ts
                hist[:0] = [float("nan")] * (n - len(hist))
        if len(self.ts) > MAX_POINTS:
            del self.ts[:10000], self.pvs[:10000], self.sps[:10000]
            for hist in self.extra_hist.values():
                del hist[:10000]
        wanted = self._shown_channels()
        if self.logger and wanted != self._log_cols:
            self.log_event("Channel selection changed - starting a new log file")
            self._start_log()
        if self.logger:
            step = f"{self.runner.index + 1}" if self.runner.running else ""
            self.logger.write(r.t, r.pv, r.sp, r.working_sp, r.output, st.stable, step,
                              self._pending_event, [extras.get(c) for c in self._log_cols])
            self._pending_event = ""
        self._redraw()

    def _state(self, text, bg, fg):
        self.lbl_state.setText(text)
        self.lbl_state.setStyleSheet(
            f"padding:4px;border-radius:4px;background:{bg};color:{fg};font-weight:bold")

    def _redraw(self):
        if not self.ts:
            return
        span = self.cmb_span.currentData()
        i0 = 0
        if span:
            tmin = self.ts[-1] - span
            # bisect for the first visible point
            lo, hi = 0, len(self.ts)
            while lo < hi:
                mid = (lo + hi) // 2
                if self.ts[mid] < tmin:
                    lo = mid + 1
                else:
                    hi = mid
            i0 = lo
        t, pv, sp = self.ts[i0:], self.pvs[i0:], self.sps[i0:]
        self.curve_pv.setData(t, pv)
        self.curve_sp.setData(t, sp, connect="finite")
        band = self.monitor.config.band
        if self.chk_band.isChecked() and self.monitor.config.mode == "setpoint":
            self.curve_hi.setData(t, [s + band for s in sp], connect="finite")
            self.curve_lo.setData(t, [s - band for s in sp], connect="finite")
        else:
            self.curve_hi.setData([], [])
            self.curve_lo.setData([], [])
        shown = set(self._shown_channels())
        for name, hist in self.extra_hist.items():
            curve = self.extra_curves.get(name)
            if curve is None:
                continue
            if name in shown:
                curve.setData(t, hist[i0:], connect="finite")
            else:
                curve.setData([], [])
        if self.chk_follow.isChecked():
            self.plot.enableAutoRange()

    # ------------------------------------------------------------ setpoint
    def _on_set_clicked(self):
        v = self.spin_sp.value()
        if self.block_test_running() and QMessageBox.question(
                self, "Block test running", "A guided block test is running and will be "
                f"disturbed. Set {v:g} °C anyway?") != QMessageBox.Yes:
            return
        if self.runner.running:
            if QMessageBox.question(self, "Program running",
                                    "A programmed run is in progress. Stop it and set "
                                    f"{v:g} °C manually?") != QMessageBox.Yes:
                return
            self._do_actions(self.runner.stop())
        self.send_setpoint(v)

    def send_setpoint(self, v: float):
        self._pending_event = f"setpoint -> {v:g}"
        self.request_sp.emit(float(v))

    # ----------------------------------------------------------- stability
    def _load_stability(self) -> StabilityConfig:
        s = self.settings
        return StabilityConfig(float(s.value("stability/band", 0.05)),
                               float(s.value("stability/window_min", 5.0)),
                               str(s.value("stability/mode", "setpoint")))

    def _stability_changed(self):
        cfg = StabilityConfig(self.spin_band.value(), self.spin_win.value(),
                              self.cmb_mode.currentData())
        self.monitor.set_config(cfg)
        self._last_status = None
        self._src_label = self.cmb_src.currentText().split(" (")[0] if \
            self.cmb_src.currentData() != "block" else "Block"
        self.settings.setValue("stability/band", cfg.band)
        self.settings.setValue("stability/window_min", cfg.window_min)
        self.settings.setValue("stability/mode", cfg.mode)

    def _alert(self, text: str):
        self.log_event(text)
        self._pending_event = (self._pending_event + "; " if self._pending_event else "") + text
        self.notify_fn(self.device_name, text, self.chk_notify.isChecked(),
                       self.chk_sound.isChecked())

    # ------------------------------------------------------------- program
    def _add_row(self, step: Step | None = None):
        if not isinstance(step, Step):
            last = self._row_step(self.tbl.rowCount() - 1) if self.tbl.rowCount() else None
            step = Step((last.setpoint + 50) if last else 0.0, last.dwell_min if last else 20.0,
                        last.start if last else "stable")
        r = self.tbl.rowCount()
        self.tbl.insertRow(r)
        self._set_row(r, step)

    def _set_row(self, r: int, s: Step):
        self.tbl.setItem(r, 0, QTableWidgetItem(f"{s.setpoint:g}"))
        self.tbl.setItem(r, 1, QTableWidgetItem(f"{s.dwell_min:g}"))
        cmb = QComboBox()
        for m in START_MODES:
            cmb.addItem(START_LABELS[m], m)
        cmb.setCurrentIndex(START_MODES.index(s.start))
        self.tbl.setCellWidget(r, 2, cmb)
        self.tbl.setItem(r, 3, QTableWidgetItem(s.note))

    def _row_step(self, r: int) -> Step:
        def num(c):
            it = self.tbl.item(r, c)
            try:
                return float(it.text().replace("°C", "").strip())
            except (AttributeError, ValueError):
                raise ValueError(f"Row {r + 1}: '{it.text() if it else ''}' is not a number")
        cmb = self.tbl.cellWidget(r, 2)
        note = self.tbl.item(r, 3)
        return Step(num(0), num(1), cmb.currentData() if cmb else "stable",
                    note.text() if note else "")

    def _remove_row(self):
        rows = sorted({i.row() for i in self.tbl.selectedIndexes()}, reverse=True)
        for r in rows or [self.tbl.rowCount() - 1]:
            if r >= 0:
                self.tbl.removeRow(r)

    def _move_row(self, d: int):
        r = self.tbl.currentRow()
        if r < 0 or not (0 <= r + d < self.tbl.rowCount()):
            return
        a, b = self._row_step(r), self._row_step(r + d)
        self._set_row(r, b)
        self._set_row(r + d, a)
        self.tbl.selectRow(r + d)

    def current_program(self) -> Program:
        steps = [self._row_step(r) for r in range(self.tbl.rowCount())]
        lo, hi = self.spin_sp.minimum(), self.spin_sp.maximum()
        for i, s in enumerate(steps):
            if s.dwell_min < 0:
                raise ValueError(f"Step {i + 1}: dwell must be ≥ 0")
            if not lo <= s.setpoint <= hi:
                raise ValueError(f"Step {i + 1}: {s.setpoint:g} °C is outside the "
                                 f"instrument's setpoint limits ({lo:g} to {hi:g} °C)")
        return Program(self.device_name, steps,
                       self.spin_end.value() if self.chk_end.isChecked() else None)

    def _load_program(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load program", self._prog_dir(),
                                              "Programs (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as fh:
                p = Program.from_json(fh.read())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Load program", f"Could not load: {e}")
            return
        self.tbl.setRowCount(0)
        for s in p.steps:
            self._add_row(s)
        self.chk_end.setChecked(p.end_setpoint is not None)
        if p.end_setpoint is not None:
            self.spin_end.setValue(p.end_setpoint)

    def _save_program(self):
        try:
            p = self.current_program()
        except ValueError as e:
            QMessageBox.warning(self, "Save program", str(e))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save program",
                                              os.path.join(self._prog_dir(), "program.json"),
                                              "Programs (*.json)")
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(p.to_json())

    def _prog_dir(self) -> str:
        d = os.path.join(self._base_dir(), "programs")
        os.makedirs(d, exist_ok=True)
        return d

    def block_test_running(self) -> bool:
        bt = self.block_test
        return bool(bt is not None and bt.is_running())

    def _prog_start(self):
        if self.block_test_running():
            QMessageBox.warning(self, "Programmed run", "A guided block test is running on "
                                "this unit. Finish or abort it first.")
            return
        if self.runner.state == ProgramRunner.PAUSED:
            self._do_actions(self.runner.resume(time.time()))
            return
        try:
            p = self.current_program()
            if not p.steps:
                raise ValueError("Add at least one step")
        except ValueError as e:
            QMessageBox.warning(self, "Programmed run", str(e))
            return
        self.tbl.setEnabled(False)
        self._do_actions(self.runner.start(p, time.time()))

    def _prog_pause(self):
        self._do_actions(self.runner.pause(time.time()))

    def _prog_skip(self):
        self._do_actions(self.runner.skip(time.time()))

    def _prog_stop(self):
        self._do_actions(self.runner.stop())

    def _do_actions(self, actions):
        for a in actions:
            if a.kind == "set_sp":
                self.send_setpoint(a.value)
                self.spin_sp.setValue(a.value)
            elif a.kind == "notify":
                self._alert(a.text)
            else:
                self.log_event(a.text)
                self._pending_event = (self._pending_event + "; " if self._pending_event
                                       else "") + a.text
                if a.text.endswith("dwell complete"):
                    self.worksheet.on_dwell_complete()
        self._update_prog_buttons()
        self.lbl_prog.setText(self.runner.describe(time.time()))
        self._highlight_step()

    def _highlight_step(self):
        for r in range(self.tbl.rowCount()):
            for c in (0, 1, 3):
                it = self.tbl.item(r, c)
                if it:
                    it.setBackground(QBrush())
        if self.runner.running and self.runner.index < self.tbl.rowCount():
            for c in (0, 1, 3):
                it = self.tbl.item(self.runner.index, c)
                if it:
                    it.setBackground(QColor("#fff3b0"))

    def _update_prog_buttons(self):
        st = self.runner.state
        running = st in (ProgramRunner.APPROACH, ProgramRunner.DWELL)
        self.btn_start.setText("▶ Resume" if st == ProgramRunner.PAUSED else "▶ Start")
        self.btn_start.setEnabled(not running)
        self.btn_pause.setEnabled(running)
        self.btn_skip.setEnabled(self.runner.running)
        self.btn_stop.setEnabled(self.runner.running)
        self.tbl.setEnabled(not self.runner.running)

    # --------------------------------------------------------------- misc
    def _rename(self):
        name = self.ed_name.text().strip() or self.port
        if name != self.device_name:
            self.device_name = name
            self.settings.setValue(f"names/{self.port}", name)
            self.title_changed.emit(self, name)
            if self.logger:
                self._start_log()

    def _base_dir(self) -> str:
        return str(self.settings.value(
            "log/folder", os.path.join(os.path.expanduser("~"), "Documents", "IsoTech Dryblock")))

    def _log_dir(self) -> str:
        d = os.path.join(self._base_dir(), "logs")
        os.makedirs(d, exist_ok=True)
        return d

    def _start_log(self):
        if self.logger:
            self.logger.close()
            if self.logger.rows == 0:           # nothing written yet: don't leave an empty file
                try:
                    os.remove(self.logger.path)
                except OSError:
                    pass
        try:
            self._log_cols = self._shown_channels()
            self.logger = CsvLogger(self._log_dir(), self.device_name, self._log_cols)
            self.lbl_logfile.setText(self.logger.path)
            self.log_event(f"Logging to {self.logger.path}")
        except OSError as e:
            self.logger = None
            self.log_event(f"Cannot open log file: {e}", error=True)

    def _toggle_log(self, on: bool):
        self.settings.setValue("log/enabled", on)
        if on:
            self._start_log()
        elif self.logger:
            self.logger.close()
            self.logger = None
            self.lbl_logfile.setText("")
            self.log_event("Logging stopped")

    # ------------------------------------------------- master probe + probes
    def _master_changed(self):
        addr = self.spin_master.value() if self.chk_master.isChecked() else 0
        self.master_address = addr
        self.settings.setValue(f"master/{self.port}", addr)
        self.master_box.setVisible(bool(addr))
        self.request_master.emit(addr)
        self.log_event(f"Master probe {'on address ' + str(addr) if addr else 'off'}")
        self._refresh_channels()

    def _available_channels(self) -> list[str]:
        names = [MASTER] if self.master_address else []
        if self.hub is not None:
            names += self.hub.channel_names()
        return names

    def _shown_channels(self) -> list[str]:
        out = []
        for name, row in self.channel_rows.items():
            it = self.tbl_ch.item(row, 0)
            if it is not None and it.checkState() == Qt.Checked:
                out.append(name)
        return out

    def _refresh_channels(self, *_):
        names = self._available_channels()
        prev = {n: (self.tbl_ch.item(r, 0).checkState() == Qt.Checked)
                for n, r in self.channel_rows.items() if self.tbl_ch.item(r, 0)}
        self.tbl_ch.blockSignals(True)
        self.tbl_ch.setRowCount(len(names))
        self.channel_rows = {}
        for row, name in enumerate(names):
            it = QTableWidgetItem(name)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            on = prev.get(name, self.settings.value(f"show/{self.port}/{name}", True, bool))
            it.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.tbl_ch.setItem(row, 0, it)
            for c in (1, 2, 3):
                cell = QTableWidgetItem("-")
                cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl_ch.setItem(row, c, cell)
            self.channel_rows[name] = row
            if name not in self.extra_hist:
                self.extra_hist[name] = [float("nan")] * len(self.ts)
            if name not in self.extra_curves:
                colour = EXTRA_COLOURS[len(self.extra_curves) % len(EXTRA_COLOURS)]
                self.extra_curves[name] = self.plot.plot(
                    [], [], name=name, pen=pg.mkPen(colour, width=1.5))
            colour = self.extra_curves[name].opts["pen"].color().name()
            sw = QTableWidgetItem("■■■")
            sw.setForeground(QColor(colour))
            self.tbl_ch.setItem(row, 4, sw)
        self.tbl_ch.blockSignals(False)
        # stability source choices
        cur = self.cmb_src.currentData()
        self.cmb_src.blockSignals(True)
        self.cmb_src.clear()
        self.cmb_src.addItem("Block (controller)", "block")
        for name in names:
            self.cmb_src.addItem(name, name)
        i = self.cmb_src.findData(cur)
        self.cmb_src.setCurrentIndex(max(0, i))
        self.cmb_src.blockSignals(False)
        if i < 0 and cur not in (None, "block"):
            self._stability_changed()
        if getattr(self, "worksheet", None) is not None:
            self.worksheet.refresh_channels()
        self._redraw()

    def _channel_toggled(self, item):
        if item.column() != 0:
            return
        self.settings.setValue(f"show/{self.port}/{item.text()}", item.checkState() == Qt.Checked)
        self._redraw()

    def _collect_extras(self, r: Reading) -> dict:
        extras = {}
        if self.master_address:
            extras[MASTER] = r.master
        if self.hub is not None:
            for name in self.hub.channel_names():
                extras[name] = self.hub.latest(name, max_age=STALE_S)
        return extras

    def _show_extras(self, r: Reading, extras: dict):
        m = extras.get(MASTER)
        if self.master_address:
            self.lbl_master.setText(f"{m:.3f} °C" if m is not None else "--.--- °C")
            self.lbl_master_dev.setText(_f(None if m is None else m - r.pv, 3, " °C", sign=True))
        for name, row in self.channel_rows.items():
            v = extras.get(name)
            self.tbl_ch.item(row, 1).setText(_f(v, 3, ""))
            self.tbl_ch.item(row, 2).setText(_f(None if v is None else v - r.pv, 3, "", sign=True))
            md = None if (v is None or m is None or name == MASTER) else v - m
            self.tbl_ch.item(row, 3).setText(_f(md, 3, "", sign=True))

    def log_event(self, text: str, error: bool = False):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.events.appendPlainText(f"{stamp}  {'ERROR: ' if error else ''}{text}")


def _f(v, nd, unit, sign=False):
    if v is None:
        return "-"
    return f"{v:+.{nd}f}{unit}" if sign else f"{v:.{nd}f}{unit}"
