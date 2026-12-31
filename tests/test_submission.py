"""离线验证双终端入口。禁用真实终端和系统剪贴板，输入仅为虚构稿件。"""
from datetime import datetime
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import QApplication, QDialog, QPlainTextEdit, QPushButton

from companion.panel import Sidebar
from companion.submission import submission_text
from main import create_app
from tests.test_panel import Fake, add_draft, wait_for


class SubmissionTests(unittest.TestCase):
    def test_content_version_and_validation(self):
        stamp = datetime(2026, 1, 2, 3, 4, 5)
        text = submission_text(stamp, "云散了。", "视角清楚吗？")
        self.assertRegex(text, r"^送审编号 [a-f0-9]{10}\n")
        self.assertIn("2026-01-02 03:04:05", text)
        self.assertIn("只提问题，不给改法", text)
        self.assertIn("Claude 从读者视角", text)
        self.assertIn("Codex 核对", text)
        self.assertEqual(text, submission_text(stamp, "云散了。", "视角清楚吗？"))
        for excerpt, note in (("云来了。", "视角清楚吗？"), ("云散了。", "悬念够吗？")):
            self.assertNotEqual(text.splitlines()[0], submission_text(stamp, excerpt, note).splitlines()[0])
        for excerpt, note in ((" \n", ""), ("云" * 40001, ""), ("天晴", "甲" * 1001)):
            with self.assertRaises(ValueError):
                submission_text(stamp, excerpt, note)


class SubmissionPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix="dual")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.start = Mock(return_value=[])
        self.enterContext(patch.dict(sys.modules, {"dual": SimpleNamespace(open_terminals=self.start)}))
        self.qt = self.enterContext(patch("companion.panel.QApplication"))
        self.warning = self.enterContext(patch("companion.panel.QMessageBox.warning"))
        self.providers = {"claude": Fake("claude", "Claude"), "codex": Fake("codex", "Codex")}
        self.window = Sidebar(self.root, self.providers, False)
        self.addCleanup(self.window.close)

    def tearDown(self):
        self.assertFalse(any(p.requests for p in self.providers.values()))
        self.qt.clipboard.return_value.clear.assert_not_called()

    def ready(self):
        add_draft(self.root, "不可外发甲\n第一行\n第二行\n不可外发乙", title="不包含的标题")
        wait_for(lambda: self.window.reading.current)
        cursor = self.window.preview.textCursor()
        cursor.setPosition(len("不可外发甲\n"))
        cursor.setPosition(len("不可外发甲\n第一行\n第二行"), QTextCursor.KeepAnchor)
        self.window.preview.setTextCursor(cursor)
        self.window.note.setPlainText("角色何时知道？")

    def test_menu_and_terminal_launch_without_chapter(self):
        w = self.window
        wait_for(lambda: w.reading.error)
        button = next(b for b in w.findChildren(QPushButton) if b.text() == "更多")
        self.assertIn(w.open_dual, button.menu().actions())
        self.assertIn(w.copy_dual, button.menu().actions())
        self.assertFalse(w.copy_dual.isEnabled())
        w._copy_submission()
        self.qt.clipboard.assert_not_called()
        self.start.assert_not_called()
        w.open_dual.trigger()
        self.start.assert_called_once_with()
        self.warning.assert_not_called()
        self.start.return_value = ["缺少一个 CLI"]
        w.open_dual.trigger()
        self.warning.assert_called_once_with(w, "双终端启动提示", "缺少一个 CLI")

    def test_copy_is_exact_preview_and_only_selection(self):
        self.ready()
        w = self.window
        seen = []

        def accept(dialog):
            self.qt.clipboard.assert_not_called()
            preview = dialog.findChild(QPlainTextEdit)
            seen.append((preview.toPlainText(), preview.isReadOnly(), bool(w._hold())))
            w.note.setPlainText("后来的提问")
            w.preview.selectAll()
            return QDialog.Accepted

        self.assertTrue(w.copy_dual.isEnabled())
        with patch.object(QDialog, "exec_", accept):
            w.copy_dual.trigger()
        text, readonly, held = seen[0]
        self.assertTrue(readonly and held)
        self.qt.clipboard.return_value.setText.assert_called_once_with(text)
        self.assertIn("角色何时知道？", text)
        self.assertTrue(text.endswith("第一行\n第二行"))
        for forbidden in ("不可外发", "后来的提问", "不包含的标题", str(self.root), "LocalHistory"):
            self.assertNotIn(forbidden, text)
        self.start.assert_not_called()

    def test_cancel_and_parent_close_never_copy(self):
        self.ready()
        w = self.window
        with patch.object(QDialog, "exec_", return_value=QDialog.Rejected):
            w.copy_dual.trigger()
        self.assertIsNone(w._submission_dialog)

        def close_parent(dialog):
            w.close()
            return QDialog.Accepted

        with patch.object(QDialog, "exec_", close_parent):
            w.copy_dual.trigger()
        self.qt.clipboard.assert_not_called()
        self.start.assert_not_called()
