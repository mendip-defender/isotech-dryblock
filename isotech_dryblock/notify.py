"""Desktop notification + sound."""

from __future__ import annotations

import sys
import threading


def play_sound(wav_path: str | None = None, repeats: int = 3) -> None:
    """Play a wav file, or the Windows exclamation sound a few times. Non-blocking."""
    def run():
        try:
            if sys.platform == "win32":
                import winsound
                if wav_path:
                    winsound.PlaySound(wav_path, winsound.SND_FILENAME)
                else:
                    import time
                    for _ in range(repeats):
                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                        time.sleep(0.6)
            else:
                from PySide6.QtWidgets import QApplication
                QApplication.beep()
        except Exception:
            pass
    if sys.platform == "win32":
        threading.Thread(target=run, daemon=True).start()
    else:
        run()
