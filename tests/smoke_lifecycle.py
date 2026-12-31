"""独立进程联调。借用当前会话的测试进程模拟编辑器，所有信号使用随机名称。"""
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from companion import lifecycle as life
import watch


def wait_for(predicate, label):
    end = time.monotonic() + 12
    while not predicate():
        if time.monotonic() >= end:
            raise RuntimeError("timed out: " + label)
        time.sleep(0.08)


def local_names(prefix):
    life.PANEL = prefix + ".panel"
    life.MONITOR = prefix + ".monitor"


def child(role, prefix):
    local_names(prefix)
    # 模拟进程的出现、消失。真正运行 watch 和 main 的事件循环，不显示桌面窗口。
    life.writer_pids = lambda: frozenset({1}) if life.running(prefix + ".editor") else frozenset()
    if role == "watch":
        watch.PANEL_CMD = cmd("panel", prefix)
        return watch.watch(interval=250)

    from PyQt5.QtCore import Qt, QTimer
    import main
    import companion.panel as ui

    class TestSidebar(ui.Sidebar):
        def __init__(self, *args, **kwargs):
            super().__init__(root=Path(__file__).parent, providers={}, follow=False)
            self.setAttribute(Qt.WA_DontShowOnScreen)
            self.listen = QTimer(self)
            self.listen.timeout.connect(self.listen_once)
            self.listen.start(70)
            self.ready = life.Instance(prefix + ".ready")

        def listen_once(self):
            if life.running(prefix + ".dismiss"):
                self.close()

    ui.Sidebar = TestSidebar
    return main.main(["--auto"] if role == "panel" else [])


def cmd(role, prefix):
    return [str(watch.PYTHONW), "-B", "-X", "utf8", "-m", "tests.smoke_lifecycle", role, prefix]


def run():
    prefix = "Local\\PeixieTest." + uuid4().hex
    local_names(prefix)
    monitor = watch.spawn(cmd("watch", prefix))
    ready = lambda: life.running(prefix + ".ready")
    try:
        wait_for(lambda: life.running(life.MONITOR), "monitor")
        assert watch.spawn(cmd("watch", prefix)).wait(6) == 0
        assert not life.running(life.PANEL)
        print("idle, monitor singleton OK")
        with life.Instance(prefix + ".editor"):
            wait_for(ready, "first sidebar")
            assert watch.spawn(cmd("manual", prefix)).wait(6) == 0
            assert ready()
            print("auto-open, manual singleton OK")
            with life.Instance(prefix + ".dismiss"):
                wait_for(lambda: not life.running(life.PANEL), "dismiss")
            time.sleep(1)
            assert not life.running(life.PANEL)
            print("manual close stays closed OK")
        time.sleep(1)
        with life.Instance(prefix + ".editor"):
            wait_for(ready, "second sidebar")
            print("reopen OK")
        wait_for(lambda: not life.running(life.PANEL), "auto close")
        assert monitor.poll() is None
        print("auto-close and idle OK")
    finally:
        life.running(life.MONITOR, notify=True)
        try:
            monitor.wait(5)
        except subprocess.TimeoutExpired:
            monitor.terminate()
            monitor.wait(3)
    assert not life.running(life.MONITOR)
    print("stop OK")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        sys.exit(child(*sys.argv[1:]))
    run()
