# IsoTech Dry Block Controller

A Windows desktop app for IsoTech (Isothermal Technology) **FastCal** and **Venus** dry block calibrators. It connects through a USB-to-RS232 adapter and can:

* find the dry blocks on any COM port automatically,
* read the block temperature, setpoint, working setpoint, output %, setpoint limits and controller ID,
* change the setpoint,
* show a live graph (block temperature, setpoint and stability band),
* tell you when the block is stable: a desktop notification plus a sound, with your own band (e.g. ±0.05 °C) and time (e.g. 5 min),
* run programs such as 0 °C for 20 min, then 50 °C for 20 min, and so on. Each step's dwell can start when the block is stable, when it is in band, or straight away,
* log everything to CSV,
* run several dry blocks at once (one tab each),
* build a **calibration worksheet** (Set Point, Applied, Measured, Deviation) as you go, with your own names for each probe,
* run a **guided EURAMET cg-13 block test** (axial, well-to-well, loading and stability) with Pico probes, and save the results to Excel ready for the uncertainty budget,
* run a **simulator**, so you can try it all with no hardware connected.

---

## 1. Install and run (Windows)

### Installer (recommended)

Download **`IsoTechDryblock-Setup-<version>.exe`** from this repo's **Releases** page and run it. It installs for your Windows user without needing admin rights (the first page also offers *install for all users*). You get Start menu shortcuts for the app, for the **simulator**, and for this read-me, an optional desktop icon, and an entry in *Settings → Apps* to uninstall it. Running a newer installer upgrades the old version in place; your settings, logs and programs are kept.

Windows SmartScreen may warn the first time because the installer isn't code-signed. If it does, click *More info → Run anyway*.

### Portable exe

The same Releases page has **`IsoTechDryblock.exe`**, a single file that runs without installing anything. It starts a little slower than the installed version because it unpacks itself each time.

### Where the builds come from

GitHub's Windows build server builds both on every push: it runs the tests, builds the portable exe and the installer, then installs the app, checks it launches, and uninstalls it again.

* Every push to `main` updates the **Latest build** pre-release.
* A version tag (e.g. `v0.2.0`, which must match `__version__` in `isotech_dryblock/__init__.py`) publishes a numbered release, *IsoTech Dry Block Controller 0.2.0*.
* No git needed for that: on GitHub open **Actions → Build Windows installer and exe → Run workflow**, keep the branch on `main`, tick **Publish a numbered release** and click **Run workflow**. It builds, tests and publishes `v<__version__>`.
* Pull requests build the same files; they are attached to the workflow run as an artifact.

To build them yourself: **`build_exe.bat`** makes `dist\IsoTechDryblock.exe`, and **`build_installer.bat`** makes `dist\IsoTechDryblock-Setup-<version>.exe` (it needs [Inno Setup 6](https://jrsoftware.org/isdl.php) installed as well as Python).

### From source (Python)

1. Install **Python 3.10 or newer** from <https://www.python.org/downloads/windows/>. Tick **"Add python.exe to PATH"** during install.
2. Copy this whole folder somewhere on the PC, e.g. `C:\IsoTechDryblock`.
3. Double-click **`run.bat`**. The first run takes a minute or two because it creates a private Python environment and installs PySide6, pyqtgraph, pyserial and openpyxl. Later runs start straight away.

To try it without hardware, double-click **`run_simulator.bat`** (or use the *simulator* Start menu shortcut if you installed it). It opens a simulated FastCal and a simulated Venus. Use **Sim speed** on the toolbar to make the simulated block heat faster. Stability times and dwell times still run on the real clock, so set short ones (e.g. 0.5 min) for a quick test.

From a command prompt:

```bat
.venv\Scripts\python -m isotech_dryblock            REM normal start
.venv\Scripts\python -m isotech_dryblock --sim      REM simulators appear in Scan
.venv\Scripts\python -m isotech_dryblock --connect COM4   REM skip the scan
```

---

## 2. Wiring

* **Use IsoTech's RS232 lead.** The 4000-series Venus (and the FastCal) have an **RS422** port, not true RS232. The Venus manual says an RS232 port *must* use IsoTech's converter lead (part **ISO-232-432**). The FastCal manual says the same ("For RS232 you must use the Isotech adaptor cable"). Plug: dry block → IsoTech converter lead → USB-RS232 adapter → PC.
* An FTDI-chip USB adapter is the most trouble-free. Check it appears under *Ports (COM & LPT)* in Device Manager.
* The two units can each have their own USB adapter (simplest). The IsoTech daisy-chain lead (ISO-422-422) can also put several on one port, but then each needs a different address.

---

## 3. Using it

1. Click **Scan for dry blocks**. Each COM port is tried with the documented settings first, then a few alternatives. Found units are listed, so tick them and click **Connect selected**. If nothing is found, look at the *Details* box, which shows what was tried on each port, then use **Connect manually** with known settings.
2. Each unit opens in its own tab. Type a **Name** (e.g. "FastCal 1"); it is remembered for that COM port and used in log file names and alerts.
3. **Set temperature**: enter a value and click **Set**. The range is limited to the controller's own setpoint limits, which are read from the unit.
4. **Stability alert**: set the band and time. The criterion is either:
   * *Within band of setpoint*: every reading for the whole time is within ±band of the setpoint.
   * *Not moving*: the readings have spread no more than 2 × band for the whole time, wherever the block settled. Use this if your block settles slightly off the setpoint.

   The status bar shows **OUT OF BAND → SETTLING xx% → STABLE**. When it turns stable, you get a Windows notification and a sound. Use **Test alert** on the toolbar to check you can hear it.
5. **Programmed run**: edit the steps (setpoint, dwell minutes, when the dwell starts, a note). Use **Save...** / **Load...** to keep programs as `.json` files; an example is in `examples/`. Then **Start**. You can **Pause** (the setpoint is held and the dwell timer is frozen), **Skip step** or **Stop**. Tick **At end, set** to send a final safe setpoint when the program ends; otherwise the last setpoint is held. You get a notification when each step's dwell starts and when the program finishes.
6. **Logs**: logs are on by default and saved in `Documents\IsoTech Dryblock\logs\<name>_<date>_<time>.csv`, one row per second. Columns: timestamp, elapsed_s, pv, setpoint, working setpoint, output %, deviation, stable (0/1), program step and events. Click **Data folder...** to change where they go.

---

## 3a. Master probe (channel 2) and probe loggers

**Master probe.** On "Site" models the built-in indicator for the external master probe sits on the same COM port at **address 2**, and the controller is on address 1. Tick **Read master probe (ch2) at address 2** in the Instrument box; the scan ticks it automatically when address 2 answers. The app then reads the controller and the indicator one after the other every second. Both big readings appear on the same screen, along with **Master − block**. The master probe is drawn on the graph and logged to the CSV. Under Stability alert, **Based on** lets you trigger stability, and programmed-run dwells, on the master probe instead of the block.

**Pico loggers.** Click **🌡 Probe loggers... → Add...** on the toolbar:

* **Pico TC-08 (USB):** pick the thermocouple type per channel (Type K is the default for channels 1 to 4). It needs Pico's driver on the PC. Install **PicoSDK (64-bit)** or **PicoLog 6** from picotech.com/downloads. Close PicoLog first, because only one program can open the TC-08 at a time.
* **Pico PT-104, original RS232 model:** pick the COM port and set each channel to PT100, PT1000, 0–500 Ω or 0–10 kΩ. No driver is needed; the app talks to it directly.

To change a logger after adding it (channel types, COM port, mains frequency), select it in **Probe loggers...** and click **Edit...**, or double-click it. The logger is closed and reopened with the new settings.

**Channel names.** In the add / edit dialog each channel has an optional **Name**, e.g. `DUT 1` or the probe's serial number. The name is used everywhere instead of `PT-104 COM7 ch1 (PT100)`: on the graph, in the channel list, the worksheet and the CSV column headings.

Loggers are shared by all tabs. Each tab's **Probes / channels** tab lists every channel with its reading, **− Block** and **− Master**. Tick a channel to graph and log it on that tab. Each ticked channel adds `<channel>_degC` and `<channel>_minus_block_degC` columns to the CSV, and changing the ticks starts a new CSV file. Any channel can also be picked under **Based on** for the stability alert.

### Not confirmed: please check these

* **Indicator registers.** The master-probe reading uses the same Modbus PV register (1) as the controller, at address 2. If it reads wrong or not at all, tell me what the Events tab shows.
* **PT-104 (RS232).** This is built from Pico's PT-104 User's Guide: 2400 baud 8N1, powered from RTS (+) and DTR (−), and readings streamed in 5-byte blocks. Two details are undocumented:
  * The byte order of the calibration values. The app picks the order that gives a sensible reference resistance, and it logs the values on the Events tab.
  * The position of the mains-frequency bit. The two manual issues disagree.

  Some USB-RS232 adapters can't supply enough power on RTS/DTR. If the PT-104 isn't found, try an FTDI-based adapter.
* **TC-08.** This uses Pico's documented driver functions, but it hasn't been run against a real unit.

## 3b. Guided block test (EURAMET cg-13)

Click **🧪 Block test (cg-13)...** on the toolbar to characterise the block in the current tab. It works through the measurements that EURAMET cg-13 asks for, and the uncertainty budget needs:

| Measurement | How the test does it | Result |
|---|---|---|
| **Stability** (cg-13 3.5) | Logs the reference for 30 min (adjustable) | Half the max − min range |
| **Axial homogeneity** (cg-13 3.2) | Test probe at the bottom of the measuring well, lifted 20 mm, 40 mm, then back to the bottom | Largest change from the bottom reading |
| **Immersion / stem conduction** (cg-13 4.3) | Taken from the 20 mm lift | Change at 20 mm |
| **Well-to-well** (cg-13 3.3) | Test probe moved through every other well, then back | Largest − smallest |
| **Loading effect** (cg-13 3.4) | Other wells empty, then all filled with probes | The change |

Every reading is the test probe **minus the reference**, averaged over 60 s, so slow drift of the block cancels out.

**Setting up**

* **Insert:** the Venus 6-hole insert (2 × 4.5, 2 × 6.4, 8.0 and 9.5 mm, all 157 mm deep) and the FastCal standard insert (2 × 4.5, 6.5 and 8.0 mm, 140 mm deep) are built in. You can edit the table if an insert differs.
* **Reference reading:** the master probe (channel 2 of a Site model), the block's own controller reading, or any Pico channel. Say which well the reference probe is in, and that well is left out of the well-to-well tour.
* **Test probe:** a channel on the Pico PT-104 (best: a PT100 with a short sensing element) or the TC-08 (type K works, but it is noisier, so widen *Probe settled* to about ±0.05 °C).
* **Points:** *Usual points* fills in your general temperatures that fit the block (Venus −20, −10, 0, 50, 100 °C; FastCal 50 to 500 °C). By default axial and well-to-well run at the lowest and highest points, loading at the highest, and stability at all of them. Tick or untick as you like.

**Running it.** The app sets each temperature, waits until the reference has settled, then shows what to do next in a yellow box (and sends a notification with a sound), e.g. *"lift the test probe 20 mm off the bottom of well A"*. Do it, click **Done, continue**, and it waits for the probe to settle, then measures. **Skip wait** moves on without waiting for settling. Don't use the programmed run or change the setpoint by hand while a test runs.

**Results** are saved automatically to `Documents\IsoTech Dryblock\block tests\<name>_block_test_<date>.xlsx`:

* **For budget workbook:** the five block rows of the *Inputs* sheet of `Dry_block_uncertainty_budgets.xlsx` (stem conduction, well-to-well, axial, loading, stability), with the same labels and in the same order, one column per temperature. Copy them into the Venus (Block 1) or Fast-Cal (Block 2) rows under the matching points. Where a budget point wasn't measured, use the nearest higher point or the largest value.
* **Summary:** the setup, plus every result per point, including probe − reference in each well.
* **Measurements:** each averaged reading (mean, SD, min, max).
* **Raw data:** every reading, once a second, labelled with the step.

Try it with the simulator first: include simulators, connect the simulated Venus, add a *Simulated PT-104* under Probe loggers, and set short times (0.5 min). The simulated block has no real gradients, so the results will be near zero.

## 3c. Calibration worksheet

Each block's tab has a **Calibration worksheet** tab laid out like the certificate worksheet: one row per set point with **Set Points**, **Applied**, **Measured** and **Deviation** (Deviation = Measured − Applied).

* Pick **Applied** (normally the master probe) and **Measured** (the unit under test, e.g. `DUT 1`).
* **📌 Capture point** averages every reading over the last 60 s (adjustable) and adds a row. With *Capture at the end of each programmed dwell* ticked, a programmed run captures each step automatically. The Events tab warns if the block wasn't stable when a point was captured.
* Every channel is captured at once, so switch **Measured** to see the same points for each DUT.
* For a dial or digital thermometer read by eye, click **Add hand-read thermometer...**, capture each point as usual, and type its reading into the yellow Measured cell.
* **Decimals** sets how many places are shown (e.g. 2 as on the certificate, or 0/1 for a dial).
* **Copy** puts the table on the clipboard. The worksheet saves itself after every change to `Documents\IsoTech Dryblock\worksheets\<name>_worksheet_<date>.xlsx`, with one sheet per DUT in the certificate layout plus an *All readings* sheet with every average and its SD.

## 4. Protocol details: what is confirmed and what you need to check

I could not get IsoTech's comms technical note; the manuals say it is in their online document library. So parts of the protocol come from the standard Eurotherm documentation. The controller inside these blocks is a Eurotherm, and the Venus manual credits Eurotherm for the controller section.

**Confirmed from the IsoTech manuals**

| Item | Source |
|---|---|
| Venus 4000 series uses the **Modbus** protocol | Venus 4951 Basic & Site manual |
| 9600 baud, no parity | Venus manual, Appendix 1 (comms config) |
| Controller address 1 (default), indicator address 2 | Venus manual |
| RS422 port, needs IsoTech RS232 converter lead (ISO-232-432) | Venus and FastCal manuals |
| FastCal controller has a comms address, default 1, and needs the IsoTech RS232 lead | FastCal manual |

**Not confirmed. Please check these on your units:**

1. **FastCal protocol.** I could not read the FastCal manual's "Protocol" page. I've assumed it is Modbus like the Venus. If the scan doesn't find it, the app also tries Eurotherm **EI-Bisynch** (an ASCII protocol, 7 data bits, even parity). The Details box in the scan dialog shows exactly what was tried.
2. **Data bits / stop bits.** These are assumed to be 8 data bits and 1 stop bit for Modbus. The manual only gives baud and parity.
3. **Modbus parameter addresses.** These are the standard Eurotherm 2000-series ones: PV = 1, target setpoint = 2, output = 3, working setpoint = 5, setpoint ramp rate = 35, setpoint high/low limits = 111/112, instrument ID = 122, decimal places = 525.
4. **Full-resolution values.** The app first reads temperatures as IEEE floats from Eurotherm's float area (address 0x8000 + 2 × parameter). If the controller refuses, it falls back to whole numbers scaled by the decimal-places setting. The Venus comms config shows "Comms Resolution = FULL", which suggests the float area will work.
5. **EI-Bisynch mnemonics** (only used if the scan falls back to them): PV, SL (setpoint), OP, II.
6. **Venus "Advanced" models** (the touch-screen Europa/Venus/Calisto) talk over **Ethernet**, not RS232. This app is for the 4000-series Basic/Site units with the RS422/RS232 port.
7. **Site models with a built-in indicator** have the indicator at address 2. The app reads it as the master probe; see section 3a.

**Quick check, about 2 minutes per unit:**

1. Connect and compare the app's block temperature and setpoint with the front panel. They should match to the last digit shown.
2. Set a setpoint 1 °C away from the current one and check the front panel follows.
3. Look at the *Controller* line, which shows the Eurotherm model code, e.g. 2132 or 2216. If it reports something odd, tell me what it shows.

If anything doesn't match, the settings to change are near the top of `isotech_dryblock/protocol.py` (parameter numbers) and `isotech_dryblock/detect.py` (`DEFAULT_PROBES`, the baud/parity/address list the scan tries).

**Note:** Eurotherm controllers save setpoint changes to non-volatile memory. Normal use, including programs, is fine. Just don't script a setpoint change every second for days on end.

---

## 5. Project layout

```
isotech_dryblock/
  protocol.py      Modbus RTU + EI-Bisynch drivers (Eurotherm parameters)
  detect.py        COM port scan / probe
  simulator.py     fake serial port with a thermal model (answers real Modbus/Bisynch frames)
  stability.py     stability detection
  characterise.py  guided EURAMET cg-13 block test (pure logic, unit tested) + Excel export
  worksheet.py     calibration worksheet: capture, Set Point/Applied/Measured/Deviation, export
  program.py       programmed-run engine (pure logic, unit tested)
  datalog.py       CSV logging
  notify.py        sound
  probes.py        Pico TC-08 (USB, via usbtc08.dll) and RS232 PT-104 drivers + simulators
  gui/             PySide6 + pyqtgraph user interface (probe_hub.py = shared Pico loggers,
                   block_test.py = guided block test window)
tests/             pytest tests (run: python -m pytest tests)
examples/          example program
installer/         Inno Setup script for the Windows installer
assets/            app icon (tools/make_icon.py draws it)
```
