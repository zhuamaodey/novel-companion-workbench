"""用虚构窗口句柄验证定位、焦点和开关，不需要启动作家助手。"""

import unittest
from unittest.mock import Mock, patch

from PyQt5.QtCore import QObject

from companion import follow
from companion.follow import Rect, WindowFollower, dock_rect


class DockTests(unittest.TestCase):
    def setUp(self):
        self.work = Rect(0, 0, 1920, 1040)

    def place(self, target):
        return dock_rect(target, self.work, 402, 560, 1500)

    def test_right_then_left(self):
        self.assertEqual(self.place(Rect(480, 50, 1400, 750)), Rect(1408, 50, 1810, 750))
        self.assertEqual(self.place(Rect(480, 50, 1700, 750)), Rect(70, 50, 472, 750))

    def test_maximized_target(self):
        self.assertEqual(self.place(Rect(-8, -8, 1928, 1048)), Rect(1518, 0, 1920, 1040))

    def test_taskbar_and_minimum_height(self):
        self.assertEqual(self.place(Rect(50, 720, 950, 1030)), Rect(958, 480, 1360, 1040))

    def test_negative_coordinates_and_fixed_height(self):
        work = Rect(-1920, -100, 0, 940)
        result = dock_rect(Rect(-1900, -150, -900, 930), work, 500, 700, 700, gap=12)
        self.assertEqual(result, Rect(-888, -100, -388, 600))


class FakePanel(QObject):
    def __init__(self):
        super().__init__()
        self.isVisible = Mock(return_value=True)
        self.isMinimized = self.isMaximized = self.isFullScreen = Mock(return_value=False)
        self.winId = Mock(return_value=101)
        self.devicePixelRatioF = Mock(return_value=1.0)
        self.minimumHeight = Mock(return_value=560)
        self.maximumHeight = Mock(return_value=1600)


class FollowerTests(unittest.TestCase):
    def setUp(self):
        self.panel = FakePanel()
        self.follower = WindowFollower(self.panel)
        timer = self.follower._timer = Mock()
        timer.isActive.return_value = False
        timer.start.side_effect = lambda: setattr(timer.isActive, "return_value", True)
        timer.stop.side_effect = lambda: setattr(timer.isActive, "return_value", False)
        self.states = []
        self.follower.statusChanged.connect(self.states.append)
        self.gui = self.replace("gui")
        self.gui.GetForegroundWindow.return_value = 202
        self.gui.GetWindowRect.return_value = (0, 0, 418, 728)
        self.gui.GetClientRect.return_value = (0, 0, 402, 680)
        self.gui.GetWindow.return_value = 0
        self.api = self.replace("win32api")
        self.api.GetMonitorInfo.return_value = {"Work": (0, 0, 1920, 1040)}
        self.replace("_is_editor").side_effect = lambda hwnd: hwnd == 202
        self.replace("_bounds").side_effect = {
            202: Rect(0, 0, 1920, 1040),
            101: Rect(8, 0, 410, 720),
        }.__getitem__

    def replace(self, name):
        patcher = patch.object(follow, name)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_only_panel_moves_without_focus_or_topmost(self):
        self.follower.set_enabled(True)
        self.gui.SetWindowPos.assert_called_once_with(
            101, follow.wc.HWND_TOP, 1510, 0, 418, 1048,
            follow.wc.SWP_NOACTIVATE | follow.wc.SWP_NOOWNERZORDER,
        )
        self.assertEqual(self.states, ["内侧跟随"])

    def test_inactive_and_disabled(self):
        self.follower.set_enabled(True)
        self.gui.SetWindowPos.reset_mock()
        self.gui.GetForegroundWindow.return_value = 999
        self.follower._tick()
        self.assertEqual(self.states[-1], "已暂停跟随")
        self.follower.set_enabled(False)
        self.gui.GetForegroundWindow.return_value = 202
        self.follower._tick()
        self.gui.SetWindowPos.assert_not_called()
        self.assertEqual(self.states[-1], "独立窗口")

    def test_foreground_changed_during_tick(self):
        self.gui.GetForegroundWindow.side_effect = [202, 999]
        self.follower.set_enabled(True)
        self.gui.SetWindowPos.assert_not_called()

    def test_panel_active_does_not_raise(self):
        self.gui.GetForegroundWindow.return_value = 101
        self.replace("_find_editor").return_value = 202
        self.follower.set_enabled(True)
        flags = self.gui.SetWindowPos.call_args.args[-1]
        self.assertTrue(flags & follow.wc.SWP_NOZORDER)

    def test_editor_missing(self):
        self.gui.GetForegroundWindow.return_value = 101
        self.replace("_find_editor").return_value = 0
        self.follower.set_enabled(True)
        self.gui.SetWindowPos.assert_not_called()
        self.assertEqual(self.states, ["等待作家助手"])
