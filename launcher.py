"""Entry point for PyInstaller builds (python -m isotech_dryblock also works)."""
import sys

from isotech_dryblock.gui.main_window import main

if __name__ == "__main__":
    sys.exit(main())
