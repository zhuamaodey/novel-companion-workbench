"""只使用虚构历史、模拟接口和隔离的项目内目录。"""
from dataclasses import replace
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import QApplication, QMessageBox

from main import create_app
from companion.chapter_tools import work_id
from companion.continuity import Event, as_of, recall, record
from companion.continuity_window import ContinuityWindow
from companion.history import HistoryError, scan
from companion.panel import Sidebar
from companion.workshop import Workshop
from tests.test_panel import Fake, add_draft, wait_for


class ContinuityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.root = Path(__file__).parent / ("ct" + uuid4().hex[:8])
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.archive = self.root / "记录.local.json"
        self.enterContext(patch("companion.continuity_window.ARCHIVE", self.archive))
        self.path = add_draft(self.root, "未摘录内容\n💌密信到了。\n重复\n重复", title="第八章 密信")
        self.snap = scan(self.root)[0]
        self.first = record(self.snap, 8, "密信", "读者、信使", 12, "密信到了。")

    def test_knowledge_and_foreshadowing_replayed_only_as_of_chapter(self):
        events = self.first + [
            Event("密信", 10, "已推进"), Event("密信", 12, "延后三章"),
            Event("密信", 13, "已推进"), Event("密信", 16, "确认回收"),
        ]
        later = self.first[0]
        events.extend([replace(later, chapter=15, who="阿舟", quote="后来才知道"),
                       replace(later, chapter=17, topic="尚未登场")])
        self.assertFalse(as_of(events, 7))
        early = as_of(events, 12)
        self.assertEqual(list(early), ["密信"])
        self.assertNotIn("后来才知道", str(early))
        topic = early["密信"]
        self.assertEqual(topic.known, {"读者": 8, "信使": 8})
        self.assertEqual((topic.planted, topic.advanced, topic.due, topic.paid), (8, 10, 15, 0))
        self.assertEqual(as_of(events, 11)["密信"].due, 12)
        due = as_of(events, 15)["密信"]
        self.assertEqual(due.state(15), "本章到期")
        self.assertEqual(due.known["阿舟"], 15)
        self.assertEqual(due.advanced, 13)
        self.assertEqual(due.state(16), "逾期 1 章")
        self.assertEqual(as_of(events, 16)["密信"].paid, 16)

    def test_no_duplicate_actions_or_invalid_timelines(self):
        closed = Event("密信", 12, "确认回收")
        for items in ([closed], self.first * 2, self.first + [Event("密信", 7, "已推进")],
                      self.first + [closed, Event("密信", 13, "延后三章")]):
            with self.assertRaises(ValueError):
                as_of(items, 20)
        with self.assertRaises(ValueError):
            record(self.snap, 8, "密信", "", 7, "密信到了。")

    def test_source_matches_only_the_original_snapshot(self):
        event = self.first[0]
        book = work_id(self.snap)
        for quote in ("", "其他章节", "重复", "密" * 121):
            with self.assertRaises(ValueError):
                record(self.snap, 8, "密信", "主角", 0, quote)
        with self.assertRaises(ValueError):
            recall(self.root, "其他作品", event)
        add_draft(self.root, "新版本，密信到了。", 1)
        self.assertIn("未摘录内容", recall(self.root, book, event))
        self.path.write_text("密信到了。", encoding="utf-8")
        with self.assertRaises(HistoryError):
            record(self.snap, 8, "密信", "读者", 0, "密信到了。")
        with self.assertRaises(ValueError):
            recall(self.root, book, event)

    def open_window(self):
        fake = Fake("codex", "Codex")
        panel = Sidebar(self.root, {"codex": fake}, False)
        self.addCleanup(panel.close)
        self.addCleanup(self.assertFalse, fake.requests)
        self.enterContext(patch.object(Workshop, "showNormal",
                                       lambda w: w.setAttribute(Qt.WA_DontShowOnScreen) or w.show()))
        self.enterContext(patch.object(Workshop, "activateWindow"))
        self.enterContext(patch.object(Workshop, "raise_"))
        wait_for(lambda: panel.reading.current)
        panel.preview.moveCursor(QTextCursor.Start)
        self.assertTrue(panel.preview.find("密信到了。"))
        panel.continuity_action.trigger()
        return panel, panel.tools[ContinuityWindow]

    def test_add_recall_supplement_deadline_correction_and_reopen(self):
        panel, w = self.open_window()
        self.assertEqual(w.at.value(), 8)
        w.add.click()
        w.topic.setText("密信")
        w.due.setValue(12)
        w.save.click()
        wait_for(lambda: w.job is None)
        self.assertEqual(w.table.rowCount(), 1, w.status.text())
        data = self.archive.read_text("utf-8")
        self.assertNotIn("未摘录内容", data)
        self.assertNotIn(str(self.root), data)
        w.locate.click()
        wait_for(lambda: w.job is None)
        self.assertEqual(w.original.textCursor().selectedText(), "密信到了。")
        w.show_page(0)
        add_draft(self.root, "阿舟展开密信。", 1, "5", "第十五章 拆信")
        panel._manual_reload()
        wait_for(lambda: panel.reading.current and "第十五章" in panel.reading.current.title)
        panel.preview.moveCursor(QTextCursor.Start)
        self.assertTrue(panel.preview.find("阿舟展开密信。"))
        w.more.click()
        w.who.setText("阿舟")
        w.save.click()
        wait_for(lambda: w.job is None)
        self.assertEqual(w.at.value(), 15, w.status.text())
        w.person.setText("阿舟")
        self.assertIn("阿舟", w.table.item(0, 1).text())
        w.at.setValue(12)
        self.assertIn("需核查", w.table.item(0, 1).text())
        self.assertEqual(w.log.count(), 2)
        w.due_only.setChecked(True)
        self.assertEqual(w.table.item(0, 6).text(), "本章到期")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            w.actions[2].click()
        self.assertFalse(w.topics["密信"].paid)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            w.actions[0].click()
            w.actions[1].click()
            self.assertEqual(w.topics["密信"].due, 15)
            self.assertTrue(w.due_only.isChecked())
            self.assertEqual(w.table.rowCount(), 0)
            w.at.setValue(15)
            w.actions[2].click()
            self.assertEqual(w.topics["密信"].paid, 15)
            w.due_only.setChecked(False)
            w.log.setCurrentRow(w.log.count() - 1)
            w.remove.click()
        w.close()
        panel.continuity_action.trigger()
        reopened = panel.tools[ContinuityWindow]
        self.assertEqual(reopened.topics["密信"].advanced, 12)
        self.assertFalse(reopened.topics["密信"].paid)

    def test_open_window_never_imports_other_works(self):
        panel, w = self.open_window()
        other = replace(self.snap, chapter_id="另一个账号/作品/卷/章")
        panel.reading = replace(panel.reading, current=other)
        w.add.click()
        self.assertEqual(w.pages.currentIndex(), 0)
        self.assertIn("换作品", w.status.text())
        self.assertFalse(self.archive.exists())

    def test_damaged_archive_or_external_edits_never_overwritten(self):
        panel, w = self.open_window()
        w.add.click()
        w.topic.setText("密信")
        self.archive.write_text("{", encoding="utf-8")
        w.save.click()
        wait_for(lambda: w.job is None)
        self.assertEqual(w.pages.currentIndex(), 1)
        self.assertEqual(self.archive.read_text("utf-8"), "{")
        w.close()
        panel.continuity_action.trigger()
        self.assertFalse(panel.tools[ContinuityWindow].pages.isEnabled())
