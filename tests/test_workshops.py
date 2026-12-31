"""离线跑完整的两个工具窗。所有正文、回复、历史目录和剪贴板都用于测试。"""
from dataclasses import replace
import json
from pathlib import Path
import shutil
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

from companion.compare_window import CompareWindow
from companion.comparison import BEATS, SIDES, Chapter
from companion.panel import Sidebar
from companion.plan_window import PlanWindow
from companion.workshop import Workshop, _reply
from main import create_app
from providers import ProviderError
from tests.test_panel import Fake, add_draft, wait_for
from tests.test_planning import ANSWERS, OPTIONS, PLAN, SETUPS


class Scripted(Fake):
    def __init__(self, key):
        super().__init__(key, key.title())
        self.results = []

    def review(self, prompt, cancel, timeout=150):
        self.requests.append(prompt)
        result = self.results.pop(0)
        if callable(result):
            return result(cancel)
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False)


class ToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.root = Path(__file__).parent / ("ui" + uuid4().hex[:8])
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.file = self.root / "备选路线.local.json"
        self.enterContext(patch("companion.plan_window.ARCHIVE", self.file))
        self.clip = self.enterContext(patch("companion.plan_window.QApplication")).clipboard.return_value
        self.enterContext(patch.object(Workshop, "showNormal",
                                       lambda w: w.setAttribute(Qt.WA_DontShowOnScreen) or w.show()))
        self.enterContext(patch.object(Workshop, "activateWindow"))
        self.enterContext(patch.object(Workshop, "raise_"))
        self.claude, self.codex = Scripted("claude"), Scripted("codex")
        self.panel = Sidebar(self.root, {"claude": self.claude, "codex": self.codex}, False)
        self.addCleanup(self.panel.close)

    def open_plan(self):
        self.panel.modes.button(2).click()
        self.panel.plan_btn.click()
        return self.panel.tools[PlanWindow]

    def open_comparison(self):
        self.panel.compare_action.trigger()
        return self.panel.tools[CompareWindow]

    def finish(self, w, page):
        wait_for(lambda: w.job is None)
        self.assertEqual(w.pages.currentIndex(), page, w.status.text())

    def test_plan_selection_choice_copy_and_persistence(self):
        add_draft(self.root, "不带入\n仅此选段")
        wait_for(lambda: self.panel.reading.current)
        cursor = self.panel.preview.textCursor()
        cursor.setPosition(4)
        cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
        self.panel.preview.setTextCursor(cursor)
        self.panel.note.setPlainText("快审专用")
        self.assertTrue(self.panel.plan_btn.isHidden())
        w = self.open_plan()
        self.assertIs(self.open_plan(), w)
        self.assertFalse(self.panel.plan_btn.isHidden())
        self.assertFalse(w.attach.isChecked())
        self.assertEqual(len(w.answers), 3)
        w.attach.click()
        for edit, text in zip(w.answers, ANSWERS):
            edit.setText(text)
        self.panel.preview.selectAll()
        self.assertFalse(self.claude.requests or self.codex.requests)
        self.claude.results = [OPTIONS, PLAN]
        self.codex.results = [SETUPS]
        w.generate.click()
        self.finish(w, 1)
        self.assertIn("旧誓", w.views[0].toPlainText())
        self.assertIn("追兵", w.views[1].toPlainText())
        self.assertFalse(self.file.exists())
        self.assertEqual(len(self.claude.requests), 1)
        w.choose[1].click()
        self.finish(w, 2)
        for prompt in self.claude.requests + self.codex.requests:
            self.assertIn("仅此选段", prompt)
            for hidden in ("不带入", "快审专用", str(self.root)):
                self.assertNotIn(hidden, prompt)
        self.assertNotIn("守诺", self.claude.requests[1])
        self.assertEqual(w.result.toPlainText().count("场景卡"), 3)
        w.copy.click()
        self.clip.setText.assert_called_once_with(w.result.toPlainText())
        self.assertIsNone(self.panel.review)
        self.assertFalse(self.panel.ai_buttons["codex"].isChecked())
        w.close()
        w = self.open_plan()
        w.archive_button.click()
        saved = w.alternate.toPlainText()
        self.assertIn("守诺", saved)
        self.assertIn("旧誓", saved)
        for hidden in ("仅此选段", "信使要进城", "自保", "场景卡"):
            self.assertNotIn(hidden, self.file.read_text("utf-8"))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            w.remove.click()
        self.assertEqual(json.loads(self.file.read_text("utf-8")), [])
        self.assertFalse(w.copy_saved.isEnabled())

    def test_no_text_attached_retry_and_archive_error(self):
        add_draft(self.root, "没有勾选的预览")
        wait_for(lambda: self.panel.reading.current)
        w = self.open_plan()
        self.claude.results = ["异常内容", OPTIONS, PLAN]
        self.codex.results = [SETUPS]
        w.answers[1].setText("门卫")
        w.generate.click()
        self.finish(w, 0)
        self.assertNotIn("异常内容", w.status.text())
        self.assertFalse(self.codex.requests)
        self.file.write_text("破损文件", encoding="utf-8")
        w.generate.click()
        self.finish(w, 1)
        w.choose[0].click()
        self.finish(w, 2)
        self.assertIn("保存失败", w.status.text())
        self.assertEqual(self.file.read_text("utf-8"), "破损文件")
        self.assertNotIn("没有勾选的预览", "".join(self.claude.requests + self.codex.requests))

    def test_stop_or_close_between_calls(self):
        def delayed(cancel):
            cancel.wait(3)
            stopped.set()
            return json.dumps(OPTIONS)

        for close in (False, True):
            stopped = Event()
            w = self.open_plan()
            w.answers[0].setText("借钟")
            self.claude.results = [delayed]
            w.generate.click()
            wait_for(lambda: not self.claude.results)
            self.assertFalse(w.archive_button.isEnabled())
            if close:
                self.panel.close()
                self.assertFalse(self.panel.tools)
            else:
                w.stop.click()
                self.finish(w, 0)
                self.assertIn("已停止", w.status.text())
                w.reject()
            self.assertTrue(stopped.wait(1))
            self.assertFalse(self.codex.requests or self.file.exists())

    def test_preflight_before_either_service(self):
        self.codex.available = lambda: (False, "缺少 Codex")
        w = self.open_plan()
        w.answers[0].setText("借钟")
        w.generate.click()
        self.finish(w, 0)
        self.assertIn("缺少 Codex", w.status.text())
        self.assertFalse(self.claude.requests or self.codex.requests)

    def test_comparison_from_file_and_history_exact_locations(self):
        original = ("借伞。", "撑伞。", "什么时候放晴？")
        for i, text in enumerate(original):
            add_draft(self.root, text, i, str(4+i), f"第{i+1}章 私人章名")
        wait_for(lambda: len(self.panel.reading.choices) == 3)
        source = self.root / "本地书名.txt"
        source.write_text("第一章 头\n借钟。\n第二章 中\n钟响。\n第三章 尾\n🔔前文\n已还钟。谁修的？",
                          encoding="utf-8")
        w = self.open_comparison()
        reference, draft = w.sides
        with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(source)], "")):
            reference.files.click()
        self.finish(w, 0)
        draft.history.click()
        for i in (2, 1, 0):
            draft.list.item(i).setCheckState(Qt.Checked)
        w.check.click()
        self.finish(w, 1)
        self.assertEqual(w.previews[1].toPlainText(), original[0])
        self.assertFalse(self.claude.requests or self.codex.requests)
        source.write_text("本次不应出现的新版本", encoding="utf-8")
        evidence = {}
        for side, texts in zip(SIDES, (("借钟。", "钟响。", "已还钟。", "谁修的？"),
                                        ("借伞。", "撑伞。", None, "什么时候放晴？"))):
            evidence[side] = {b: {"chapter": n, "quote": t} if t else None
                              for b, n, t in zip(BEATS, (1, 2, 3, 3), texts)}
        self.codex.results = [evidence]
        self.claude.results = [{s: {b: {"expectation": "如约", "emotion": "意外"} for b in BEATS}
                                for s in SIDES}]
        w.send.click()
        self.finish(w, 2)
        for prompt in self.claude.requests + self.codex.requests:
            self.assertIn("已还钟。", prompt)
            self.assertIn("借伞。", prompt)
            for hidden in ("新版本", "本地书名", "私人章名", str(self.root)):
                self.assertNotIn(hidden, prompt)
        for s, side in enumerate(SIDES):
            for b, beat in enumerate(BEATS):
                w.table.setCurrentCell(b, s)
                cell = w.table.item(b, s).text()
                if evidence[side][beat]:
                    self.assertIn("意外", cell)
                    self.assertEqual(w.original.textCursor().selectedText(), evidence[side][beat]["quote"])
                else:
                    self.assertIn("未见", cell)
                    self.assertFalse(w.original.toPlainText())
        self.assertIsNone(self.panel.review)
        self.assertEqual(self.panel.preview.toPlainText(), original[-1])
        self.assertFalse(self.file.exists())
        self.clip.setText.assert_not_called()
        w.close()
        self.assertNotIn(CompareWindow, self.panel.tools)
        self.assertFalse(self.open_comparison().sides[0].source)

    def test_selection_limits_mixed_books_and_stale_history(self):
        files = [add_draft(self.root, "测试", i, str(i+1)) for i in range(3)]
        wait_for(lambda: len(self.panel.reading.choices) == 3)
        w = self.open_comparison()
        reference, draft = w.sides
        reference.populate(tuple(Chapter(str(i), "虚构") for i in range(6)))
        for i in range(6):
            reference.list.item(i).setCheckState(Qt.Checked)
        self.assertEqual(reference.order, list(range(5)))
        draft.history.click()
        w.check.click()
        self.assertIn("自稿", w.status.text())
        choices = draft.source
        other = replace(choices[0], chapter_id="另一个作品/2/3/4")
        for current, message in ((other, "不同账号或作品"), (choices[0], "变动")):
            draft.populate((current, *choices[1:]))
            for i in range(3):
                draft.list.item(i).setCheckState(Qt.Checked)
            files[0].write_text("修改后", encoding="utf-8")
            w.check.click()
            self.finish(w, 0)
            self.assertIn(message, w.status.text())
        self.assertFalse(self.claude.requests or self.codex.requests)

    def test_auto_close_while_choosing_files(self):
        w = self.open_comparison()

        def close_then_return(*args):
            self.panel.close()
            return [str(self.root / "未读取.txt")], ""

        with patch.object(QFileDialog, "getOpenFileNames", side_effect=close_then_return):
            w.sides[0]._files()
        self.assertTrue(w.closed)
        self.assertIsNone(w.job)
        self.assertFalse(self.claude.requests or self.codex.requests)

    def test_json_response_is_one_complete_object(self):
        self.assertEqual(_reply('```json\n{"A":1}\n```', "Claude"), {"A": 1})
        for text in ('{"A":1, "A":2}', '[]', '{"A":"\\ud801"}', '猜测 {"A":1}', '{"A":NaN}'):
            with self.assertRaises(ProviderError):
                _reply(text, "Claude")
