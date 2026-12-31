"""Qt 集成测试，使用本地虚构稿和内存接口，不调用真实模型。"""
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from PyQt5.QtGui import QTextCursor
from PyQt5.QtTest import QTest
from main import create_app
from companion.panel import Sidebar
from providers import ProviderError


class Fake:
    def __init__(self, key, name):
        self.name, self.id = name, key
        self.requests = []
        self.wait = False
        self.error = False

    def available(self):
        return True, "测试"

    def review(self, prompt, cancel, timeout=150):
        self.requests.append(prompt)
        if self.wait and cancel.wait(3):
            raise ProviderError("已取消")
        if self.error:
            raise ProviderError("接口暂不可用")
        return f"{self.name} 的测试建议"


def add_draft(folder, text, second=0, key="4", title="北门修钟人"):
    path = folder.joinpath(*[c * 32 for c in "123" + key])
    path.mkdir(parents=True, exist_ok=True)
    item = path / f"{title}_(字数{len(text)})_2026-12-29-18-37-{second:02d}.txt"
    item.write_text(text, encoding="utf-8")
    return item


def wait_for(predicate, timeout=4):
    end = monotonic() + timeout
    while not predicate():
        if monotonic() > end:
            raise AssertionError("界面未在时限内完成操作")
        QTest.qWait(25)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app = QApplication.instance() or create_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix="panel")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.claude = Fake("claude", "Claude")
        self.codex = Fake("codex", "Codex")
        self.window = Sidebar(self.root, {"claude": self.claude, "codex": self.codex}, False)
        self.addCleanup(self.window.close)

    def ready(self, text="第一行\n第二行"):
        add_draft(self.root, text)
        wait_for(lambda: self.window.preview.toPlainText() == text[-2000:])

    def test_selection_and_dual(self):
        self.ready("绝不发送的文字\n测试片段\n第三行")
        w = self.window
        cur = w.preview.textCursor()
        cur.setPosition(len("绝不发送的文字\n"))
        cur.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
        w.preview.setTextCursor(cur)
        w.note.setPlainText("帮忙找错")
        w.ai_buttons["codex"].click()
        self.assertIn("Claude + Codex", w.send.text())
        self.assertFalse(self.claude.requests or self.codex.requests)
        w.send.click()
        wait_for(lambda: not w._busy())
        self.assertEqual(self.claude.requests, self.codex.requests)
        self.assertEqual(len(self.claude.requests), 1)
        prompt = self.claude.requests[0]
        self.assertTrue(prompt.endswith("测试片段\n第三行"))
        self.assertIn("帮忙找错", prompt)
        self.assertNotIn("绝不发送", prompt)
        self.assertNotIn("北门", prompt)
        self.assertNotIn(str(self.root), prompt)
        self.assertEqual(w.answer.toPlainText(), "Claude 的测试建议")
        w.author.setCurrentIndex(1)
        self.assertEqual(w.answer.toPlainText(), "Codex 的测试建议")
        w.show_text.click()
        self.assertEqual(w.answer.toPlainText(), "测试片段\n第三行")
        w.next_btn.click()
        self.assertEqual(w.pages.currentIndex(), 0)

    def test_range_error_and_recovery(self):
        self.ready("前文" + "云" * 3000)
        w = self.window
        self.assertEqual(len(w.preview.toPlainText()), 2000)
        w.range.setCurrentIndex(1)
        self.assertEqual(len(w.preview.toPlainText()), 500)
        w.range.setCurrentIndex(2)
        self.assertEqual(len(w.preview.toPlainText()), 3002)
        w.note.setPlainText("问" * 1001)
        self.assertFalse(w.send.isEnabled())
        w.note.clear()
        self.claude.error = True
        w.send.click()
        wait_for(lambda: not w._busy())
        self.assertIn("接口暂不可用", w.answer.toPlainText())
        self.assertFalse(w.copy.isEnabled())
        w.next_btn.click()
        self.claude.error = False
        w.send.click()
        wait_for(lambda: not w._busy())
        self.assertIn("测试建议", w.answer.toPlainText())

    def test_follow_latest_then_pin_and_never_send_automatically(self):
        self.ready("本章")
        w = self.window
        add_draft(self.root, "另一章", 1, "9", "东街")
        w.live.click()
        w._auto_refresh()
        self.assertIsNone(w.loading)
        w.live.click()
        wait_for(lambda: w.preview.toPlainText() == "另一章")
        w._change_chapter(2)
        wait_for(lambda: w.preview.toPlainText() == "本章")
        add_draft(self.root, "修改", 2)
        add_draft(self.root, "下一章", 3, "9", "东街")
        w._auto_refresh()
        wait_for(lambda: w.preview.toPlainText() == "修改")
        self.assertFalse(self.claude.requests or self.codex.requests)
        w.note.setPlainText("正在输入问题")
        w._auto_refresh()
        self.assertIsNone(w.loading)
        w.note.clear()
        w.pinned = "missing"
        w._manual_reload()
        wait_for(lambda: bool(w.reading.error))
        self.assertFalse(w.send.isEnabled())
        self.assertFalse(w.preview.toPlainText())

    def test_cancel(self):
        self.ready()
        w = self.window
        self.claude.wait = True
        w.send.click()
        wait_for(lambda: self.claude.requests)
        w.next_btn.click()
        wait_for(lambda: not w._busy())
        self.assertIn("已取消", w.answer.toPlainText())
        self.assertTrue(w.next_btn.isEnabled())

    def test_no_chapter(self):
        w = self.window
        wait_for(lambda: bool(w.reading.error))
        self.assertFalse(w.send.isEnabled())
        self.assertTrue(w.preview.placeholderText())
        self.assertFalse(self.claude.requests or self.codex.requests)

    def test_only_whitespace_cannot_send(self):
        self.ready("一  二")
        w = self.window
        cursor = w.preview.textCursor()
        cursor.setPosition(1)
        cursor.setPosition(3, QTextCursor.KeepAnchor)
        w.preview.setTextCursor(cursor)
        self.assertFalse(w.send.isEnabled())

    def test_partial_failure_displays_the_other_answer(self):
        self.ready()
        w = self.window
        self.claude.error = True
        w.ai_buttons["codex"].click()
        w.send.click()
        wait_for(lambda: not w._busy())
        self.assertEqual(w.author.currentData(), "codex")
        self.assertIn("Codex", w.answer.toPlainText())
        w.author.setCurrentIndex(0)
        self.assertIn("接口暂不可用", w.answer.toPlainText())
