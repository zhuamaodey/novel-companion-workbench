"""只读访问作家助手 5.25 的本地章节历史。扫描阶段只看目录项和元数据。"""

from __future__ import annotations

import codecs
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path


DEFAULT_ROOT = Path(r"E:\作家助手\LocalHistory")
MAX_BYTES = 1024 * 1024
_ID = re.compile(r"[a-fA-F0-9]{32}")
_NAME = re.compile(
    r"(?P<title>[^/\\:\x00]*)_\(字数(?P<words>[0-9]{1,9})\)_"
    r"(?P<stamp>[0-9]{4}(?:-[0-9]{2}){5})\.[tT][xX][tT]"
)
_HTML = re.compile(r"\s*<(?:!doctype html|html|body|div|p|br|h[1-6])(?=[\s/>])", re.I)
_BINARY = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]")


class HistoryError(Exception):
    """可以直接在侧栏显示的错误，不含稿件内容。"""


@dataclass(frozen=True, slots=True)
class Snapshot:
    path: Path = field(repr=False)
    chapter_id: str
    title: str = field(repr=False)
    words: int
    timestamp: datetime
    _root: Path = field(repr=False)
    _state: tuple[int, int, int, int] = field(repr=False)


def _redirected(info: os.stat_result) -> bool:
    attrs = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _check_directory(path: Path) -> None:
    # 逐层 lstat，防止上级目录被替换成符号链接或 Windows 联接点。
    if ".." in path.parts:
        raise HistoryError("请直接选择 LocalHistory 文件夹。")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if _redirected(info) or not stat.S_ISDIR(info.st_mode):
            raise HistoryError("历史目录不可用，请选择实际文件夹，避免使用链接。")


def _state(info: os.stat_result) -> tuple[int, int, int, int] | None:
    if _redirected(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _scan_dir(root: Path, folder: Path, depth: int, result: list[Snapshot]) -> None:
    for path in folder.iterdir():
        try:
            # 账号 / 作品 / 卷 / 章节。三层目录还包含大纲，不能直接递归匹配 *.txt。
            if depth < 4:
                if _ID.fullmatch(path.name):
                    info = path.lstat()
                    if stat.S_ISDIR(info.st_mode) and not _redirected(info):
                        _scan_dir(root, path, depth + 1, result)
                continue
            match = _NAME.fullmatch(path.name)
            if not match:
                continue
            try:
                stamp = datetime.strptime(match["stamp"], "%Y-%m-%d-%H-%M-%S")
            except ValueError:
                continue
            state = _state(path.lstat())
            if state and state[2]:
                result.append(Snapshot(
                    path, folder.relative_to(root).as_posix(), match["title"] or "未命名章节",
                    int(match["words"]), stamp, root, state,
                ))
        except FileNotFoundError:
            # 作家助手可能在扫描过程中清理旧版本。
            continue


def scan(root: Path = DEFAULT_ROOT) -> list[Snapshot]:
    """只索引四层目录下的章节，按文件名中的保存时间倒序排列。"""
    root = Path(root).absolute()
    entries: list[Snapshot] = []
    try:
        _check_directory(root)
        _scan_dir(root, root, 0, entries)
    except OSError as exc:
        raise HistoryError("无法访问历史目录，请检查 LocalHistory 路径和读取权限。") from exc
    entries.sort(key=lambda s: (s.timestamp, s._state[3], s.path), reverse=True)
    return entries


class _Paragraphs(HTMLParser):
    """将编辑器的 HTML 段落转换为纯文本，不加载任何外部资源。"""

    _blocks = {"div", "p", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}
    _skip = {"head", "script", "style", "template"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def _break(self) -> None:
        if self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_starttag(self, tag, attrs):
        if tag in self._skip:
            self.hidden += 1
        if not self.hidden:
            if tag == "br":
                self.parts.append("\n")
            elif tag in self._blocks:
                self._break()

    def handle_endtag(self, tag):
        if tag in self._skip:
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden and tag in self._blocks:
            self._break()

    def handle_data(self, data):
        if not self.hidden and not ("\n" in data and not data.strip()):
            self.parts.append(data.replace("\xa0", " "))


def _decode(data: bytes) -> str:
    encoding = "utf-16" if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    try:
        text = data.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError as exc:
        raise HistoryError("历史文件编码不支持或已加密，请检查本地版本。") from exc
    if _BINARY.search(text):
        raise HistoryError("历史文件含有二进制数据或已加密，已停止读取。")
    if _HTML.match(text):
        parser = _Paragraphs()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    if not text.strip():
        raise HistoryError("该版本没有可读正文，请等待下次保存。")
    return text.strip("\n")


def read_snapshot(snapshot: Snapshot) -> str:
    """按扫描时的标识读取单个快照。写入、替换或删除时拒绝返回不完整的稿子。"""
    path = snapshot.path
    changed = "此版本已变动或正在保存，请刷新后重试。"
    if (not path.is_relative_to(snapshot._root)
            or path.parent.relative_to(snapshot._root).as_posix() != snapshot.chapter_id
            or not _NAME.fullmatch(path.name)):
        raise HistoryError("历史版本路径无效。")
    if snapshot._state[2] > MAX_BYTES:
        raise HistoryError("历史文件超过 1 MiB，请选择更小的章节版本。")
    try:
        _check_directory(path.parent)
        if _state(path.lstat()) != snapshot._state:
            raise HistoryError(changed)
        with path.open("rb") as stream:
            if _state(os.fstat(stream.fileno())) != snapshot._state:
                raise HistoryError(changed)
            data = stream.read(MAX_BYTES + 1)
            if len(data) != snapshot._state[2] or _state(os.fstat(stream.fileno())) != snapshot._state:
                raise HistoryError(changed)
        if _state(path.lstat()) != snapshot._state:
            raise HistoryError(changed)
    except OSError as exc:
        raise HistoryError("历史文件已移除或暂时无法读取，请刷新后重试。") from exc
    return _decode(data)
