# PyInstaller spec: one-file windowed exe (the portable download).
#   pyinstaller IsoTechDryblock.spec
# The installer is built from IsoTechDryblock-installer.spec instead.
a = Analysis(
    ["launcher.py"],
    pathex=["."],
    hiddenimports=["serial.tools.list_ports", "pyqtgraph.graphicsItems.DateAxisItem"],
    excludes=["tkinter", "matplotlib", "PyQt5", "PyQt6", "PySide2", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="IsoTechDryblock",
    icon="assets/IsoTechDryblock.ico",
    console=False,
    upx=False,
)
