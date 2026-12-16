"""Guided EURAMET cg-13 block characterisation test window (one per dry-block tab)."""

from __future__ import annotations

import os
import time
from datetime import datetime

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QProgressBar, QPushButton,
                               QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..characterise import (BUDGET_ROWS, LAYOUTS, BlockTest, BlockTestConfig, PointPlan,
                            Well, default_layout, default_points, export_xlsx)

MASTER = "Master probe"
TESTS = [("stability", "Stability"), ("axial", "Axial"), ("wells", "Well-to-well"),
         ("loading", "Loading")]


def _f(v, nd=3, sign=False):
    if v is None:
        return "-"
    return f"{v:+.{nd}f}" if sign else f"{v:.{nd}f}"


class BlockTestWindow(QWidget):
    def __init__(self, panel, parent=None):
        super().__init__(parent, Qt.Window)
        self.panel = panel
        self.settings = panel.settings
        self.test: BlockTest | None = None
        self.cfg: BlockTestConfig | None = None
        self.raw: list[tuple] = []
        self._t_start = 0.0
        self.started = ""
        self.saved_path = ""
        self._last = {}
        self.setWindowTitle(f"Guided block test (EURAMET cg-13) - {panel.device_name}")
        self.resize(1000, 720)
        v = QVBoxLayout(self)
        self.stack = QStackedWidget()
        v.addWidget(self.stack)
        self.stack.addWidget(self._build_setup())
        self.stack.addWidget(self._build_run())
        self.stack.addWidget(self._build_results())
        panel.sample.connect(self._on_sample)

    # ================================================================ setup
    def _build_setup(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        intro = QLabel(
            "<b>Block characterisation to EURAMET cg-13.</b> The app steps through your "
            "temperature points, sets the block, waits for it to settle, and tells you when "
            "to move the test probe. Every result is the test probe <i>minus</i> the "
            "reference, so slow drift of the block cancels out. Use a probe with a short "
            "sensing element for the test probe (a PT100 on the PT-104 is best; a type K on "
            "the TC-08 works but is noisier). At the end the results are saved to Excel, "
            "with a sheet laid out like the 'Inputs' rows of the uncertainty budget workbook.")
        intro.setWordWrap(True)
        v.addWidget(intro)

        top = QHBoxLayout()
        v.addLayout(top, 1)

        # --- left: probes and wells
        g = QGroupBox("Probes and wells")
        f = QFormLayout(g)
        self.cmb_layout = QComboBox()
        for name in LAYOUTS:
            self.cmb_layout.addItem(name)
        f.addRow("Insert", self.cmb_layout)
        self.tbl_wells = QTableWidget(0, 3)
        self.tbl_wells.setHorizontalHeaderLabels(["Well", "Ø mm", "Depth mm"])
        self.tbl_wells.verticalHeader().setVisible(False)
        self.tbl_wells.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_wells.setMaximumHeight(210)
        f.addRow(self.tbl_wells)
        self.cmb_ref = QComboBox()
        f.addRow("Reference reading", self.cmb_ref)
        self.cmb_ref_well = QComboBox()
        f.addRow("Reference probe is in", self.cmb_ref_well)
        self.cmb_probe = QComboBox()
        f.addRow("Test probe channel", self.cmb_probe)
        self.cmb_mwell = QComboBox()
        f.addRow("Measuring well", self.cmb_mwell)
        hint = QLabel("Measuring well: where the test probe sits for stability, axial and "
                      "loading. Usually the well you calibrate in most. The reference "
                      "probe's well is left out of the well-to-well tour.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555")
        f.addRow(hint)
        top.addWidget(g, 1)

        # --- right: points and timings
        rv = QVBoxLayout()
        g = QGroupBox("Temperature points (tick the tests to run at each)")
        gv = QVBoxLayout(g)
        self.tbl_pts = QTableWidget(0, 1 + len(TESTS))
        self.tbl_pts.setHorizontalHeaderLabels(["°C"] + [t[1] for t in TESTS])
        self.tbl_pts.verticalHeader().setVisible(False)
        self.tbl_pts.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_pts.setSelectionBehavior(QAbstractItemView.SelectRows)
        gv.addWidget(self.tbl_pts)
        h = QHBoxLayout()
        b = QPushButton("Add point")
        b.clicked.connect(lambda: self._add_point(PointPlan(0.0)))
        h.addWidget(b)
        b = QPushButton("Remove")
        b.clicked.connect(self._remove_point)
        h.addWidget(b)
        b = QPushButton("Usual points")
        b.setToolTip("Your general calibration temperatures that fit this block's range")
        b.clicked.connect(self._usual_points)
        h.addWidget(b)
        h.addStretch(1)
        gv.addLayout(h)
        note = QLabel("cg-13 asks for axial and well-to-well at least at the highest and "
                      "lowest temperatures of the range, and loading at the highest.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#555")
        gv.addWidget(note)
        rv.addWidget(g, 1)

        g = QGroupBox("Timing")
        gl = QGridLayout(g)

        def dspin(lo, hi, val, dec, suffix):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setDecimals(dec)
            s.setValue(val)
            s.setSuffix(suffix)
            return s
        st = self.settings
        self.sp_stab = dspin(0.5, 240, float(st.value("bt/stab_min", 30)), 1, " min")
        self.sp_avg = QSpinBox()
        self.sp_avg.setRange(5, 1800)
        self.sp_avg.setValue(int(st.value("bt/avg_s", 60)))
        self.sp_avg.setSuffix(" s")
        self.sp_bband = dspin(0.001, 5, float(st.value("bt/bband", 0.05)), 3, " °C")
        self.sp_bmin = dspin(0.5, 120, float(st.value("bt/bmin", 10)), 1, " min")
        self.sp_pband = dspin(0.001, 5, float(st.value("bt/pband", 0.02)), 3, " °C")
        self.sp_pmin = dspin(0.5, 60, float(st.value("bt/pmin", 3)), 1, " min")
        self.ed_heights = QLineEdit(str(st.value("bt/heights", "20, 40")))
        rows = [("Stability record", self.sp_stab, "Readings averaged", self.sp_avg),
                ("Block settled: ref within ±", self.sp_bband, "for", self.sp_bmin),
                ("Probe settled: probe-ref within ±", self.sp_pband, "for", self.sp_pmin)]
        for r, (a, wa, b_, wb) in enumerate(rows):
            gl.addWidget(QLabel(a), r, 0)
            gl.addWidget(wa, r, 1)
            gl.addWidget(QLabel(b_), r, 2)
            gl.addWidget(wb, r, 3)
        gl.addWidget(QLabel("Axial heights above the bottom (mm)"), 3, 0, 1, 2)
        gl.addWidget(self.ed_heights, 3, 2, 1, 2)
        tip = QLabel("For a TC-08 thermocouple, widen 'probe settled' to about ±0.05 °C.")
        tip.setStyleSheet("color:#555")
        gl.addWidget(tip, 4, 0, 1, 4)
        rv.addWidget(g)
        top.addLayout(rv, 1)

        h = QHBoxLayout()
        h.addWidget(QLabel("Notes"))
        self.ed_notes = QLineEdit()
        self.ed_notes.setPlaceholderText("e.g. test probe ID, operator, insert serial")
        h.addWidget(self.ed_notes, 1)
        self.btn_start = QPushButton("▶ Start test")
        self.btn_start.setStyleSheet("font-weight:bold;padding:6px 16px")
        self.btn_start.clicked.connect(self._start)
        h.addWidget(self.btn_start)
        v.addLayout(h)

        # fill
        layout = self.settings.value(f"bt/layout/{self.panel.port}", "", str) or \
            default_layout(self.panel.info.model_guess or "", self.panel.port)
        i = self.cmb_layout.findText(layout)
        self.cmb_layout.setCurrentIndex(max(0, i))
        self.cmb_layout.currentIndexChanged.connect(self._layout_changed)
        self._layout_changed()
        self.refresh_channels()
        self.cmb_ref.currentIndexChanged.connect(self._ref_changed)
        self._ref_changed()
        return w

    def _ref_changed(self):
        # the controller's own sensor isn't in a well; an external reference usually is
        if self.cmb_ref.currentData() == "block":
            self.cmb_ref_well.setCurrentIndex(0)
        elif self.cmb_ref_well.currentIndex() == 0 and self.cmb_ref_well.count() > 1:
            wells = self._wells()
            big = max(wells, key=lambda x: x.diameter_mm)
            self.cmb_ref_well.setCurrentIndex(self.cmb_ref_well.findData(big.name))

    def _layout_changed(self):
        wells = LAYOUTS[self.cmb_layout.currentText()]
        self.tbl_wells.setRowCount(len(wells))
        for r, wl in enumerate(wells):
            for c, val in enumerate((wl.name, f"{wl.diameter_mm:g}", f"{wl.depth_mm:g}")):
                self.tbl_wells.setItem(r, c, QTableWidgetItem(val))
        self._fill_well_combos()
        self._usual_points()

    def _wells(self) -> list[Well]:
        out = []
        for r in range(self.tbl_wells.rowCount()):
            try:
                name = self.tbl_wells.item(r, 0).text().strip()
                d = float(self.tbl_wells.item(r, 1).text())
                depth = float(self.tbl_wells.item(r, 2).text())
            except (AttributeError, ValueError):
                continue
            if name:
                out.append(Well(name, d, depth))
        return out

    def _fill_well_combos(self):
        wells = self._wells()
        self.cmb_mwell.clear()
        self.cmb_ref_well.clear()
        self.cmb_ref_well.addItem("Not in a well (built-in sensor)", "")
        for wl in wells:
            self.cmb_mwell.addItem(wl.label(), wl.name)
            self.cmb_ref_well.addItem(wl.label(), wl.name)
        # sensible defaults: test probe in the first small well, reference in the largest
        if wells:
            big = max(wells, key=lambda x: x.diameter_mm)
            self.cmb_ref_well.setCurrentIndex(self.cmb_ref_well.findData(big.name))
            self.cmb_mwell.setCurrentIndex(0)

    def refresh_channels(self):
        names = self.panel._available_channels()
        cur_ref, cur_probe = self.cmb_ref.currentData(), self.cmb_probe.currentData()
        self.cmb_ref.clear()
        self.cmb_ref.addItem("Block (controller)", "block")
        for n in names:
            self.cmb_ref.addItem(n, n)
        self.cmb_probe.clear()
        for n in names:
            if n != MASTER:
                self.cmb_probe.addItem(n, n)
        if self.cmb_probe.count() == 0:
            self.cmb_probe.addItem("(add a Pico logger first: 🌡 Probe loggers...)", "")
        ref = cur_ref or (MASTER if MASTER in names else "block")
        self.cmb_ref.setCurrentIndex(max(0, self.cmb_ref.findData(ref)))
        if cur_probe:
            self.cmb_probe.setCurrentIndex(max(0, self.cmb_probe.findData(cur_probe)))
        else:     # prefer a PT-104 channel
            for i in range(self.cmb_probe.count()):
                if "PT-104" in (self.cmb_probe.itemData(i) or ""):
                    self.cmb_probe.setCurrentIndex(i)
                    break

    def _add_point(self, p: PointPlan):
        r = self.tbl_pts.rowCount()
        self.tbl_pts.insertRow(r)
        it = QTableWidgetItem(f"{p.temperature:g}")
        self.tbl_pts.setItem(r, 0, it)
        for c, (attr, _) in enumerate(TESTS, 1):
            cb = QTableWidgetItem()
            cb.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            cb.setCheckState(Qt.Checked if getattr(p, attr) else Qt.Unchecked)
            self.tbl_pts.setItem(r, c, cb)

    def _remove_point(self):
        rows = sorted({i.row() for i in self.tbl_pts.selectedIndexes()}, reverse=True)
        for r in rows or [self.tbl_pts.rowCount() - 1]:
            if r >= 0:
                self.tbl_pts.removeRow(r)

    def _usual_points(self):
        self.tbl_pts.setRowCount(0)
        pts = default_points(self.cmb_layout.currentText())
        if not pts:
            return
        lo, hi = min(pts), max(pts)
        for T in pts:
            end = T in (lo, hi)
            self._add_point(PointPlan(T, stability=True, axial=end, wells=end,
                                      loading=(T == hi)))

    def _points(self) -> list[PointPlan]:
        pts = []
        for r in range(self.tbl_pts.rowCount()):
            txt = self.tbl_pts.item(r, 0).text() if self.tbl_pts.item(r, 0) else ""
            try:
                T = float(txt.replace("°C", "").strip())
            except ValueError:
                raise ValueError(f"Row {r + 1}: '{txt}' isn't a temperature")
            flags = [self.tbl_pts.item(r, c).checkState() == Qt.Checked
                     for c in range(1, 1 + len(TESTS))]
            pts.append(PointPlan(T, *flags))
        return pts

    def _make_config(self) -> BlockTestConfig:
        heights = []
        for part in self.ed_heights.text().replace(";", ",").split(","):
            if part.strip():
                try:
                    heights.append(float(part))
                except ValueError:
                    raise ValueError(f"Axial height '{part.strip()}' isn't a number")
        if not heights:
            raise ValueError("Give at least one axial height (normally 20, 40)")
        return BlockTestConfig(
            block_name=self.panel.device_name, layout=self.cmb_layout.currentText(),
            wells=self._wells(), measuring_well=self.cmb_mwell.currentData() or "",
            reference_well=self.cmb_ref_well.currentData() or "",
            reference=self.cmb_ref.currentData() or "block",
            probe=self.cmb_probe.currentData() or "", points=self._points(),
            heights_mm=heights, stability_min=self.sp_stab.value(),
            block_settle_band=self.sp_bband.value(), block_settle_min=self.sp_bmin.value(),
            probe_settle_band=self.sp_pband.value(), probe_settle_min=self.sp_pmin.value(),
            average_s=float(self.sp_avg.value()))

    def _start(self):
        if self.panel.runner.running:
            QMessageBox.warning(self, "Block test", "A programmed run is in progress on this "
                                "unit. Stop it first.")
            return
        try:
            cfg = self._make_config()
        except ValueError as e:
            QMessageBox.warning(self, "Block test", str(e))
            return
        errs = cfg.check()
        info = self.panel.info
        if info.sp_low is not None and info.sp_high is not None:
            bad = [p.temperature for p in cfg.points
                   if not info.sp_low <= p.temperature <= info.sp_high]
            if bad:
                errs.append(f"Outside this block's setpoint limits ({info.sp_low:g} to "
                            f"{info.sp_high:g} °C): " + ", ".join(f"{b:g}" for b in bad))
        if errs:
            QMessageBox.warning(self, "Block test", "\n".join(errs))
            return
        st = self.settings
        for k, val in (("stab_min", cfg.stability_min), ("avg_s", cfg.average_s),
                       ("bband", cfg.block_settle_band), ("bmin", cfg.block_settle_min),
                       ("pband", cfg.probe_settle_band), ("pmin", cfg.probe_settle_min),
                       ("heights", self.ed_heights.text())):
            st.setValue(f"bt/{k}", val)
        st.setValue(f"bt/layout/{self.panel.port}", cfg.layout)
        self.cfg = cfg
        self.test = BlockTest(cfg)
        self.raw = []
        self.saved_path = ""
        self._t_start = time.time()
        self.started = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.lst_steps.clear()
        for T, text, _ in self.test.overview():
            self.lst_steps.addItem(QListWidgetItem(f"{T:g} °C   {text}"))
        self.panel.log_event(f"Guided block test started ({len(cfg.points)} points)")
        self.stack.setCurrentIndex(1)
        self._do(self.test.start())

    # ================================================================== run
    def _build_run(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        self.lst_steps = QListWidget()
        self.lst_steps.setWordWrap(True)
        self.lst_steps.setMinimumWidth(330)
        h.addWidget(self.lst_steps, 2)
        v = QVBoxLayout()
        h.addLayout(v, 3)
        self.lbl_point = QLabel()
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        self.lbl_point.setFont(f)
        v.addWidget(self.lbl_point)
        self.lbl_instr = QLabel()
        self.lbl_instr.setWordWrap(True)
        f2 = QFont()
        f2.setPointSize(15)
        self.lbl_instr.setFont(f2)
        self.lbl_instr.setMinimumHeight(140)
        self.lbl_instr.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.lbl_instr.setStyleSheet("padding:10px;border-radius:6px;background:#eef3fb")
        v.addWidget(self.lbl_instr)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        v.addWidget(self.bar)
        self.lbl_detail = QLabel()
        v.addWidget(self.lbl_detail)

        g = QGroupBox("Live")
        gl = QGridLayout(g)
        big = QFont()
        big.setPointSize(16)
        self.live = {}
        for c, (key, title) in enumerate((("pv", "Block"), ("ref", "Reference"),
                                          ("probe", "Test probe"), ("diff", "Probe − ref"))):
            gl.addWidget(QLabel(title), 0, c, Qt.AlignCenter)
            lab = QLabel("-")
            lab.setFont(big)
            lab.setAlignment(Qt.AlignCenter)
            gl.addWidget(lab, 1, c)
            self.live[key] = lab
        v.addWidget(g)

        hb = QHBoxLayout()
        self.btn_cont = QPushButton("✔ Done, continue")
        self.btn_cont.setStyleSheet("font-weight:bold;padding:8px 18px")
        self.btn_cont.clicked.connect(self._continue)
        hb.addWidget(self.btn_cont)
        self.btn_skip = QPushButton("Skip wait")
        self.btn_skip.setToolTip("Stop waiting for settling (or end the stability record "
                                 "now) and carry on. The result is still recorded.")
        self.btn_skip.clicked.connect(self._skip)
        hb.addWidget(self.btn_skip)
        hb.addStretch(1)
        self.btn_abort = QPushButton("Abort")
        self.btn_abort.clicked.connect(self._abort)
        hb.addWidget(self.btn_abort)
        v.addLayout(hb)
        self.lbl_eta = QLabel()
        self.lbl_eta.setStyleSheet("color:#555")
        v.addWidget(self.lbl_eta)
        v.addStretch(1)
        return w

    def is_running(self) -> bool:
        return self.test is not None and not self.test.finished

    def _values(self, r, extras):
        cfg = self.cfg
        ref = r.pv if cfg.reference == "block" else extras.get(cfg.reference)
        return r.pv, ref, extras.get(cfg.probe)

    def _on_sample(self, t, r, extras):
        if not self.is_running():
            return
        pv, ref, probe = self._values(r, extras)
        step = self.test.step
        self.raw.append((datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"),
                         round(t - self._t_start, 1), pv, r.sp, ref, probe,
                         f"{step.point:g} °C: {step.text}" if step else ""))
        if len(self.raw) > 400_000:
            del self.raw[:50_000]
        self._last = {"pv": pv, "ref": ref, "probe": probe,
                      "diff": None if ref is None or probe is None else probe - ref}
        self._do(self.test.update(t, pv, ref, probe))

    def _do(self, actions):
        for kind, val in actions:
            if kind == "setpoint":
                self.panel.send_setpoint(val)
                self.panel.spin_sp.setValue(val)
            elif kind == "alert":
                self.panel.log_event(f"Block test: {val}")
                self.panel.notify_fn(f"{self.panel.device_name}: block test", val,
                                     self.panel.chk_notify.isChecked(),
                                     self.panel.chk_sound.isChecked())
                self.show()
                self.raise_()
                self.activateWindow()
            elif kind == "done":
                self._finished()
                return
        self._show_state()

    def _show_state(self):
        t = self.test
        if t is None:
            return
        for i, (T, text, state) in enumerate(t.overview()):
            it = self.lst_steps.item(i)
            if it is None:
                continue
            it.setForeground(QColor("#888") if state == "done" else QColor("black"))
            it.setBackground(QColor("#fff3b0") if state == "now" else QColor(0, 0, 0, 0))
        if t.index >= 0 and self.lst_steps.item(t.index):
            self.lst_steps.scrollToItem(self.lst_steps.item(t.index),
                                        QAbstractItemView.PositionAtCenter)
        s = t.step
        if s is not None:
            n = [p.temperature for p in self.cfg.points].index(s.point) + 1
            self.lbl_point.setText(f"Point {n} of {len(self.cfg.points)}: {s.point:g} °C")
            self.lbl_instr.setText(("👉 " if s.kind == "prompt" else "⏳ ") + s.text)
            self.lbl_instr.setStyleSheet(
                "padding:10px;border-radius:6px;background:" +
                ("#ffe8a3" if s.kind == "prompt" else "#eef3fb"))
        self.bar.setValue(int(t.progress * 1000))
        self.lbl_detail.setText(t.detail)
        self.btn_cont.setEnabled(t.waiting_for_user)
        self.btn_skip.setEnabled(not t.waiting_for_user and not t.finished)
        for k, lab in self.live.items():
            lab.setText(_f(self._last.get(k), 3, sign=(k == "diff")) +
                        ("" if k == "diff" else " °C"))
        mins = t.remaining_s() / 60
        self.lbl_eta.setText(f"At least {mins // 60:.0f} h {mins % 60:.0f} min to go, plus "
                             f"heating/cooling and your probe moves.")

    def _continue(self):
        if self.test:
            self._do(self.test.user_continue())

    def _skip(self):
        if self.test:
            self.test.skip_wait()
            self.panel.log_event("Block test: wait skipped by user")

    def _abort(self):
        if not self.is_running():
            return
        if QMessageBox.question(self, "Block test", "Abort the block test? Results so far "
                                "are kept and can be saved.") != QMessageBox.Yes:
            return
        self.test.abort()
        self.panel.log_event("Block test aborted")
        self._finished()

    # ============================================================== results
    def _build_results(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.lbl_res = QLabel()
        self.lbl_res.setWordWrap(True)
        v.addWidget(self.lbl_res)
        self.tbl_res = QTableWidget()
        self.tbl_res.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.addWidget(self.tbl_res, 1)
        h = QHBoxLayout()
        b = QPushButton("Save as...")
        b.clicked.connect(self._save_as)
        h.addWidget(b)
        b = QPushButton("Open folder")
        b.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(os.path.dirname(self.saved_path) or self._dir())))
        h.addWidget(b)
        h.addStretch(1)
        b = QPushButton("New test")
        b.clicked.connect(self._new)
        h.addWidget(b)
        v.addLayout(h)
        return w

    def _dir(self) -> str:
        d = os.path.join(self.panel._base_dir(), "block tests")
        os.makedirs(d, exist_ok=True)
        return d

    def _finished(self):
        res = self.test.results()
        self.stack.setCurrentIndex(2)
        cols = [f"{r.temperature:g} °C" for r in res]
        rows = [(label, attr) for label, attr, _ in BUDGET_ROWS]
        self.tbl_res.setColumnCount(len(cols))
        self.tbl_res.setRowCount(len(rows))
        self.tbl_res.setHorizontalHeaderLabels(cols)
        self.tbl_res.setVerticalHeaderLabels([lab for lab, _ in rows])
        for i, (_, attr) in enumerate(rows):
            for j, r in enumerate(res):
                v = getattr(r, attr)
                it = QTableWidgetItem(_f(v, 4))
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl_res.setItem(i, j, it)
        self.tbl_res.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in self.panel.device_name)
        path = os.path.join(self._dir(),
                            f"{name}_block_test_{datetime.now():%Y-%m-%d_%H%M}.xlsx")
        try:
            export_xlsx(path, self.cfg, self.test, self.raw, self.started,
                        self.ed_notes.text())
            self.saved_path = path
            saved = f"Saved to <b>{path}</b>."
        except Exception as e:   # noqa: BLE001 - show any save problem to the user
            saved = f"<span style='color:#c00'>Could not save the results: {e}</span>"
        state = "aborted" if self.test.aborted else "finished"
        self.lbl_res.setText(
            f"<h3>Block test {state}</h3>{saved} All values are °C. The first sheet of the "
            f"workbook, <i>For budget workbook</i>, has these rows in the same order as the "
            f"'Inputs' sheet of the uncertainty budget workbook.")
        self.panel.log_event(f"Block test {state}. {('Results: ' + path) if self.saved_path else ''}")
        self.panel.notify_fn(f"{self.panel.device_name}: block test", f"Block test {state}.",
                             self.panel.chk_notify.isChecked(), self.panel.chk_sound.isChecked())

    def _save_as(self):
        if self.test is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save block test results",
                                              self.saved_path or self._dir(),
                                              "Excel workbook (*.xlsx)")
        if path:
            if not path.lower().endswith(".xlsx"):
                path += ".xlsx"
            export_xlsx(path, self.cfg, self.test, self.raw, self.started,
                        self.ed_notes.text())
            self.saved_path = path

    def _new(self):
        self.test = None
        self.refresh_channels()
        self.stack.setCurrentIndex(0)

    def closeEvent(self, e):
        if self.is_running():
            if not self.panel._closed and QMessageBox.question(
                    self, "Block test", "The block test is running. Abort it and close? "
                    "The results so far are saved.") != QMessageBox.Yes:
                e.ignore()
                return
            self.test.abort()
            self._finished()
        try:
            self.panel.sample.disconnect(self._on_sample)
        except (RuntimeError, TypeError):
            pass
        self.panel.block_test = None
        e.accept()
