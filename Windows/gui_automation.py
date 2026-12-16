"""M3: deterministic Win32 GUI automation for the calibrated Jianying window.

Only supports the exact environment calibrated with the user: 剪映专业版
maximized on a 2560x1600 physical desktop, DPI awareness per-monitor v2.
No UIA/accessibility tree is used because Jianying 11.9 Qt/QML exposes none.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
WINDOW_TITLE = "剪映专业版"
EXPECTED_SCREEN = (2560, 1600)
COORDS = {
    "template_card": (751, 1075),
    "context_replace": (521, 1254),
    "file_name": (255, 700),
    "file_open": (1012, 744),
    "export_button": (2374, 27),
    "export_confirm": (1563, 1264),
    "menu": (154, 26),
    "return_home": (180, 364),
    "segments": [(455, 1176), (755, 1176), (1045, 1176), (1335, 1176),
                 (1625, 1176), (1915, 1176), (2205, 1176)],
}
VK = {"ESC": 0x1B, "ENTER": 0x0D, "A": 0x41, "B": 0x42, "C": 0x43, "V": 0x56, "E": 0x45, "DELETE": 0x2E, "I": 0x49, "Z": 0x5A}
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010


class GuiError(Exception):
    pass


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class User32:
    def __init__(self):
        if not hasattr(ctypes, "windll"):
            raise GuiError("M3 自动化仅支持 Windows。")
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass
        self.api = ctypes.windll.user32
        self.api.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.api.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        self.api.GetForegroundWindow.restype = ctypes.c_void_p
        self.api.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        self.api.FindWindowW.restype = ctypes.c_void_p
        self.api.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        self.api.IsWindowVisible.argtypes = [ctypes.c_void_p]
        self.api.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        self.api.GetSystemMetrics.argtypes = [ctypes.c_int]
        self.api.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.api.mouse_event.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                                         ctypes.c_uint, ctypes.c_void_p]
        self.api.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint,
                                         ctypes.c_void_p]
        self.enum_callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        self.calls: list[tuple[str, object]] = []

    def foreground_title(self) -> str:
        buffer = ctypes.create_unicode_buffer(512)
        self.api.GetWindowTextW(ctypes.c_void_p(self.api.GetForegroundWindow()), buffer, 512)
        return buffer.value

    def find_windows(self, part: str) -> list[int]:
        found: list[int] = []

        def visit(handle, _):
            buffer = ctypes.create_unicode_buffer(512)
            self.api.GetWindowTextW(handle, buffer, 512)
            if part in buffer.value and self.api.IsWindowVisible(handle):
                found.append(int(handle or 0))
            return True

        self.api.EnumWindows(self.enum_callback_type(visit), None)
        return found

    def focus_main(self) -> None:
        windows = self.find_windows(WINDOW_TITLE)
        if not windows:
            raise GuiError("找不到剪映专业版窗口。请先打开剪映并最大化。")
        handle = windows[0]
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-STA", "-File", str(APP_DIR / "activate.ps1")],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(0.8)
        if WINDOW_TITLE not in self.foreground_title() and "JianyingPro" not in self.foreground_title():
            raise GuiError("无法把剪映专业版切到前台。请手动点击剪映窗口后重试。")

    def check_layout(self) -> None:
        self.focus_main()
        width = self.api.GetSystemMetrics(0)
        height = self.api.GetSystemMetrics(1)
        if (width, height) != EXPECTED_SCREEN:
            raise GuiError(f"屏幕分辨率不匹配：当前 {width}x{height}，需要 2560x1600。")
        rect = RECT()
        self.api.GetWindowRect(ctypes.c_void_p(self.find_windows(WINDOW_TITLE)[0]),
                               ctypes.byref(rect))
        if rect.left < -20 or rect.top < -20 or rect.right < width or rect.bottom < height - 120:
            raise GuiError("剪映窗口未最大化，自动化已停止以防误点。")

    def click(self, xy: tuple[int, int], right: bool = False, double: bool = False) -> None:
        x, y = xy
        self.calls.append(("doubleclick" if double else "rightclick" if right else "click", xy))
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(APP_DIR / "click.ps1"), "-X", str(x), "-Y", str(y)]
        if right:
            args.append("-Right")
        if double:
            args.append("-Double")
        subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def drag(self, a: tuple[int, int], b: tuple[int, int]) -> None:
        self.calls.append(("drag", (a, b)))
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(APP_DIR / "drag.ps1"), "-X1", str(a[0]), "-Y1", str(a[1]),
                        "-X2", str(b[0]), "-Y2", str(b[1])],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def key(self, key: str, ctrl: bool = False) -> None:
        if key not in VK:
            raise GuiError(f"不支持的按键：{key}")
        self.calls.append(("key", (key, ctrl)))
        code = VK[key]
        if ctrl:
            self.api.keybd_event(0x11, 0, 0, None)
        self.api.keybd_event(code, 0, 0, None)
        time.sleep(0.05)
        self.api.keybd_event(code, 0, KEYEVENTF_KEYUP, None)
        if ctrl:
            self.api.keybd_event(0x11, 0, KEYEVENTF_KEYUP, None)

    def paste(self, text: str) -> None:
        self.calls.append(("paste", text))
        subprocess.run(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                        "-File", str(APP_DIR / "setclip.ps1"), "-Text", text],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.key("A", ctrl=True)
        self.key("V", ctrl=True)

    def screenshot(self, path: Path) -> None:
        path = path.resolve()
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(APP_DIR / "screenshot.ps1"), "-ImagePath", str(path)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def ocr_lines(self, path: Path, script: str = "ocr.ps1") -> list[tuple[str, int, int]]:
        path = path.resolve()
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PSDefaultParameterValues"] = "*:Encoding=utf8"
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                 "-File", str(APP_DIR / script), "-ImagePath", str(path)],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, text=True, encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = []
        for raw in result.stdout.splitlines():
            parts = raw.split("|")
            if len(parts) >= 3:
                try:
                    lines.append((parts[0], int(parts[1]), int(parts[2])))
                except ValueError:
                    continue
        return lines

    def detect_page(self, path: Path, timeout: float = 8) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.screenshot(path)
            result = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(APP_DIR / "detect_page.ps1"), "-ImagePath", str(path.resolve())],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            page = result.stdout.strip()
            if page in ("HOME", "EDITOR"):
                return page
            time.sleep(0.4)
        raise GuiError("无法识别剪映当前页面，已停止自动操作。")

    def find_card(self, name: str, path: Path, timeout: float = 15) -> tuple[int, int]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.screenshot(path)
            result = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(APP_DIR / "find_card.ps1"), "-ImagePath", str(path.resolve()),
                 "-Name", name],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for raw in result.stdout.splitlines():
                parts = raw.split("|")
                if len(parts) == 3:
                    return int(parts[1]), int(parts[2])
            time.sleep(0.5)
        raise GuiError(f"首页找不到模板草稿卡片「{name}」，停止自动操作。")

    def wait_title(self, title: str, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.foreground_title() == title:
                return
            time.sleep(0.2)
        raise GuiError(f"等待窗口「{title}」超时，当前是「{self.foreground_title()}」。")

    def wait_no_title(self, title: str, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.foreground_title() != title:
                return
            time.sleep(0.2)
        raise GuiError(f"窗口「{title}」没有关闭。")

    def verify_ocr(self, needle: str, path: Path, timeout: float = 6) -> tuple[int, int]:
        script = "ocr_group.ps1" if needle in ("复合片段", "替换片段") else "ocr.ps1"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.screenshot(path)
            for text, x, y in self.ocr_lines(path, script):
                if needle in text:
                    return x, y
            time.sleep(0.4)
        raise GuiError(f"界面验证失败：找不到「{needle}」。已停止自动操作。")


def replace_segments(api: User32, source: Path, status, count: int | None = None) -> None:
    """Open the Replace Clip picker once per visible video segment."""
    segments = COORDS["segments"][:count] if count else COORDS["segments"]
    for index, segment in enumerate(segments, 1):
        status(f"正在替换第 {index}/{len(segments)} 个片段…")
        api.click(segment, right=True)
        api.verify_ocr("替换片段", APP_DIR / "verify-menu.png")
        api.click(COORDS["context_replace"])
        api.wait_title("请选择媒体资源", 8)
        api.click(COORDS["file_name"])
        api.paste(str(source))
        time.sleep(0.3)
        api.click(COORDS["file_open"])
        api.wait_no_title("请选择媒体资源", 15)
        time.sleep(2.0)
    api.verify_ocr("复合片段", APP_DIR / "verify-timeline-after.png")


def open_template(api: User32, status, template: str = "12.14模板") -> None:
    status("正在检查剪映当前页面…")
    if api.detect_page(APP_DIR / "verify-home.png") == "EDITOR":
        status("当前已在剪辑界面，跳过打开模板卡片。")
        return
    status("正在打开模板草稿…")
    card = api.find_card(template, APP_DIR / "verify-card.png")
    api.click(card, double=True)
    if api.detect_page(APP_DIR / "verify-editor.png", timeout=60) != "EDITOR":
        raise GuiError("打开模板草稿后没有进入剪辑界面。")


def auto_export(api: User32, output: Path, status) -> Path:
    api.check_layout()
    status("正在打开导出窗口…")
    api.click(COORDS["export_button"])
    api.verify_ocr("导出设置", APP_DIR / "verify-export.png", timeout=20)
    status("请确认导出设置，正在点击导出…")
    api.click(COORDS["export_confirm"])
    return output


def wait_export(api: User32, output: Path, baseline: set[Path], timeout: float,
                status) -> Path:
    deadline = time.monotonic() + timeout
    stable: dict[Path, tuple[int, float]] = {}
    while time.monotonic() < deadline:
        for path in {p for p in output.glob("*.mp4") if p not in baseline}:
            size = path.stat().st_size
            previous = stable.get(path)
            if previous and previous[0] == size and time.monotonic() - previous[1] >= 4:
                status(f"导出完成：{path.name}")
                return path
            stable[path] = (size, time.monotonic())
        time.sleep(1)
    raise GuiError("等待导出文件超时。请检查剪映导出进度和导出目录。")
