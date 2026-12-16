"""Global hotkey support using the Win32 RegisterHotKey API (no dependencies).

F12 is registered as a global hotkey. A dedicated hidden thread owns the
message loop and sets a threading.Event when the key is pressed, so the
automation loop can check it between operations.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

MOD_NOREPEAT = 0x4000
VK_F12 = 0x7B
WM_HOTKEY = 0x0312
HOTKEY_ID = 1

user32 = ctypes.windll.user32


class HotkeyManager:
    def __init__(self, vk: int = VK_F12, modifiers: int = MOD_NOREPEAT):
        self.vk = vk
        self.modifiers = modifiers
        self.event = threading.Event()
        self._thread = None
        self._ready = threading.Event()

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        self.event.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self._ready.wait(2)

    def triggered(self) -> bool:
        return self.event.is_set()

    def stop(self):
        self.event.set()  # also unblocks any waiter
        try:
            user32.PostThreadMessageW(self._thread.ident, 0x0010, 0, 0)  # WM_QUIT
        except Exception:
            pass

    def _run(self):
        if not user32.RegisterHotKey(None, HOTKEY_ID, self.modifiers, self.vk):
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.event.set()
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnregisterHotKey(None, HOTKEY_ID)
