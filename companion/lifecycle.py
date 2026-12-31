"""当前 Windows 登录会话内的进程检测和单实例信号。监视器不加载 Qt。"""
import os
import sys
from pathlib import Path

# Windows 登录时没有激活 Anaconda 环境，保留可用的 DLL 目录句柄。
_dll_handles = []
for _folder in (Path(sys.prefix) / "Library" / "bin", Path(sys.base_prefix) / "Library" / "bin"):
    if _folder.is_dir() and str(_folder) not in os.environ.get("PATH", "").split(os.pathsep):
        _dll_handles.append(os.add_dll_directory(str(_folder)))
        os.environ["PATH"] = str(_folder) + os.pathsep + os.environ.get("PATH", "")

import pywintypes
import win32api
import win32event
import win32ts
import winerror

PANEL = r"Local\PeixieWriter.Sidebar.v1"
MONITOR = r"Local\PeixieWriter.Monitor.v1"
SESSION = win32ts.ProcessIdToSessionId(os.getpid())


class Instance:
    """首个 CreateEvent 调用者持有单实例标记。重复启动用同一事件唤起窗口。"""

    def __init__(self, name):
        self.handle = win32event.CreateEvent(None, False, False, name)
        self.owner = win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS

    def wait(self, ms=0):
        return win32event.WaitForSingleObject(self.handle, ms) == win32event.WAIT_OBJECT_0

    def signal(self):
        win32event.SetEvent(self.handle)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.handle.Close()


def running(name, *, notify=False):
    """只打开已存在的事件，查询状态不会短暂占用实例。"""
    try:
        handle = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, name)
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_FILE_NOT_FOUND:
            return False
        raise
    try:
        if notify:
            win32event.SetEvent(handle)
        return True
    finally:
        handle.Close()


def writer_pids():
    """最小化、窗口被遮挡等都不影响判断。None 表示本次查询失败。"""
    try:
        return frozenset(pid for session, pid, name, _ in win32ts.WTSEnumerateProcesses()
                         if session == SESSION and (name or "").casefold() == "yuewenedit.exe")
    except (pywintypes.error, OSError):
        return None


class Session:
    """进入和离开时各触发一次。允许 Electron 进程集合变化或短暂查询失败。"""
    def __init__(self, bound=False):
        self.bound = bound
        self.had_pids = None
        self.missed = 0

    def observe(self, pids):
        if pids is None:
            return None
        if pids:
            restart = self.had_pids and self.had_pids.isdisjoint(pids)
            self.had_pids = pids
            self.missed = 0
            if not self.bound or restart:
                self.bound = True
                return "open"
        elif self.bound:
            self.missed += 1
            if self.missed >= 2:
                self.bound = False
                self.had_pids = None
                self.missed = 0
                return "close"
        return None
