"""'Calibration worksheet' tab: Set Point / Applied / Measured / Deviation per point."""

from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMessageBox,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..worksheet import (BLOCK, TYPED, Worksheet, capture, display_name, export_xlsx)

MASTER = "Master probe"
HEAD = ["Set Points (°C)", "Applied (°C)", "Measured (°C)", "Deviation (°C)"]


class WorksheetTab(QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.settings = panel.settings
        self.ws = Worksheet()
        self.saved_path = ""
        self._filling = False
        v = QVBoxLayout(self)

        h = QHBoxLayout()
        self.btn_cap = QPushButton("📌 Capture point")
        self.btn_cap.setToolTip("Average every reading over the last N seconds and add a row")
        self.btn_cap.setStyleSheet("font-weight:bold")
        self.btn_cap.clicked.connect(lambda: self.capture_now())
        h.addWidget(self.btn_cap)
        h.addWidget(QLabel("averaged over"))
        self.spin_avg = QSpinBox()
        self.spin_avg.setRange(1, 3600)
        self.spin_avg.setSuffix(" s")
        self.spin_avg.setValue(int(self.settings.value("ws/avg_s", 60)))
        self.spin_avg.valueChanged.connect(lambda x: self.settings.setValue("ws/avg_s", x))
        h.addWidget(self.spin_avg)
        self.chk_auto = QCheckBox("Capture at the end of each programmed dwell")
        self.chk_auto.setChecked(self.settings.value("ws/auto", True, bool))
        self.chk_auto.toggled.connect(lambda on: self.settings.setValue("ws/auto", on))
        h.addWidget(self.chk_auto)
        h.addStretch(1)
        v.addLayout(h)

        h = QHBoxLayout()
        h.addWidget(QLabel("Applied"))
        self.cmb_applied = QComboBox()
        self.cmb_applied.setMinimumWidth(170)
        h.addWidget(self.cmb_applied)
        h.addWidget(QLabel("Measured"))
        self.cmb_measured = QComboBox()
        self.cmb_measured.setMinimumWidth(200)
        h.addWidget(self.cmb_measured)
        b = QPushButton("Add hand-read thermometer...")
        b.setToolTip("For a dial or digital thermometer you read by eye: type its readings "
                     "into the Measured column")
        b.clicked.connect(self._add_typed)
        h.addWidget(b)
        h.addWidget(QLabel("Decimals"))
        self.spin_dp = QSpinBox()
        self.spin_dp.setRange(0, 4)
        self.spin_dp.setValue(int(self.settings.value("ws/dp", 2)))
        self.spin_dp.valueChanged.connect(self._dp_changed)
        h.addWidget(self.spin_dp)
        h.addStretch(1)
        v.addLayout(h)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(HEAD)
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.itemChanged.connect(self._edited)
        v.addWidget(self.tbl, 1)
        foot = QHBoxLayout()
        b = QPushButton("Remove row")
        b.clicked.connect(self._remove)
        foot.addWidget(b)
        b = QPushButton("Clear all")
        b.clicked.connect(self._clear)
        foot.addWidget(b)
        b = QPushButton("Copy")
        b.setToolTip("Copy the table (tab-separated) to paste into Excel or a certificate")
        b.clicked.connect(self._copy)
        foot.addWidget(b)
        b = QPushButton("Save as...")
        b.clicked.connect(self._save_as)
        foot.addWidget(b)
        foot.addStretch(1)
        self.lbl_saved = QLabel()
        self.lbl_saved.setStyleSheet("color:#555")
        foot.addWidget(self.lbl_saved)
        foot.addWidget(QLabel("<b>Deviation: Measured − Applied</b>"))
        v.addLayout(foot)

        self.cmb_applied.currentIndexChanged.connect(self._choice_changed)
        self.cmb_measured.currentIndexChanged.connect(self._choice_changed)
        self.refresh_channels()

    # --------------------------------------------------------------- choices
    def refresh_channels(self):
        live = self.panel._available_channels()
        names = [BLOCK] + live
        for k in self.ws.measured_names():
            if k not in names and not k.startswith(TYPED):
                names.append(k)            # channel no longer present but captured earlier
        typed = [TYPED + n for n in self.ws.typed_names]
        # the user's own choice (saved when they pick one) wins; otherwise pick a default
        cur_a = self.settings.value("ws/applied", "", str)
        cur_m = self.settings.value("ws/measured", "", str)
        self._filling = True
        self.cmb_applied.clear()
        for n in names:
            self.cmb_applied.addItem(display_name(n), n)
        self.cmb_measured.clear()
        for n in [x for x in names if x != BLOCK] + typed + [BLOCK]:
            self.cmb_measured.addItem(display_name(n), n)
        a = cur_a if self.cmb_applied.findData(cur_a) >= 0 else (MASTER if MASTER in names
                                                                  else BLOCK)
        self.cmb_applied.setCurrentIndex(self.cmb_applied.findData(a))
        m = cur_m if self.cmb_measured.findData(cur_m) >= 0 else None
        if m is None:
            m = next((x for x in names if x not in (BLOCK, MASTER, a)), None) or \
                (typed[0] if typed else BLOCK)
        self.cmb_measured.setCurrentIndex(max(0, self.cmb_measured.findData(m)))
        self._filling = False
        self._fill()

    def _choice_changed(self):
        if self._filling:
            return
        self.settings.setValue("ws/applied", self.cmb_applied.currentData() or "")
        self.settings.setValue("ws/measured", self.cmb_measured.currentData() or "")
        self._fill()

    def _dp_changed(self, dp):
        self.settings.setValue("ws/dp", dp)
        self._fill()

    def _add_typed(self):
        name, ok = QInputDialog.getText(self, "Hand-read thermometer",
                                        "Name (e.g. serial number or 'DUT 1'):")
        if not ok:
            return
        try:
            key = self.ws.add_typed(name)
        except ValueError as e:
            QMessageBox.warning(self, "Hand-read thermometer", str(e))
            return
        self.settings.setValue("ws/measured", key)
        self.refresh_channels()
        QMessageBox.information(self, "Hand-read thermometer",
                                "Capture each point as usual, then type the thermometer's "
                                "reading into the Measured column of that row.")

    # ---------------------------------------------------------------- table
    def _fmt(self, v):
        return "" if v is None else f"{v:.{self.spin_dp.value()}f}"

    def _fill(self):
        a, m = self.cmb_applied.currentData(), self.cmb_measured.currentData()
        if a is None or m is None:
            return
        rows = self.ws.rows(a, m)
        typed = m.startswith(TYPED)
        self._filling = True
        self.tbl.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, val in enumerate((r.setpoint, r.applied, r.measured, r.deviation)):
                it = QTableWidgetItem(self._fmt(val))
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                editable = c == 0 or (c == 2 and typed)
                flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                if editable:
                    flags |= Qt.ItemIsEditable
                else:
                    it.setBackground(QColor("#f4f6f8"))
                it.setFlags(flags)
                if c == 2 and typed and val is None:
                    it.setToolTip("Type the thermometer's reading here")
                    it.setBackground(QColor("#fff3b0"))
                self.tbl.setItem(i, c, it)
        self.tbl.setVerticalHeaderLabels([str(r.n) for r in rows])
        self._filling = False

    def _edited(self, item):
        if self._filling:
            return
        r, c = item.row(), item.column()
        txt = item.text().strip().replace("°C", "")
        try:
            val = float(txt) if txt else None
        except ValueError:
            QMessageBox.warning(self, "Worksheet", f"'{item.text()}' isn't a number")
            self._fill()
            return
        if c == 0:
            self.ws.set_setpoint(r, val)
        elif c == 2:
            self.ws.set_typed(r, self.cmb_measured.currentData(), val)
        self._fill()
        self._autosave()

    def _remove(self):
        rows = sorted({i.row() for i in self.tbl.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for r in rows:
            self.ws.remove(r)
        self._fill()
        self._autosave()

    def _clear(self):
        if self.ws.captures and QMessageBox.question(
                self, "Worksheet", "Clear every captured point? (The last saved file is "
                "kept.)") != QMessageBox.Yes:
            return
        self.ws.captures.clear()
        self.saved_path = ""
        self.lbl_saved.setText("")
        self._fill()

    def _copy(self):
        lines = ["\t".join(["#"] + HEAD)]
        for r in range(self.tbl.rowCount()):
            cells = [self.tbl.item(r, c).text() if self.tbl.item(r, c) else ""
                     for c in range(4)]
            lines.append("\t".join([str(r + 1)] + cells))
        QGuiApplication.clipboard().setText("\n".join(lines) + "\n")
        self.panel.log_event("Worksheet copied to the clipboard")

    # -------------------------------------------------------------- capture
    def capture_now(self, note: str = "") -> bool:
        p = self.panel
        if not p.ts:
            QMessageBox.information(self, "Worksheet", "No readings yet.")
            return False
        series = {BLOCK: p.pvs}
        for name in p._available_channels():
            if name in p.extra_hist:
                series[name] = p.extra_hist[name]
        cap = capture(p.ts[-1], float(self.spin_avg.value()), p.ts, series, p.sps)
        cap.note = note
        self.ws.add(cap)
        self.refresh_channels()
        self.tbl.scrollToBottom()
        a = cap.values.get(self.cmb_applied.currentData())
        sp = "-" if cap.setpoint is None else f"{cap.setpoint:g}"
        p.log_event(f"Worksheet point {len(self.ws.captures)} captured at set point {sp} °C"
                    f" (applied {self._fmt(a) or '-'} °C, {cap.seconds:.0f} s average)")
        st = getattr(p, "_last_status", None)
        if st is None or not st.stable:
            p.log_event(f"Worksheet point {len(self.ws.captures)}: the block was not reported "
                        "stable when it was captured", error=True)
        self._autosave()
        return True

    def on_dwell_complete(self):
        if self.chk_auto.isChecked():
            self.capture_now("end of dwell")

    # ----------------------------------------------------------------- save
    def _default_path(self) -> str:
        d = os.path.join(self.panel._base_dir(), "worksheets")
        os.makedirs(d, exist_ok=True)
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in self.panel.device_name)
        return os.path.join(d, f"{name}_worksheet_{datetime.now():%Y-%m-%d_%H%M}.xlsx")

    def _measured_for_export(self) -> list[str]:
        keys = [k for k in self.ws.measured_names()
                if k not in (BLOCK, self.cmb_applied.currentData())]
        return keys or [self.cmb_measured.currentData() or BLOCK]

    def _write(self, path: str):
        export_xlsx(path, self.ws, self.cmb_applied.currentData() or BLOCK,
                    self._measured_for_export(), self.panel.device_name,
                    self.spin_dp.value())

    def _autosave(self):
        if not self.ws.captures:
            return
        try:
            if not self.saved_path:
                self.saved_path = self._default_path()
            self._write(self.saved_path)
            self.lbl_saved.setText(f"Saved: {os.path.basename(self.saved_path)}  ")
            self.lbl_saved.setToolTip(self.saved_path)
        except Exception as e:      # noqa: BLE001 - e.g. file open in Excel
            self.lbl_saved.setText(f"Not saved ({e})  ")

    def _save_as(self):
        if not self.ws.captures:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save worksheet",
                                              self.saved_path or self._default_path(),
                                              "Excel workbook (*.xlsx)")
        if path:
            if not path.lower().endswith(".xlsx"):
                path += ".xlsx"
            try:
                self._write(path)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "Save worksheet", str(e))
                return
            self.saved_path = path
            self.lbl_saved.setText(f"Saved: {os.path.basename(path)}  ")
