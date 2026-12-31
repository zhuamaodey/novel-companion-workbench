"""本机归并、失效重提和两种侧栏入口，不读取作者的历史或裁决文件。"""
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import QApplication

from companion.panel import Sidebar
from companion.verdicts import Decision, digest, group
from companion.verdict_window import VerdictWindow
from companion.workshop import Workshop
from main import create_app
from tests.test_panel import add_draft, wait_for
from tests.test_workshops import Scripted

TEXT = "🔔敲过三声。\n钟楼的门开了。台阶上有一封信。"
READER = "「钟楼的门」开门前的停顿很有效。"
CHECK = "「门开了。」钥匙还在信使手里，谁开的门？"


class VerdictTests(unittest.TestCase):
    def test_group_by_sentence_without_dropping_disagreements(self):
        issues = group(TEXT, f"{READER}\n{READER}\n2. “一封信”谁留的？", CHECK)
        self.assertEqual(len(issues), 2)
        self.assertEqual(issues[0].quote, "钟楼的门开了。")
        self.assertEqual(issues[0].claude, (READER,))
        self.assertEqual(issues[0].codex, (CHECK,))
        self.assertEqual(issues[1].quote, "台阶上有一封信。")

    def test_unlocated_missing_and_ambiguous_are_not_merged(self):
        missing = "「不存在」疑问"
        unlocated = "他是否看见「门」？"
        issues = group("雨雨雨", unlocated + "\n「雨雨」问", missing)
        self.assertEqual([i.quote for i in issues], ["", "", ""])
        issues = group("门开了。", "「门开了。」谁？", "「门开了。」如何？",
                       chapter_text="门开了。灯亮了。门开了。")
        self.assertEqual(len(issues), 2)
        self.assertTrue(all(not item.quote for item in issues))

    def test_check_scope_and_revision(self):
        issue = group(TEXT, READER, CHECK)[0]
        proof = issue.evidence("档案一")
        old = Decision(digest("chapter"), 8, 12, issue.quote, digest(TEXT), proof, "有意安排")
        self.assertEqual(old.check(8, 12, digest(TEXT), proof), "有意安排")
        for chapter, at, text, evidence in (
            (9, 10, TEXT, proof), (8, 13, TEXT, proof), (8, 11, TEXT + "新证据", proof),
            (8, 11, TEXT, issue.evidence("档案二")),
            (8, 11, TEXT, group(TEXT, READER, CHECK + "补证")[0].evidence("档案一")),
        ):
            self.assertNotEqual(old.check(chapter, at, digest(text), evidence), "有意安排")
        with self.assertRaises(ValueError):
            Decision(digest("chapter"), 8, 7, issue.quote, digest(TEXT), proof, "已改")


class VerdictWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.root = Path(__file__).parent / ("vt" + uuid4().hex[:8])
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.archive = self.root / "审稿裁决.local.json"
        self.enterContext(patch("companion.verdict_window.ARCHIVE", self.archive))
        self.enterContext(patch.object(Workshop, "showNormal",
                                       lambda w: w.setAttribute(Qt.WA_DontShowOnScreen) or w.show()))
        self.enterContext(patch.object(Workshop, "activateWindow"))
        self.enterContext(patch.object(Workshop, "raise_"))
        self.claude, self.codex = Scripted("claude"), Scripted("codex")
        add_draft(self.root, TEXT, title="第八章 钟声")
        self.side = Sidebar(self.root, {"claude": self.claude, "codex": self.codex}, False)
        self.addCleanup(self.side.close)
        self.assertFalse(self.side.verdict_action.isEnabled())
        self.assertFalse(self.side.impact_action.isEnabled())
        self.assertFalse(self.side.continuity_action.isEnabled())
        wait_for(lambda: self.side.reading.current)

    def manual(self, claude=READER, codex=CHECK):
        self.side.verdict_action.trigger()
        w = self.side.tools[VerdictWindow]
        w.inputs[0].setPlainText(claude)
        w.inputs[1].setPlainText(codex)
        return w

    def test_mark_fold_restore_expire_and_revoke(self):
        w = self.manual()
        self.assertEqual(w.chapter.value(), 8)
        self.assertEqual(w.as_of.text(), "8")
        w.merge.click()
        self.assertEqual(w.items.count(), 1)
        self.assertEqual(w.source.textCursor().selectedText(), "钟楼的门开了。")
        self.assertEqual([v.toPlainText() for v in w.views], [READER, CHECK])
        self.assertFalse(self.archive.exists())
        w.through.setValue(12)
        w.decide[0].click()
        self.assertIn("待改", w.items.item(0).text())
        w.decide[2].click()
        self.assertEqual(w.items.count(), 0)
        w.close()
        data = self.archive.read_text("utf-8")
        for private in (str(self.root), CHECK, READER, "敲过三声", "台阶上"):
            self.assertNotIn(private, data)
        w = self.manual()
        w.as_of.setValue(12)
        w.merge.click()
        self.assertEqual(w.items.count(), 0)
        w.include.click()
        self.assertIn("有意安排", w.items.item(0).text())
        w._form()
        w.as_of.setValue(13)
        w.merge.click()
        self.assertIn("超出适用章", w.items.item(0).text())
        w._form()
        w.log.click()
        self.assertEqual(w.saved.count(), 1)
        w.remove.click()
        self.assertEqual(w.saved.count(), 0)
        self.assertFalse(self.claude.requests or self.codex.requests)

    def test_new_evidence_and_other_chapter_do_not_fold(self):
        w = self.manual()
        w.merge.click()
        w.decide[1].click()
        w.close()
        w = self.manual(codex=CHECK + "新证据")
        w.merge.click()
        self.assertIn("依据变化", w.items.item(0).text())
        add_draft(self.root, TEXT, second=1, key="5", title="第八章 同名不同章")
        self.side._manual_reload()
        wait_for(lambda: self.side.reading.current)
        self.side.verdict_action.trigger()
        self.assertIn("仍显示", w.status.text())
        w.close()
        w = self.manual()
        w.merge.click()
        self.assertIn("未裁决", w.items.item(0).text())

    def test_fast_review_freezes_text_and_does_not_resend(self):
        self.claude.results = [READER]
        self.codex.results = [CHECK]
        self.side.ai_buttons["codex"].click()
        self.side.send.click()
        self.assertFalse(self.side.review_verdict.isEnabled())
        wait_for(lambda: not self.side._busy())
        add_draft(self.root, "更新的历史", second=1, key="6", title="第九章")
        self.side._manual_reload()
        wait_for(lambda: self.side.reading.current)
        self.side.review_verdict.click()
        w = self.side.tools[VerdictWindow]
        self.assertEqual(w.text, TEXT)
        self.assertEqual(w.chapter.value(), 8)
        w.merge.click()
        self.assertEqual(w.items.count(), 1)
        self.assertEqual([v.toPlainText() for v in w.views], [READER, CHECK])
        self.assertEqual(len(self.codex.requests), 1)
        self.assertEqual(len(self.claude.requests), 1)
        self.assertFalse(self.archive.exists())

    def test_select_missing_anchor_and_preserve_corruption(self):
        w = self.manual("门开的时机很巧。")
        w.merge.click()
        self.assertEqual(w.items.count(), 2)
        self.assertFalse(w.decide[0].isEnabled())
        w.source.moveCursor(QTextCursor.Start)
        self.assertTrue(w.source.find("门开了。"))
        w.attach.click()
        self.assertEqual(w.items.count(), 1)
        self.archive.write_text("损坏", encoding="utf-8")
        w.decide[0].click()
        self.assertEqual(self.archive.read_text("utf-8"), "损坏")
        self.assertIn("无法读取", w.status.text())
        w._form()
        w.merge.click()
        self.assertEqual(w.pages.currentIndex(), 0)
