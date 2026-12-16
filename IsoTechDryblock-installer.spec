# PyInstaller spec: one-folder build that the Inno Setup installer packs up.
# A folder build starts faster than the one-file exe (nothing to unpack first).
#   pyinstaller --distpath dist/app IsoTechDryblock-installer.spec
#   iscc installer/IsoTechDryblock.iss
a = Analysis(
    ["launcher.py"],
    pathex=["."],
    hiddenimports=["serial.tools.list_ports", "pyqtgraph.graphicsItems.DateAxisItem"],
    excludes=["tkinter", "matplotlib", "PyQt5", "PyQt6", "PySide2", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="IsoTechDryblock",
    icon="assets/IsoTechDryblock.ico",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="IsoTechDryblock", upx=False)
