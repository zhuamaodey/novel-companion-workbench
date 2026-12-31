"""全部用临时目录内的虚构文本，不访问作者的历史目录。"""

import stat
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from companion.history import MAX_BYTES, HistoryError, _state, read_snapshot, scan


class HistoryTests(unittest.TestCase):
    def setUp(self):
        # Windows 应用沙箱的默认临时目录过长，无法再放四级 32 字符目录。
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix="h")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "测试" / "LocalHistory"
        self.chapter = self.root.joinpath(*[i * 32 for i in "abCd"])
        self.chapter.mkdir(parents=True)

    def make(self, text="窗外有星光。", title="第一章", stamp="2026-07-08-09-10-11",
             directory=None, encoding="utf-8"):
        path = (directory or self.chapter) / f"{title}_(字数5)_{stamp}.txt"
        path.write_bytes(text.encode(encoding))
        return path

    def test_metadata_only_and_latest_first(self):
        self.make(title="旧章名")
        self.make(title="新_章名", stamp="2026-07-08-09-10-15")
        other = self.chapter.with_name("1" * 32)
        other.mkdir()
        self.make(title="新_章名", stamp="2026-07-08-09-10-13", directory=other)
        with patch.object(Path, "open", side_effect=AssertionError("扫描时不应打开正文")):
            newest, middle, oldest = scan(self.root)
        self.assertEqual((newest.title, newest.words), ("新_章名", 5))
        self.assertEqual(newest.timestamp, datetime(2026, 7, 8, 9, 10, 15))
        self.assertEqual(newest.chapter_id, oldest.chapter_id)
        self.assertNotEqual(newest.chapter_id, middle.chapter_id)

    def test_excludes_non_chapters_and_bad_names(self):
        self.make(directory=self.chapter.parent)
        self.make(title="无效日期", stamp="2026-02-30-15-00-00")
        self.make(text="")
        for path in (self.chapter / "a.txt", self.chapter / "完整目录.json"):
            path.write_bytes(b"text")
        for directory in (self.chapter / ("2" * 32), self.chapter.with_name("others")):
            directory.mkdir()
            self.make(directory=directory)
        self.assertEqual(scan(self.root), [])
        with self.assertRaises(HistoryError):
            scan(self.root / "missing")

    def test_decodes_common_encodings_preserves_indentation(self):
        for encoding in ("utf-8", "utf-8-sig", "utf-16"):
            with self.subTest(encoding=encoding):
                self.make("　　风 & 雨\r\n\r\n梦<山>外。\n", encoding=encoding)
                self.assertEqual(read_snapshot(scan(self.root)[0]), "　　风 & 雨\n\n梦<山>外。")

    def test_html_paragraphs(self):
        self.make("<p>她说&nbsp;<strong>甲&amp;乙</strong></p>\n"
                  "<p><br></p><div>天亮了<br/>雾散了</div><script>忽略</script>")
        self.assertEqual(read_snapshot(scan(self.root)[0]), "她说 甲&乙\n\n天亮了\n雾散了")

    def test_rejects_binary_invalid_empty_oversize(self):
        path = self.make()
        for data in (b"\xfe\x80", b"PK\x03\x04", b"abc\x00", b" \r\n", b"<p><br></p>",
                     b"a" * (MAX_BYTES + 1)):
            with self.subTest(size=len(data)):
                path.write_bytes(data)
                with self.assertRaises(HistoryError):
                    read_snapshot(scan(self.root)[0])

    def test_rejects_stale_and_deleted_snapshots(self):
        path = self.make()
        original = scan(self.root)[0]
        path.write_bytes(b"changed")
        with self.assertRaises(HistoryError):
            read_snapshot(original)
        current = scan(self.root)[0]
        self.assertEqual(read_snapshot(current), "changed")
        path.unlink()
        with self.assertRaises(HistoryError):
            read_snapshot(current)

    def test_rejects_escape(self):
        path = self.make()
        snapshot = scan(self.root)[0]
        outside = self.make(directory=self.root.parent)
        with self.assertRaises(HistoryError):
            read_snapshot(replace(snapshot, path=outside))
        with self.assertRaises(HistoryError):
            read_snapshot(replace(snapshot, path=self.chapter / ".." / self.chapter.name / path.name))

    def test_link_metadata_is_rejected(self):
        # 无需开启 Windows 开发人员模式或创建链接权限。
        junction = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1,
                                   st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        self.assertIsNone(_state(junction))
        self.assertIsNone(_state(SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=2)))


if __name__ == "__main__":
    unittest.main()
