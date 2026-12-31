"""只移动陪写窗口。作家助手只提供进程名、窗口状态和边界。"""

import ctypes
import time
from ctypes import wintypes
from typing import NamedTuple

import psutil
import pywintypes
import win32api
import win32con as wc
import win32gui as gui
import win32process
from PyQt5.QtCore import QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QWidget


class Rect(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.bottom - self.top


def dock_rect(editor: Rect, work: Rect, width: int, min_height: int,
              max_height: int, gap: int = 8) -> Rect:
    """坐标均为屏幕像素。优先外侧，左右都没有空位时贴在编辑器右内侧。"""
    height = max(min_height, min(editor.height, work.height, max_height))
    if editor.right + gap + width <= work.right:
        x = editor.right + gap
    elif editor.left - gap - width >= work.left:
        x = editor.left - gap - width
    else:
        x = min(editor.right, work.right) - width
    x = max(work.left, min(x, work.right - width))
    y = max(work.top, min(editor.top, work.bottom - height))
    return Rect(x, y, x + width, y + height)


_dwm_get = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
_dwm_get.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
_dwm_get.restype = ctypes.c_long
_FRAME_BOUNDS = 9
_CLOAKED = 14


def _bounds(hwnd: int) -> Rect:
    # GetWindowRect 包含 Windows 为拖动缩放保留的透明边框。
    r = wintypes.RECT()
    # DWM 一律返回物理像素，未启用 DPI 感知时统一使用系统虚拟化的坐标。
    if (ctypes.windll.user32.IsProcessDPIAware()
            and _dwm_get(hwnd, _FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) == 0):
        return Rect(r.left, r.top, r.right, r.bottom)
    return Rect(*gui.GetWindowRect(hwnd))


def _is_editor(hwnd: int) -> bool:
    try:
        if (not hwnd or not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd)
                or gui.GetWindow(hwnd, wc.GW_OWNER)
                or gui.GetWindowLong(hwnd, wc.GWL_EXSTYLE) & wc.WS_EX_TOOLWINDOW):
            return False
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if psutil.Process(pid).name().casefold() != "yuewenedit.exe":
            return False
        cloaked = wintypes.DWORD()
        _dwm_get(hwnd, _CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        rect = _bounds(hwnd)
        return not cloaked.value and rect.width >= 320 and rect.height >= 260
    except (pywintypes.error, psutil.Error, OSError, ValueError):
        # 枚举过程中窗口可能关闭。
        return False


def _find_editor() -> int:
    candidates = []

    def visit(hwnd, _):
        if _is_editor(hwnd):
            r = _bounds(hwnd)
            candidates.append((r.width * r.height, hwnd))
        return True

    gui.EnumWindows(visit, None)
    return max(candidates, default=(0, 0))[1]


def _above(panel: int, editor: int) -> bool:
    """检测面板是否已经在编辑器前面，避免反复调整窗口层级。"""
    seen = set()
    current = editor
    while current and current not in seen:
        seen.add(current)
        current = gui.GetWindow(current, wc.GW_HWNDPREV)
        if current == panel:
            return True
    return False


class WindowFollower(QObject):
    """仅当作家助手或本窗口在前台时跟随，不设置全局置顶。"""

    statusChanged = pyqtSignal(str)

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        self._editor = 0
        self._next_search = 0.0
        self._status = ""
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)

    def set_enabled(self, enabled: bool):
        if enabled:
            self._timer.start()
            self._tick()
        else:
            self._timer.stop()
            self._editor = 0
            self._next_search = 0.0
            self._report("独立窗口")

    def _report(self, status: str):
        if status != self._status:
            self._status = status
            self.statusChanged.emit(status)

    def _tick(self):
        if not self._timer.isActive():
            return
        window = self._window
        if (not window.isVisible() or window.isMinimized()
                or window.isMaximized() or window.isFullScreen()):
            self._report("已暂停跟随")
            return
        try:
            panel = int(window.winId())
            active = gui.GetForegroundWindow()
            if active == panel:
                if not _is_editor(self._editor):
                    self._editor = 0
                    now = time.monotonic()
                    if now >= self._next_search:
                        self._next_search = now + 2
                        self._editor = _find_editor()
            elif _is_editor(active):
                self._editor = active
            else:
                self._report("已暂停跟随" if self._editor else "等待作家助手")
                return
            if not self._editor:
                self._report("等待作家助手")
                return
            self._position(panel, active)
        except (pywintypes.error, OSError):
            self._editor = 0
            self._report("等待作家助手")

    def _position(self, panel: int, active: int):
        editor = self._editor
        monitor = win32api.MonitorFromWindow(editor, wc.MONITOR_DEFAULTTONEAREST)
        work = Rect(*win32api.GetMonitorInfo(monitor)["Work"])
        target = _bounds(editor)
        visible = _bounds(panel)
        frame = Rect(*gui.GetWindowRect(panel))
        scale = self._window.devicePixelRatioF()
        extra = max(0, visible.height - gui.GetClientRect(panel)[3])
        dest = dock_rect(target, work, visible.width,
                         round(self._window.minimumHeight() * scale) + extra,
                         round(self._window.maximumHeight() * scale) + extra,
                         round(8 * scale))

        # HWND_TOP 提升普通窗口层级，SWP_NOACTIVATE 保留编辑器的输入焦点。
        # 用户切换应用时不再提升侧栏，其他窗口可以自然覆盖它。
        raise_panel = active == editor and not _above(panel, editor)
        if dest != visible or raise_panel:
            if gui.GetForegroundWindow() != active or not self._timer.isActive():
                return
            flags = wc.SWP_NOACTIVATE | wc.SWP_NOOWNERZORDER
            if not raise_panel:
                flags |= wc.SWP_NOZORDER
            gui.SetWindowPos(
                panel, wc.HWND_TOP,
                frame.left + dest.left - visible.left,
                frame.top + dest.top - visible.top,
                frame.width, frame.height + dest.height - visible.height,
                flags,
            )
        inside = dest.left < target.right and dest.right > target.left
        self._report("内侧跟随" if inside else "跟随中")
