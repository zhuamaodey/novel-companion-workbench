"""仅在测试子目录生成虚构拆书 TXT。"""
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from companion.comparison import Chapter
from companion.sources import from_files


class SourceTests(unittest.TestCase):
    def setUp(self):
        # Windows 受限进程可能无法访问 Python 3.13 创建的 0700 临时目录。
        self.root = Path(__file__).parent / f"txt-{uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)

    def test_one_book_split_in_source_order(self):
        path = self.root / "虚构.TXT"
        data = ("略过简介和空目录项\r\n第一章 空目录\r\n"
                "　第一卷 第〇三章 开门\r\n　　甲说第四章尚未写完。\r\n\r\n门开了。\r\n"
                "第 ２ 回\r\n乙转身。\r\n第十节天明\r\n天亮了。").encode("utf-16")
        path.write_bytes(data)
        chapters = from_files((path,))
        self.assertEqual(chapters, (
            Chapter("第一卷 第〇三章 开门", "　　甲说第四章尚未写完。\n\n门开了。"),
            Chapter("第 ２ 回", "乙转身。"), Chapter("第十节天明", "天亮了。"),
        ))
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_multiple_files_keep_order_and_one_chapter_per_file(self):
        first, second = self.root / "2.txt", self.root / "1.txt"
        first.write_bytes("第二章\n青石\n第三章\n落水".encode("utf-8-sig"))
        second.write_bytes("<p>第一场</p><div>晴天。</div>".encode("utf-8"))
        expected = Chapter("1", "第一场\n晴天。")
        self.assertEqual(from_files((first, second)), (
            Chapter("2", "第二章\n青石\n第三章\n落水"), expected,
        ))
        self.assertEqual(from_files((second,)), (expected,))
        with self.assertRaises(ValueError):
            from_files((first, first))

    def test_bad_inputs_are_redacted(self):
        path = self.root / "不应回显.txt"
        for data in (b"", b"\xff", b"abc\x00", "第一章\n第二章".encode("utf-8")):
            path.write_bytes(data)
            with self.assertRaises(ValueError) as error:
                from_files((path,))
            self.assertNotIn(path.stem, str(error.exception))
        for paths in ((), (path.with_suffix(".md"),), (self.root / "缺失.txt",)):
            with self.assertRaises(ValueError):
                from_files(paths)

    def test_reject_links_file_changes_and_cumulative_oversize(self):
        one, two = self.root / "a.txt", self.root / "b.txt"
        for path in (one, two):
            path.write_bytes(b"abc")
        with patch("companion.sources._state", return_value=None), patch.object(Path, "open"):
            with self.assertRaisesRegex(ValueError, "链接"):
                from_files((one,))
            Path.open.assert_not_called()
        with patch("companion.sources._state", side_effect=[(1, 2, 3, 4), (1, 5, 3, 4)]):
            with self.assertRaisesRegex(ValueError, "变动"):
                from_files((one,))
        with patch("companion.sources.MAX_IMPORT_BYTES", 5):
            with self.assertRaisesRegex(ValueError, "合计"):
                from_files((one, two))
