"""In-process Win32 desktop actions used by the M3 automation.

The old implementation launched a new PowerShell process for every click,
drag and screenshot. Keeping these operations in the Python process removes
that per-call startup cost while preserving the same mouse/keyboard and GDI
screen capture behavior.
"""
from __future__ import annotations

import ctypes
import time
from pathlib import Path

from PIL import ImageGrab


class Desktop:
    def __init__(self):
        u = ctypes.windll.user32
        u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        try:
            u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass
        u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        u.mouse_event.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                                  ctypes.c_uint, ctypes.c_void_p]
        self.user32 = u
        self._clipboard = None

    def move(self, x: int, y: int) -> None:
        self.user32.SetCursorPos(int(x), int(y))

    def click_at(self, x: int, y: int, right: bool = False) -> None:
        self.move(x, y)
        time.sleep(0.12)
        down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
        self.user32.mouse_event(down, 0, 0, 0, None)
        time.sleep(0.06)
        self.user32.mouse_event(up, 0, 0, 0, None)

    def click(self, xy: tuple[int, int], right: bool = False, double: bool = False) -> None:
        x, y = xy
        if double:
            self.click_at(x, y)
            time.sleep(0.10)
            self.click_at(x, y)
        else:
            self.click_at(x, y, right=right)

    def drag(self, a: tuple[int, int], b: tuple[int, int]) -> None:
        x1, y1 = a
        x2, y2 = b
        self.move(x1, y1)
        time.sleep(0.20)
        self.user32.mouse_event(0x0002, 0, 0, 0, None)
        time.sleep(0.15)
        steps = 25
        for i in range(1, steps + 1):
            self.move(int(x1 + (x2 - x1) * i / steps),
                      int(y1 + (y2 - y1) * i / steps))
            time.sleep(0.035)
        time.sleep(0.15)
        self.user32.mouse_event(0x0004, 0, 0, 0, None)

    def screenshot(self, path: Path) -> None:
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        img = ImageGrab.grab(all_screens=False)
        img.save(path, format="PNG")
