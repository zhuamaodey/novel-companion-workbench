"""选章、核对固定版本、点表格回看证据。素材只在独立窗中使用。"""
from pathlib import Path

from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHeaderView, QListWidget,
    QListWidgetItem, QSizePolicy, QTableWidget, QTableWidgetItem,
)

from .comparison import BEATS, SIDES, Chapter, compare, validate
from .history import Snapshot, read_snapshot
from .sources import from_files
from .style import label
from .workshop import Workshop, action, card, reader, row


def _materialize(selections):
    """历史稿到预览时才读取。发送和定位共用这份内存版本。"""
    books = []
    for group in selections:
        works = {c.chapter_id.rsplit("/", 2)[0] for c in group if isinstance(c, Snapshot)}
        if len(works) > 1:
            raise ValueError("自稿来自不同账号或作品，请只选同一本书的章节。")
        books.append(tuple(
            Chapter(f"{ch.title} · {ch.timestamp:%m/%d %H:%M:%S}", read_snapshot(ch))
            if isinstance(ch, Snapshot) else ch for ch in group
        ))
    pair = tuple(books)
    validate(pair)
    return pair


class Selection:
    """勾选顺序就是本次章序。历史文件的保存时间不代表阅读顺序。"""
    def __init__(self, window, layout, side):
        self.window = window
        self.side = side
        self.source = ()
        self.order = []
        self.heading = label(side, "heading")
        self.files = action("选择 TXT", self._files)
        head = row(self.heading)
        head.addStretch()
        if side == "自稿":
            self.history = action("侧栏历史", self._history)
            head.addWidget(self.history)
        head.addWidget(self.files)
        layout.addLayout(head)
        self.note = label("可选一本分章 TXT，或多个单章 TXT。", "hint")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.list = QListWidget()
        self.list.setAccessibleName(f"{side}章节，按阅读顺序勾选")
        self.list.setUniformItemSizes(True)
        self.list.itemChanged.connect(self._toggle)
        layout.addWidget(self.list, 1)
        layout.addWidget(action("清空勾选", self.clear, "subtle"))

    def _files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self.window, f"选择{self.side} · 一本分章书或多个单章文件", "", "文本文件 (*.txt)")
        if paths:
            files = tuple(map(Path, paths))
            self.window.start(lambda _: from_files(files), self.populate)

    def _history(self):
        choices = self.window.parent().reading.choices
        if choices:
            self.populate(choices)
        else:
            self.window.status.setText("侧栏暂无可用章节，请刷新历史目录或选择自稿 TXT。")

    def populate(self, chapters):
        self.source = chapters
        self.order = []
        history = isinstance(chapters[0], Snapshot)
        with QSignalBlocker(self.list):
            self.list.clear()
            for chapter in chapters:
                text = chapter.title
                if history:
                    text += f"   ·   {chapter.timestamp:%Y/%m/%d %H:%M:%S}"
                item = QListWidgetItem(text, self.list)
                item.setToolTip(text)
                item.setData(Qt.UserRole, text)
                item.setCheckState(Qt.Unchecked)
        self._update()
        self.note.setText(f"{'侧栏历史' if history else 'TXT'} · {len(chapters):,} 章，按阅读顺序勾选。")
        if not history and 3 <= len(chapters) <= 5:
            for i in range(len(chapters)):
                self.list.item(i).setCheckState(Qt.Checked)
            self.note.setText("已按导入顺序勾选，取消后可重新排序。")
        if len(chapters) < 3:
            self.note.setText("不足 3 章。请多选单章文件，或检查独立行的「第 X 章」标题。")

    def clear(self):
        for index in self.order.copy():
            self.list.item(index).setCheckState(Qt.Unchecked)

    def _toggle(self, item):
        index = self.list.row(item)
        with QSignalBlocker(self.list):
            if item.checkState() == Qt.Checked:
                if len(self.order) == 5:
                    item.setCheckState(Qt.Unchecked)
                    self.window.status.setText(f"{self.side}最多选 5 章。")
                    return
                self.order.append(index)
            else:
                self.order.remove(index)
                item.setText(item.data(Qt.UserRole))
            for pos, i in enumerate(self.order, 1):
                chosen = self.list.item(i)
                chosen.setText(f"{pos:02d}  ·  {chosen.data(Qt.UserRole)}")
        self._update()
        self.window.status.clear()

    def _update(self):
        self.heading.setText(f"{self.side}  ·  已选 {len(self.order)} 章")

    def selected(self):
        return tuple(self.source[i] for i in self.order)


class CompareWindow(Workshop):
    def __init__(self, panel):
        super().__init__(panel, "拆书对照表")
        self.resize(910, min(790, panel.screen().availableGeometry().height() - 65))
        self.header.addWidget(label("独立分析  /  不写入作品档案", "small"))
        select = self.page("01   参考书与自稿各选 3–5 章，合计最多 40,000 字。序号代表阅读顺序。")
        sources = row()
        self.sides = [Selection(self, card(sources), side) for side in SIDES]
        select.addLayout(sources, 1)
        self.check = action("核对选章与全文", self._check, "send")
        self.check.setMinimumHeight(38)
        select.addWidget(self.check)
        self.show_page(0, "本地选章不会调用 AI。单个 TXT 按章标题切分，多个 TXT 每个文件算一章。")

        preview = self.page("02   逐章核对。两家会收到所选全文和章序，Claude 还会收到已核实的引文位置。")
        columns = row()
        self.pickers, self.previews = [], []
        for s, side in enumerate(SIDES):
            body = card(columns)
            body.addWidget(label(side, "heading"))
            picker = QComboBox()
            picker.setAccessibleName(f"{side}所选章节")
            picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            picker.setMinimumContentsLength(6)
            self.pickers.append(picker)
            body.addWidget(picker)
            view = reader(f"{side}发送预览")
            self.previews.append(view)
            picker.currentIndexChanged.connect(lambda index, n=s: self._preview(n, index))
            body.addWidget(view, 1)
        preview.addLayout(columns, 1)
        self.send = action("发送", self._send, "send")
        self.send.setMinimumHeight(38)
        self.back = action("回到对照表", lambda: self.show_page(2))
        self.back.hide()
        preview.addLayout(row(action("返回选章", lambda: self.show_page(0)), self.back, self.send))

        result = self.page("03   点选表格回看原句。Codex 定位证据，Claude 标出读者期待与情绪转折。")
        self.table = QTableWidget(len(BEATS), len(SIDES))
        self.table.setVerticalHeaderLabels(BEATS)
        self.table.setHorizontalHeaderLabels(SIDES)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().sectionResized.connect(self.table.resizeRowsToContents)
        self.table.currentCellChanged.connect(self._locate)
        result.addWidget(self.table, 3)
        self.location = label("", "heading")
        self.location.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        result.addWidget(self.location)
        self.original = reader("本次发送的章节原文")
        result.addWidget(self.original, 1)
        result.addLayout(row(action("核对本次全文", lambda: self.show_page(1)),
                             action("重新选章", lambda: self.show_page(0))))

    def _check(self):
        selections = tuple(side.selected() for side in self.sides)
        for name, chapters in zip(SIDES, selections):
            if not 3 <= len(chapters) <= 5:
                self.status.setText(f"{name}请选择 3 至 5 章。")
                return
        self.start(lambda _: _materialize(selections), self._ready)

    def _ready(self, books):
        self.books = books
        self.back.hide()
        total = 0
        for picker, chapters in zip(self.pickers, books):
            picker.clear()
            for i, chapter in enumerate(chapters, 1):
                total += len(chapter.text)
                picker.addItem(f"{i:02d}  ·  {chapter.title}  ·  {len(chapter.text):,} 字")
        self.send.setText(f"发送 {total:,} 字给 Codex 和 Claude")
        self.show_page(1, "仅分析这个版本。关闭窗口后清空素材和对照结果。")

    def _preview(self, side, index):
        if index >= 0:
            self.previews[side].setPlainText(self.books[side][index].text)
            self.pickers[side].setToolTip(self.pickers[side].itemText(index))

    def _send(self):
        books = self.books
        self.start(lambda ask: compare(books, ask), self._results,
                   keys=("codex", "claude"), message="正在检查两家 CLI")

    def _results(self, findings):
        self.findings = findings
        self.back.show()
        with QSignalBlocker(self.table):
            self.table.clearContents()
            for (s, b), item in findings.items():
                prefix = ""
                if item.chapter is not None:
                    chapter = self.books[s][item.chapter]
                    prefix = f"{item.chapter + 1:02d}  ·  {chapter.title}\n"
                self.table.setItem(b, s, QTableWidgetItem(prefix + item.text()))
            self.table.setCurrentCell(0, 0)
        self.show_page(2, "引文须在对应章节中唯一匹配。找不到或有歧义时不跳转。")
        self.table.resizeRowsToContents()
        self._locate(0, 0)

    def _locate(self, beat, side):
        if side < 0 or beat < 0:
            return
        finding = self.findings[side, beat]
        place = f"{SIDES[side]}  /  {BEATS[beat]}"
        if finding.chapter is None:
            self.location.setText(place)
            self.original.clear()
            self.original.setPlaceholderText(finding.text())
            return
        chapter = self.books[side][finding.chapter]
        self.location.setText(f"{place}  /  {finding.chapter + 1:02d}  ·  {chapter.title}")
        self.original.setPlainText(chapter.text)
        # Qt 光标使用 UTF-16 单元。按核实过的偏移计算，避免表情符号导致高亮错位。
        before = chapter.text[:chapter.text.index(finding.quote)]
        start = len(before.encode("utf-16-le")) // 2
        cursor = self.original.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(start + len(finding.quote.encode("utf-16-le")) // 2, QTextCursor.KeepAnchor)
        self.original.setTextCursor(cursor)
        self.original.centerCursor()
