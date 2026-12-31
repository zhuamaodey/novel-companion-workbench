"""只用项目内临时虚构稿，验证改稿范围、证据及两次发送。"""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from companion.history import HistoryError, scan
from companion.impact import Material, analyze, catalog, prepare, reread, selected_text
from companion.impact_window import ImpactWindow
from companion.panel import Sidebar
from companion.reading import MAX_TEXT
from main import create_app
from tests.test_panel import add_draft, wait_for
from tests.test_workshops import Scripted


CHANGE = {"kind": "物件", "summary": "钥匙交付时间推迟。", "before": "她递出钥匙。", "after": "她收起钥匙。"}
FIRST = {"chapter": 7, "quote": "他用钥匙开了门。", "reason": "检查钥匙出处。"}
SECOND = {"chapter": 8, "quote": "他把钥匙还给她。", "reason": "检查归还动机。"}
RESULT = {"changes": [{**CHANGE, "hits": [FIRST, SECOND]}]}


class ImpactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.root = Path(__file__).parent / ("im" + uuid4().hex[:8])
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        add_draft(self.root, "不应发送的前文", 6, "5", "第5章")
        add_draft(self.root, "旧版前情\n她递出钥匙。", 8, "6", "第六章 仅本地标题")
        add_draft(self.root, "新版前情\n她收起钥匙。", 9, "6", "第六章 仅本地标题")
        add_draft(self.root, "已弃用", 1, "7", "第7章")
        self.follow = add_draft(self.root, "🌙入夜。\n他用钥匙开了门。", 2, "7", "第7章")
        add_draft(self.root, "他把钥匙还给她。", 0, "8", "还钥匙")
        self.new, self.old, self.previous, self.seven, _, self.eight = scan(self.root)
        self.later = [(8, self.eight), (7, self.seven)]

    def test_select_versions_same_book_and_chapter_order(self):
        foreign = replace(self.eight, chapter_id="x/y/z/w")
        backup = replace(self.old, _root=self.root / "其他历史")
        with patch("companion.impact.scan", return_value=[foreign, backup, *scan(self.root)]):
            versions, options = catalog(self.root, self.new)
        self.assertEqual(versions, [self.new, self.old])
        self.assertEqual(options, [self.previous, self.seven, self.eight])
        for old, new, later in [
            (self.old, self.old, self.later), (self.new, self.old, self.later),
            (self.old, self.seven, self.later), (backup, self.new, self.later),
            (self.old, self.new, []), (self.old, self.new, [(5, self.previous)]),
            (self.old, self.new, [(9, self.previous)]), (self.old, self.new, [(8, foreign)]),
            (self.old, self.new, [(7, self.seven), (7, self.eight)]),
            (self.old, self.new, [(7, self.eight), (8, self.eight)]),
        ]:
            with self.assertRaises(ValueError), patch("companion.impact.read_snapshot") as read:
                prepare(old, new, 6, later)
            read.assert_not_called()
        material = prepare(self.old, self.new, 6, self.later)
        with self.assertRaisesRegex(ValueError, "改稿章号"):
            prepare(self.old, self.new, 4, [(5, self.previous)])
        self.assertEqual(list(material.later), [7, 8])
        self.assertIn("-她递出钥匙。", material.diff())
        self.assertIn("+她收起钥匙。", material.diff())

    def test_changed_file_identical_versions_and_length(self):
        with patch("companion.impact.read_snapshot", return_value="相同文本"):
            with self.assertRaisesRegex(ValueError, "相同"):
                prepare(self.old, self.new, 6, self.later)
        with patch("companion.impact.read_snapshot", side_effect=["甲", "乙", "正文" * MAX_TEXT]):
            with self.assertRaisesRegex(ValueError, "40,000"):
                prepare(self.old, self.new, 6, self.later)
        self.follow.write_text("版本已变", encoding="utf-8")
        with self.assertRaises(HistoryError):
            prepare(self.old, self.new, 6, self.later)

    def test_unverified_old_new_or_later_quotes_never_pass(self):
        data = Material(6, "她递出钥匙。", "她收起钥匙。", {7: "哈哈哈", 8: SECOND["quote"]})
        hits = [None, FIRST, {**FIRST, "chapter": True}, {**FIRST, "quote": "哈哈"},
                {**FIRST, "quote": SECOND["quote"]}, {**FIRST, "chapter": 9}, SECOND]
        response = {"changes": [{**CHANGE, "before": "无依据", "hits": [FIRST]},
                                {**CHANGE, "after": "无依据", "hits": [FIRST]},
                                {**CHANGE, "hits": hits}]}
        rows, rejected = analyze(data, Mock(return_value=response))
        self.assertEqual(rejected, 8)
        self.assertEqual([r.chapter for r in rows], [8])
        rows, rejected = analyze(data, Mock(return_value={"changes": [{**CHANGE, "hits": []}]}))
        self.assertEqual((rows[0].chapter, rejected), (None, 0))
        with self.assertRaises(ValueError):
            selected_text(rows)
        with self.assertRaises(ValueError):
            selected_text([])
        with self.assertRaises(ValueError):
            analyze(data, Mock(return_value={"changes": None}))

    def test_additions_deletions_and_incomplete_reviews(self):
        changes = [
            {"kind": "知情人", "before": "", "after": "小王看见了。", "summary": "新增证人", "hits": [FIRST]},
            {"kind": "时间", "before": "黎明。", "after": "", "summary": "删去时间", "hits": [FIRST]},
        ]
        data = Material(6, "黎明。", "小王看见了。", {7: FIRST["quote"]})
        rows, rejected = analyze(data, Mock(return_value={"changes": changes}))
        self.assertEqual((len(rows), rejected), (2, 0))
        with self.assertRaises(ValueError):
            reread(rows, Mock(return_value={"1": {"motive": "缺依据", "pace": "自然"}}))

    def window(self):
        self.codex, self.claude = Scripted("codex"), Scripted("claude")
        side = Sidebar(self.root, {"codex": self.codex, "claude": self.claude}, False)
        self.addCleanup(side.close)
        wait_for(lambda: side.reading.current)
        with patch.object(ImpactWindow, "showNormal"), patch.object(ImpactWindow, "raise_"), \
                patch.object(ImpactWindow, "activateWindow"):
            side.impact_action.trigger()
        window = side.tools[ImpactWindow]
        wait_for(lambda: window.job is None)
        return window

    def test_window_freezes_material_and_only_sends_checked_scene(self):
        w = self.window()
        self.assertEqual(w.number.value(), 6)
        self.assertTrue(w.candidates.isRowHidden(0))
        w.candidates.item(1, 0).setCheckState(Qt.Checked)
        w.candidates.item(2, 0).setCheckState(Qt.Checked)
        w.check.click()
        self.assertIn("补全", w.status.text())
        w.candidates.item(2, 1).setText("8")
        w.check.click()
        wait_for(lambda: w.job is None)
        self.assertEqual(w.pages.currentIndex(), 1, w.status.text())
        self.assertFalse(self.claude.requests or self.codex.requests)
        self.follow.write_text("不应读取新版本", encoding="utf-8")
        self.codex.results = [RESULT]
        w.send.click()
        wait_for(lambda: w.job is None)
        self.assertEqual(w.pages.currentIndex(), 2, w.status.text())
        self.assertEqual(w.table.rowCount(), 2)
        prompt = self.codex.requests[0]
        for excluded in ("仅本地标题", "前文", "已弃用", "不应读取新版本", str(self.root)):
            self.assertNotIn(excluded, prompt)
        sent = json.loads(prompt.split("\n材料\n")[1])
        self.assertEqual(list(sent["后文"]), ["7", "8"])
        self.assertIn("新版前情", sent["新版"])
        for index, quote in enumerate((FIRST["quote"], CHANGE["before"], CHANGE["after"])):
            w.source.setCurrentIndex(index)
            self.assertEqual(w.original.textCursor().selectedText(), quote)
        w.choose.click()
        self.assertEqual(w.pages.currentIndex(), 2)
        w.table.item(0, 0).setCheckState(Qt.Checked)
        w.choose.click()
        self.assertEqual(w.pages.currentIndex(), 3)
        self.assertFalse(self.claude.requests)
        self.claude.results = [{"1": {"motive": "核对动机", "pace": "有跳跃"}}]
        w.reread.click()
        wait_for(lambda: w.job is None)
        self.assertEqual(w.pages.currentIndex(), 4, w.status.text())
        forwarded = self.claude.requests[0]
        self.assertTrue(forwarded.endswith(w.excerpts.toPlainText()))
        self.assertIn(FIRST["quote"], forwarded)
        for excluded in ("前情", "入夜", FIRST["reason"], SECOND["quote"], CHANGE["summary"]):
            self.assertNotIn(excluded, forwarded)
        self.assertIn("有跳跃", w.reviews.toPlainText())

    def test_no_evidence_then_retry(self):
        w = self.window()
        w.candidates.item(1, 0).setCheckState(Qt.Checked)
        w.check.click()
        wait_for(lambda: w.job is None)
        self.codex.results = [RESULT, {"changes": []}]
        for expected in (1, 0):
            w.send.click()
            wait_for(lambda: w.job is None)
            self.assertEqual(w.table.rowCount(), expected)
            w.show_page(1)
        self.assertFalse(w.choose.isEnabled())
        self.assertFalse(w.original.toPlainText())
        self.assertFalse(self.claude.requests)
