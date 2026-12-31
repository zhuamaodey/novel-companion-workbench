"""章节工具共用的作品范围、章号提示、原句定位和本地记录。"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import unicodedata

from PyQt5.QtCore import QIODevice, QSaveFile
from PyQt5.QtGui import QTextCursor

from .history import Snapshot, _state


def work_id(snapshot: Snapshot) -> str:
    # LocalHistory 的层级是账号/作品/卷/章。备份根目录也分开处理。
    book = snapshot._root.joinpath(*snapshot.chapter_id.split("/")[:2])
    return sha256(os.path.normcase(str(book)).encode("utf-8")).hexdigest()


_CHAPTER = re.compile(r"第\s*([0-9零〇一二两三四五六七八九十百千万]+)\s*[章回节]")
_UNITS = {"十": 10, "百": 100, "千": 1000}


def _section(value: str) -> int:
    if not any(ch in _UNITS for ch in value):
        return int("".join(str(int(unicodedata.numeric(c))) for c in value))
    total, last, digit = 0, 10000, None
    for ch in value:
        if ch in _UNITS:
            unit = _UNITS[ch]
            if unit >= last or (digit is None and (total or unit != 10)):
                raise ValueError
            total += (digit or 1) * unit
            last, digit = unit, None
        elif ch not in "零〇":
            if digit is not None:
                raise ValueError
            digit = int(unicodedata.numeric(ch))
    return total + (digit or 0)


def infer_number(title: str) -> int | None:
    """仅提示明确标出的章序，重名或特殊编号由作者核对。"""
    matches = _CHAPTER.findall(unicodedata.normalize("NFKC", title))
    if len(matches) != 1 or len(matches[0]) > 14:
        return None
    raw = matches[0].replace("两", "二")
    try:
        if raw.isascii():
            number = int(raw)
        elif any(c.isascii() for c in raw) and any(c in "十百千万" for c in raw):
            return None
        elif "万" in raw:
            high, low = raw.split("万")
            number = _section(high) * 10000 + (_section(low) if low else 0)
        else:
            number = _section(raw)
    except ValueError:
        return None
    return number if 1 <= number <= 999999 else None


def highlight(view, text: str, quote: str) -> bool:
    """仅定位唯一原句。Qt 的字符位置按 UTF-16 计数。"""
    view.setPlainText(text)
    start = text.find(quote)
    if not quote.strip() or start < 0 or start != text.rfind(quote):
        return False
    pos = len(text[:start].encode("utf-16-le")) // 2
    cursor = view.textCursor()
    cursor.setPosition(pos)
    cursor.setPosition(pos + len(quote.encode("utf-16-le")) // 2, QTextCursor.KeepAnchor)
    view.setTextCursor(cursor)
    view.centerCursor()
    return True


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _read(path: Path) -> dict:
    try:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return {}
        if _state(info) is None:
            raise ValueError
        records = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        if not isinstance(records, dict) or any(
            not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
            for rows in records.values()
        ):
            raise ValueError
        return records
    except (OSError, ValueError, RecursionError):
        raise ValueError(f"无法读取 {path.name}，请检查本地记录。原文件未覆盖。") from None


def load_entries(path: Path, work: str) -> list[dict]:
    return _read(path).get(work, [])


def save_entries(path: Path, work: str, entries: list[dict]) -> None:
    records = _read(path)
    records[work] = entries
    try:
        data = json.dumps(records, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        output = QSaveFile(str(path))
        if not output.open(QIODevice.WriteOnly) or output.write(data) != len(data) or not output.commit():
            raise OSError
    except (OSError, ValueError, TypeError, RecursionError):
        raise ValueError(f"无法保存 {path.name}，请检查目录权限和记录内容。") from None
