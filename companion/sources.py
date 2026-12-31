"""只读导入作者点选的拆书 TXT。章名和正文只在内存中保留。"""
from itertools import islice
import os
from pathlib import Path
import re

from .comparison import Chapter
from .history import HistoryError, _check_directory, _decode, _state


MAX_IMPORT_BYTES = 32 * 1024 * 1024
MAX_CHAPTERS = 20000
_NUMBER = r"第[ \t　]*[0-9０-９零〇一二三四五六七八九十百千万两]{1,12}[ \t　]*"
_HEADING = re.compile(
    rf"^[ \t　]*((?:{_NUMBER}卷[ \t　]*)?{_NUMBER}[章回节][^\n]{{0,80}})$", re.MULTILINE
)


def _read(path: Path, remaining: int) -> tuple[str, int]:
    if path.suffix.lower() != ".txt" or ":" in path.name:
        raise ValueError("请选择 TXT 文件。")
    changed = "TXT 已发生变动，请重新选择。"
    try:
        _check_directory(path.parent)
        state = _state(path.lstat())
        if not state:
            raise ValueError("请选择普通 TXT 文件，避免使用链接。")
        size = state[2]
        if size > remaining:
            raise ValueError("每次导入的 TXT 合计不能超过 32 MiB，请先分卷。")
        with path.open("rb") as stream:
            if _state(os.fstat(stream.fileno())) != state:
                raise ValueError(changed)
            data = stream.read(size + 1)
            if len(data) != size or _state(os.fstat(stream.fileno())) != state:
                raise ValueError(changed)
        if _state(path.lstat()) != state:
            raise ValueError(changed)
    except OSError:
        raise ValueError("无法读取 TXT，请检查文件和读取权限。") from None
    try:
        return _decode(data), size
    except HistoryError:
        raise ValueError("TXT 无有效正文，请检查是否为 UTF-8 或带 BOM 的 UTF-16 文本。") from None


def _split(title: str, text: str) -> tuple[Chapter, ...]:
    # 忽略首个章标题之前的简介和无正文的目录项。保留段首空格以便回查原句。
    headings = list(islice(_HEADING.finditer(text), MAX_CHAPTERS + 1))
    if not headings:
        return (Chapter(title, text),)
    if len(headings) > MAX_CHAPTERS:
        raise ValueError("章标题超过 20,000 个，请先分卷。")
    chapters = []
    for i, heading in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        body = text[heading.end():end].strip("\n")
        if body.strip():
            chapters.append(Chapter(heading[1].strip(), body))
    if not chapters:
        raise ValueError("只找到章标题，请选择含正文的 TXT。")
    return tuple(chapters)


def from_files(paths: tuple[Path, ...]) -> tuple[Chapter, ...]:
    """单文件按独立行的章标题切分，多文件按传入顺序每个文件作为一章。"""
    if not paths or len(set(paths)) != len(paths):
        raise ValueError("请选择不重复的 TXT 文件。")
    chapters = []
    remaining = MAX_IMPORT_BYTES
    for path in paths:
        text, size = _read(path.absolute(), remaining)
        remaining -= size
        if len(paths) == 1:
            return _split(path.stem, text)
        chapters.append(Chapter(path.stem, text))
    return tuple(chapters)
