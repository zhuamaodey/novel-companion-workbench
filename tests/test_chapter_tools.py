"""章号、作品隔离、原句定位与本地记录。全部使用虚构数据。"""
from datetime import datetime
from pathlib import Path
import shutil
import unittest
from uuid import uuid4

from PyQt5.QtWidgets import QApplication, QPlainTextEdit

from companion.chapter_tools import highlight, infer_number, load_entries, save_entries, work_id
from companion.history import Snapshot
from main import create_app


def snapshot(root="甲", ids="1234"):
    folder = Path(__file__).parent / root
    chapter = "/".join(c * 32 for c in ids)
    return Snapshot(folder / chapter / "样例.txt", chapter, "第十二章", 5,
                    datetime(2026, 12, 31), folder, (1, 2, 3, 4))


class ChapterToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app()

    def test_explicit_chapter_numbers(self):
        for title, expected in (
            ("第十二章 雨夜", 12), ("第一百零八章", 108), ("第一卷 第００三回", 3),
            ("第15节", 15), ("第8回", 8), ("第46章 回程", 46),
            ("第１００回", 100), ("第两千零三十章", 2030), ("第一万零一章", 10001),
            ("序章", None), ("第二卷", None), ("旧城往事", None),
            ("第0章", None), ("第十十章", None), ("第八章至第十章", None),
        ):
            with self.subTest(title=title):
                self.assertEqual(infer_number(title), expected)

    def test_identity_spans_volumes_but_never_histories_accounts_or_books(self):
        first = work_id(snapshot())
        self.assertEqual(first, work_id(snapshot(ids="1256")))
        self.assertNotIn(str(snapshot()._root), first)
        for other in (snapshot(root="乙"), snapshot(ids="9234"), snapshot(ids="1934")):
            self.assertNotEqual(first, work_id(other))

    def test_unique_quote_handles_utf16_and_paragraph_boundaries(self):
        view = QPlainTextEdit()
        text = "🔔开门。\n他取出🔑。\n交给守卫。\n尾声。"
        for quote in ("交给守卫。", "他取出🔑。\n交给守卫。"):
            self.assertTrue(highlight(view, text, quote))
            self.assertEqual(view.toPlainText(), text)
            self.assertEqual(view.textCursor().selectedText().replace("\u2029", "\n"), quote)

    def test_miss_and_ambiguous_quotes_clear_previous_selection(self):
        view = QPlainTextEdit()
        for text, quote in (("空屋", "门"), ("门开门关", "门"), ("雨雨雨", "雨雨"), ("风", "")):
            with self.subTest(text=text):
                self.assertTrue(highlight(view, "先前的门", "门"))
                self.assertFalse(highlight(view, text, quote))
                self.assertEqual(view.toPlainText(), text)
                self.assertFalse(view.textCursor().hasSelection())


class EntryTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parent / ("ch" + uuid4().hex[:8])
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        self.path = root / "样例.local.json"
        self.key = work_id(snapshot())

    def test_reopen_and_clear_only_current_book(self):
        other = work_id(snapshot(ids="1534"))
        self.assertEqual(load_entries(self.path, self.key), [])
        self.assertFalse(self.path.exists())
        notes = [{"chapter": 8, "who": ["读者"]}]
        save_entries(self.path, self.key, notes)
        self.assertEqual(load_entries(self.path, other), [])
        save_entries(self.path, other, [{"chapter": 12}])
        self.assertEqual(load_entries(self.path, self.key), notes)
        save_entries(self.path, self.key, [])
        self.assertEqual(load_entries(self.path, self.key), [])
        self.assertEqual(load_entries(self.path, other), [{"chapter": 12}])

    def test_corrupt_archive_cannot_be_overwritten(self):
        for raw in (b"{", b"[]", b"\xff\xff", b'{"a":[],"a":[]}', b'{"a":[null]}'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    load_entries(self.path, self.key)
                with self.assertRaises(ValueError):
                    save_entries(self.path, self.key, [{"chapter": 8}])
                self.assertEqual(self.path.read_bytes(), raw)

    def test_failed_serialization_preserves_saved_entries(self):
        save_entries(self.path, self.key, [{"chapter": 8}])
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            save_entries(self.path, self.key, [{"chapter": object()}])
        self.assertEqual(self.path.read_bytes(), before)
