"""使用私有事件与内存注册表模拟，不触碰真实开机项和作家助手。"""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4
import subprocess

from companion import lifecycle as life
import main
import watch


class LifecycleTests(TestCase):
    def test_select_current_session_only(self):
        fake = [(life.SESSION + 1, 9, "yuewenedit.exe", None),
                (life.SESSION, 31, "YuewenEdit.exe", None),
                (life.SESSION, 32, "yuewenedit.exe", None),
                (life.SESSION, 40, "notyuewenedit.exe", None)]
        with patch.object(life.win32ts, "WTSEnumerateProcesses", return_value=fake):
            self.assertEqual(life.writer_pids(), {31, 32})
        with patch.object(life.win32ts, "WTSEnumerateProcesses", side_effect=OSError):
            self.assertIsNone(life.writer_pids())

    def test_one_open_and_guarded_close(self):
        session = life.Session()
        observations = [set(), {1}, {1, 2}, {1}, None, set(), {1}, set(), set(), set(), {3}]
        self.assertEqual([session.observe(p) for p in observations],
                         [None, "open", None, None, None, None, None, None, "close", None, "open"])

    def test_relaunch_between_polls(self):
        session = life.Session()
        self.assertEqual(session.observe({1, 2}), "open")
        self.assertIsNone(session.observe({2, 3}))
        self.assertEqual(session.observe({8, 9}), "open")

    def test_singleton_and_signal_real_windows(self):
        name = "Local\\PeixieTest." + uuid4().hex
        self.assertFalse(life.running(name))
        with life.Instance(name) as a:
            self.assertTrue(a.owner)
            with life.Instance(name) as b:
                self.assertFalse(b.owner)
                self.assertTrue(life.running(name))
                b.signal()
                self.assertTrue(a.wait(150))
                self.assertFalse(a.wait())
                self.assertTrue(life.running(name, notify=True))
                self.assertTrue(a.wait(150))
        self.assertFalse(life.running(name))

    def test_duplicate_panel_manual_raises_auto_quiet(self):
        with patch.object(life, "PANEL", "Local\\PeixieTest." + uuid4().hex):
            with life.Instance(life.PANEL) as owner, patch.object(main, "run_panel") as launch:
                self.assertEqual(main.main(["--auto"]), 0)
                self.assertFalse(owner.wait())
                self.assertEqual(main.main([]), 0)
                self.assertTrue(owner.wait())
                launch.assert_not_called()

    def test_no_ghost_window_when_writer_has_already_closed(self):
        with patch.object(life, "PANEL", "Local\\PeixieTest." + uuid4().hex), \
                patch.object(life, "writer_pids", return_value=frozenset()), \
                patch.object(main, "run_panel") as launch:
            self.assertEqual(main.main(["--auto"]), 0)
            launch.assert_not_called()

    def run_monitor(self, pids, *, is_open=False, returncode=0):
        with patch.object(life, "Instance") as instance, \
                patch.object(life, "running", return_value=is_open), \
                patch.object(life, "writer_pids", side_effect=pids), \
                patch.object(watch, "spawn") as start:
            instance.return_value.__enter__.return_value.wait.side_effect = [False] * (len(pids)-1) + [True]
            start.return_value = SimpleNamespace(poll=lambda: returncode, returncode=returncode)
            watch.watch()
            return start.call_count

    def test_manual_close_stays_closed_until_next_editor_session(self):
        self.assertEqual(self.run_monitor([set(), set(), {1}, {1}, {1}, set(), set(), {2}]), 2)
        self.assertEqual(self.run_monitor([None, set(), set()]), 0)
        self.assertEqual(self.run_monitor([{1}, {1}, {1}], is_open=True), 0)

    def test_start_failures_bounded(self):
        self.assertEqual(self.run_monitor([{3}] * 12, returncode=1), 3)

    def test_registry_is_scoped_and_reversible(self):
        cmd = subprocess.list2cmdline(watch.WATCH_CMD)
        self.assertLessEqual(len(cmd), 260)
        self.assertTrue(Path(watch.WATCH_CMD[0]).is_absolute())
        self.assertEqual(Path(watch.WATCH_CMD[0]).name, "pythonw.exe")
        with patch.object(watch, "winreg") as registry, \
                patch.object(watch, "registered", side_effect=[None, cmd, cmd, "other"]), \
                patch.object(watch, "_wait_for_monitor"), \
                patch.object(life, "running", return_value=True):
            watch.configure(True)
            watch.configure(True)
            registry.SetValueEx.assert_called_once()
            self.assertEqual(registry.SetValueEx.call_args.args[1:], (watch.VALUE, 0, registry.REG_SZ, cmd))
            watch.configure(False)
            with self.assertRaises(RuntimeError):
                watch.configure(False)
            registry.DeleteValue.assert_called_once()
            self.assertEqual(registry.DeleteValue.call_args.args[1], watch.VALUE)
