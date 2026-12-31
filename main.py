"""启动陪写侧栏，不启动、不控制作家助手。"""
import argparse
from pathlib import Path
import sys

from companion import lifecycle as life
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication

from companion.history import DEFAULT_ROOT


def create_app():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(["Peixie"])
    app.setApplicationName("陪写工作台")
    app.setStyle("Fusion")
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description="陪写工作台")
    parser.add_argument("--history", type=Path, default=DEFAULT_ROOT, help="LocalHistory 根目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--detached", action="store_true", help="独立窗口，不随作家助手退出")
    mode.add_argument("--auto", action="store_true", help="由监视器按需打开")
    options = parser.parse_args(argv)
    with life.Instance(life.PANEL) as instance:
        if not instance.owner:
            if not options.auto:
                instance.signal()
            return 0
        if options.auto and life.writer_pids() == frozenset():
            return 0
        return run_panel(options, instance)


def run_panel(options, instance):
    app = create_app()
    from companion.panel import Sidebar
    panel = Sidebar(options.history, follow=not options.detached)
    screen = app.primaryScreen().availableGeometry()
    panel.resize(panel.width(), min(panel.height(), screen.height() - 55))
    panel.move(screen.right() - panel.width() - 20, screen.top() + 10)
    session = life.Session(bound=options.auto)

    def tick():
        if not options.detached and session.observe(life.writer_pids()) == "close":
            panel.close()  # closeEvent 负责取消正在执行的审稿并释放线程池
            return
        if instance.wait():
            panel.setAttribute(Qt.WA_ShowWithoutActivating, False)
            if panel.isMinimized():
                panel.showNormal()
            panel.raise_()
            panel.activateWindow()

    timer = QTimer(panel)
    timer.timeout.connect(tick)
    timer.start(900)
    panel.setAttribute(Qt.WA_ShowWithoutActivating, options.auto)
    tick()
    panel.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
