# PyInstaller spec: one-file windowed exe.  Build with:  pyinstaller IsoTechDryblock.spec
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
    console=False,
    upx=False,
)
