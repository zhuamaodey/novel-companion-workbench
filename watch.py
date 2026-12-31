"""当前用户的陪写工作台监视器。只在作家助手运行时启动侧栏。"""
import argparse
from pathlib import Path
import subprocess
import sys
import time
import winreg

from companion import lifecycle as life

BASE = Path(__file__).resolve().parent
PYTHONW = Path(sys.executable).with_name("pythonw.exe")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "PeixieWriterMonitor"
WATCH_CMD = [str(PYTHONW), "-B", "-X", "utf8", str(BASE / "watch.py"), "--watch"]
PANEL_CMD = [str(PYTHONW), "-B", "-X", "utf8", str(BASE / "main.py"), "--auto"]


def spawn(command):
    return subprocess.Popen(command, cwd=BASE, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)


def watch(interval=1200):
    with life.Instance(life.MONITOR) as monitor:
        if not monitor.owner:
            return 0
        session = life.Session()
        child = None
        retry = 0
        while True:
            pids = life.writer_pids()
            change = session.observe(pids)
            if change == "open":
                retry = 3
            elif change == "close":
                retry = 0
            # 保留主动关闭的决定。启动报错或崩溃时才有限次重试。
            if child is not None and child.poll() is not None:
                if child.returncode == 0 and change != "open":
                    retry = 0
                child = None
            if pids and retry and child is None:
                if life.running(life.PANEL):
                    retry = 0
                else:
                    retry -= 1
                    try:
                        child = spawn(PANEL_CMD)
                    except OSError:
                        pass
            if monitor.wait(interval):
                return 0


def registered():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as key:
            return winreg.QueryValueEx(key, VALUE)[0]
    except FileNotFoundError:
        return None


def _wait_for_monitor(expected):
    for _ in range(60):
        if life.running(life.MONITOR) == expected:
            return
        time.sleep(0.1)
    raise RuntimeError("监视进程没有按预期响应，请检查运行环境。")


def configure(enable):
    command = subprocess.list2cmdline(WATCH_CMD)
    previous = registered()
    if previous is not None and previous != command:
        raise RuntimeError("同名启动项已指向不同路径，未覆盖。请从原项目目录停用。")
    if enable:
        if not PYTHONW.is_file() or len(command) > 260:
            raise RuntimeError("找不到 pythonw.exe 或启动命令过长。")
        # 注册前检查当前解释器能否导入 UI。这里不会创建窗口或读取稿件。
        from companion.panel import Sidebar  # noqa: F401
        started = False
        if not life.running(life.MONITOR):
            spawn(WATCH_CMD)
            _wait_for_monitor(True)
            started = True
        try:
            if previous is None:
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command)
        except OSError:
            if started:
                life.running(life.MONITOR, notify=True)
            raise
    else:
        if previous == command:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE)
        if life.running(life.MONITOR, notify=True):
            _wait_for_monitor(False)


def status():
    value = registered()
    print("当前用户登录启动项", "已启用" if value == subprocess.list2cmdline(WATCH_CMD)
          else ("路径不同" if value else "未启用"))
    print("监视进程", "运行中" if life.running(life.MONITOR) else "未运行")
    print("陪写侧栏", "已打开" if life.running(life.PANEL) else "未打开")
    pids = life.writer_pids()
    print("作家助手", "暂时无法检测" if pids is None else ("运行中" if pids else "未运行"))


def main():
    parser = argparse.ArgumentParser(description="陪写工作台 · 登录后自动启停")
    actions = parser.add_mutually_exclusive_group(required=True)
    for flag in ("watch", "enable", "disable", "status"):
        actions.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    if args.watch:
        return watch()
    try:
        if args.enable or args.disable:
            configure(args.enable)
        status()
        return 0
    except (OSError, RuntimeError, ImportError) as exc:
        print(f"操作未完成，{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
