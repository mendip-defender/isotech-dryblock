"""Programmed runs: a list of (setpoint, dwell) steps.

Each step's dwell timer can start:
  * "stable"    - once the stability criterion is met (default),
  * "in_band"   - as soon as the block is within +/-band of the setpoint,
  * "immediate" - as soon as the setpoint has been sent.

The runner is pure logic: feed it readings with ``update`` and carry out the
actions it returns. That keeps it testable without hardware or a GUI.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from .stability import StabilityStatus

START_MODES = ("stable", "in_band", "immediate")
START_LABELS = {"stable": "When stable", "in_band": "When in band", "immediate": "Immediately"}


@dataclass
class Step:
    setpoint: float
    dwell_min: float
    start: str = "stable"
    note: str = ""


@dataclass
class Program:
    name: str = "Program"
    steps: list[Step] = field(default_factory=list)
    end_setpoint: float | None = None   # None = hold last setpoint

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text: str) -> "Program":
        d = json.loads(text)
        steps = [Step(**s) for s in d.get("steps", [])]
        for s in steps:
            if s.start not in START_MODES:
                raise ValueError(f"bad start mode {s.start!r}")
        return cls(d.get("name", "Program"), steps, d.get("end_setpoint"))


@dataclass
class Action:
    kind: str        # 'set_sp' | 'event' | 'notify'
    value: float | None = None
    text: str = ""


class ProgramRunner:
    IDLE, APPROACH, DWELL, PAUSED, DONE = "idle", "approach", "dwell", "paused", "done"

    def __init__(self):
        self.program: Program | None = None
        self.state = self.IDLE
        self.index = -1
        self.dwell_started: float | None = None
        self.dwell_elapsed = 0.0          # accumulated before a pause
        self._paused_from: str | None = None
        self._sent_at: float | None = None

    # --- control ---------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.state in (self.APPROACH, self.DWELL, self.PAUSED)

    @property
    def step(self) -> Step | None:
        if self.program and 0 <= self.index < len(self.program.steps):
            return self.program.steps[self.index]
        return None

    def start(self, program: Program, t: float) -> list[Action]:
        if not program.steps:
            raise ValueError("program has no steps")
        self.program = program
        self.index = -1
        return self._next(t)

    def stop(self) -> list[Action]:
        was = self.running
        self.state = self.IDLE
        return [Action("event", text="Program stopped")] if was else []

    def pause(self, t: float) -> list[Action]:
        if self.state not in (self.APPROACH, self.DWELL):
            return []
        if self.state == self.DWELL and self.dwell_started is not None:
            self.dwell_elapsed += t - self.dwell_started
            self.dwell_started = None
        self._paused_from = self.state
        self.state = self.PAUSED
        return [Action("event", text="Program paused (setpoint held)")]

    def resume(self, t: float) -> list[Action]:
        if self.state != self.PAUSED:
            return []
        self.state = self._paused_from or self.APPROACH
        if self.state == self.DWELL:
            self.dwell_started = t
        return [Action("event", text="Program resumed")]

    def skip(self, t: float) -> list[Action]:
        if not self.running:
            return []
        return [Action("event", text=f"Skipped step {self.index + 1}")] + self._next(t)

    # --- progress --------------------------------------------------------
    def dwell_remaining(self, t: float) -> float | None:
        s = self.step
        if s is None or self.state not in (self.DWELL, self.PAUSED):
            return None
        el = self.dwell_elapsed
        if self.state == self.DWELL and self.dwell_started is not None:
            el += t - self.dwell_started
        if self.state == self.PAUSED and self._paused_from != self.DWELL:
            return None
        return max(0.0, s.dwell_min * 60 - el)

    def describe(self, t: float) -> str:
        if self.state == self.IDLE:
            return "Idle"
        if self.state == self.DONE:
            return "Program complete"
        s = self.step
        n = len(self.program.steps)
        head = f"Step {self.index + 1}/{n}: {s.setpoint:g} °C"
        if self.state == self.APPROACH:
            return f"{head} - waiting ({START_LABELS[s.start].lower()}) before {s.dwell_min:g} min dwell"
        rem = self.dwell_remaining(t)
        rem_txt = f"{int(rem // 60)}:{int(rem % 60):02d} left" if rem is not None else ""
        if self.state == self.PAUSED:
            return f"{head} - PAUSED {rem_txt}"
        return f"{head} - dwelling, {rem_txt}"

    # --- engine ----------------------------------------------------------
    def update(self, t: float, pv: float, sp_read: float | None,
               status: StabilityStatus, band: float) -> list[Action]:
        if self.state not in (self.APPROACH, self.DWELL):
            return []
        s = self.step
        acts: list[Action] = []
        sp_ok = sp_read is None or abs(sp_read - s.setpoint) < 1e-3
        if self.state == self.APPROACH:
            if not sp_ok:
                # controller has not taken the setpoint yet - resend every 10 s
                if self._sent_at is None or t - self._sent_at > 10:
                    self._sent_at = t
                    acts.append(Action("set_sp", s.setpoint))
                return acts
            go = (s.start == "immediate"
                  or (s.start == "in_band" and abs(pv - s.setpoint) <= band)
                  or (s.start == "stable" and status.stable))
            if go:
                self.state = self.DWELL
                self.dwell_started = t
                self.dwell_elapsed = 0.0
                why = {"stable": "stable", "in_band": "in band", "immediate": "started"}[s.start]
                acts.append(Action("notify", text=f"Step {self.index + 1}: {s.setpoint:g} °C {why} - "
                                                  f"dwell {s.dwell_min:g} min started"))
        if self.state == self.DWELL:
            if self.dwell_remaining(t) <= 0:
                acts.append(Action("event", text=f"Step {self.index + 1} dwell complete"))
                acts += self._next(t)
        return acts

    def _next(self, t: float) -> list[Action]:
        self.index += 1
        self.dwell_started = None
        self.dwell_elapsed = 0.0
        self._sent_at = t
        if self.index >= len(self.program.steps):
            self.state = self.DONE
            acts = [Action("notify", text=f"Program '{self.program.name}' complete")]
            if self.program.end_setpoint is not None:
                acts.insert(0, Action("set_sp", self.program.end_setpoint))
            return acts
        s = self.step
        self.state = self.APPROACH
        return [Action("set_sp", s.setpoint),
                Action("event", text=f"Step {self.index + 1}/{len(self.program.steps)}: "
                                     f"setpoint {s.setpoint:g} °C, dwell {s.dwell_min:g} min "
                                     f"({START_LABELS[s.start].lower()})")]
