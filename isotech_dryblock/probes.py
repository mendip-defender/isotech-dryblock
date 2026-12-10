"""Extra temperature sources (future: Pico TC-08 / PT-104 test probes).

Not wired into the GUI yet. The idea: each dry-block tab can have any number
of ProbeSource objects attached; every poll the tab calls ``read()`` and
  * plots each channel as an extra line on the graph,
  * adds  <channel>_degC  and  <channel>_minus_block_degC  columns to the CSV,
  * can optionally apply the stability check to a chosen channel.

Planned implementations
  * PicoTC08   - via Pico's official SDK (usbtc08.dll) + the picosdk Python wrappers.
  * PicoPT104Serial - the older RS232 PT-104 (Jack's unit). It talks a serial
                 protocol over a COM port rather than the current USB/Ethernet SDK,
                 so it will be a pyserial driver like the dry-block ones. Its
                 command set still needs to be confirmed from the old PT-104
                 manual. Allow ~1 s per channel conversion.
"""

from __future__ import annotations

import random


class ProbeSource:
    name = "probe"

    def open(self) -> None: ...

    def channels(self) -> list[str]:
        raise NotImplementedError

    def read(self) -> dict[str, float | None]:
        """Latest value per channel in degC (None if not available)."""
        raise NotImplementedError

    def close(self) -> None: ...


class SimulatedProbe(ProbeSource):
    """Follows a dry block with a fixed offset and lag - for testing the plumbing."""

    name = "Simulated probe"

    def __init__(self, block_reader, offset=0.02, lag=0.9):
        self.block_reader = block_reader      # callable returning the block PV
        self.offset, self.lag = offset, lag
        self._v = None

    def channels(self):
        return ["SIM1"]

    def read(self):
        pv = self.block_reader()
        self._v = pv if self._v is None else self.lag * self._v + (1 - self.lag) * pv
        return {"SIM1": self._v + self.offset + random.gauss(0, 0.002)}
