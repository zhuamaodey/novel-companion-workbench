"""本地按章记账。只取作者指定的历史版本，切换侧栏不会改变本窗所属作品。"""
from dataclasses import asdict
from pathlib import Path

from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QCheckBox, QHeaderView, QLineEdit, QListWidget,
    QMessageBox, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
)

from .chapter_tools import highlight, infer_number, load_entries, save_entries, work_id
from .continuity import ACTIONS, MAX_CHAPTER, MAX_QUOTE, Event, as_of, recall, record
from .style import label
from .workshop import Workshop, action, reader, row

ARCHIVE = Path(__file__).resolve().parents[1] / "知情与伏笔.local.json"


def _number(title, empty=""):
    spin = QSpinBox()
    spin.setAccessibleName(title)
    spin.setRange(0 if empty else 1, MAX_CHAPTER)
    spin.setSpecialValueText(empty)
    spin.setSuffix(" 章")
    spin.setMinimumHeight(30)
    spin.setKeyboardTracking(False)
    return spin


class ContinuityWindow(Workshop):
    def __init__(self, panel):
        super().__init__(panel, "按章知情与伏笔")
        self.resize(900, min(690, panel.screen().availableGeometry().height() - 65))
        self.header.addWidget(label("本机记录  ·  不发给 AI，不写入作品档案", "small"))
        self.book = work_id(panel.reading.current)
        self.root = panel.root
        self._dashboard(infer_number(panel.reading.current.title) or 1)
        self._editor()
        detail = self.page("来源版本  /  高亮位置为保存时的唯一短引")
        self.original = reader("已核对的来源章节")
        detail.addWidget(self.original, 1)
        detail.addWidget(action("返回记录", lambda: self.show_page(0)))
        try:
            self.entries = [Event(**item) for item in load_entries(ARCHIVE, self.book)]
            as_of(self.entries, MAX_CHAPTER)
        except (ValueError, TypeError):
            self.pages.setEnabled(False)
            self.status.setText(f"无法读取 {ARCHIVE.name}，原记录未覆盖。请检查后重开。")
            return
        self._refresh()
        self.at.valueChanged.connect(self._refresh)
        self.person.textChanged.connect(self._refresh)
        self.due_only.toggled.connect(self._refresh)

    def _dashboard(self, number):
        page = self.page("按故事章序查看。填入人物名核对知情依据，缺少记录时请回原文确认。")
        self.at = _number("截至章号")
        self.at.setValue(number)
        self.person = QLineEdit()
        self.person.setPlaceholderText("核对知情人，例如读者、阿舟")
        self.due_only = QCheckBox("只看到期")
        self.add = action("记侧栏选段", lambda: self._edit(""), "send")
        page.addLayout(row(label("截至第", "heading"), self.at, self.person, self.due_only, self.add))
        headers = ("情报 / 伏笔", "知情人 · 首知章", "埋设", "最近推进", "预计", "实际", "状态")
        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for i in (0, 1):
            self.table.horizontalHeader().setSectionResizeMode(i, QHeaderView.Stretch)
        self.table.horizontalHeader().sectionResized.connect(self.table.resizeRowsToContents)
        self.table.currentCellChanged.connect(self._select)
        page.addWidget(self.table, 2)
        self.more = action("补记知情", lambda: self._edit(self._topic()))
        self.actions = [action(kind, lambda _, k=kind: self._mark(k)) for kind in ACTIONS]
        tools = row(self.more)
        tools.addStretch()
        tools.addWidget(label("按截止章操作", "hint"))
        for item in self.actions:
            tools.addWidget(item)
        page.addLayout(tools)
        self.log = QListWidget()
        self.log.setAccessibleName("所选情报的知情来源及伏笔操作记录")
        self.log.currentRowChanged.connect(self._log_selected)
        page.addWidget(self.log, 1)
        self.locate = action("回看原句", self._locate)
        self.remove = action("删除所选记录", self._remove)
        page.addLayout(row(self.locate, self.remove))

    def _editor(self):
        page = self.page("核对章号和选段。请拖选一处能独立定位的原句，最多 120 字。")
        self.caption = label("", "heading")
        self.caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.number = _number("生效章号", "请填章号")
        head = row(self.caption, label("生效章"), self.number)
        head.setStretch(0, 1)
        page.addLayout(head)
        self.source = reader("来源原文，拖选短引")
        page.addWidget(self.source, 1)
        self.topic = QLineEdit()
        self.topic.setPlaceholderText("情报或伏笔名称，例如密信的去向。相同名称合并到一行。")
        self.who = QLineEdit()
        self.who.setPlaceholderText("知情人用顿号分隔。只埋伏笔可留空。")
        self.due = _number("预计回收章号", "仅记知情")
        page.addLayout(row(label("情报名称"), self.topic))
        page.addLayout(row(label("谁已知情"), self.who, label("预计回收"), self.due))
        page.addWidget(label("确认后在本机明文保存短引、章号和记录。已埋设的伏笔补记知情时无需再填预计回收章。", "hint"))
        self.save = action("确认记录", self._save, "send")
        page.addLayout(row(action("取消", lambda: self.show_page(0)), self.save))

    def _topic(self):
        item = self.table.item(self.table.currentRow(), 0)
        return item.text() if item else ""

    def _refresh(self, *_args, select=""):
        at, who = self.at.value(), self.person.text().strip()
        selected = select or self._topic()
        self.topics = as_of(self.entries, at)
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            current = 0
            for title, topic in self.topics.items():
                if self.due_only.isChecked() and not (topic.due and topic.due <= at and not topic.paid):
                    continue
                names = "、".join(f"{n} · {ch}" for n, ch in topic.known.items()) or "—"
                if who:
                    names = f"{who} · {topic.known[who]}" if who in topic.known else "需核查 · 暂无知情依据"
                cells = (title, names, topic.planted, topic.advanced, topic.due, topic.paid, topic.state(at))
                i = self.table.rowCount()
                self.table.insertRow(i)
                if title == selected:
                    current = i
                for col, value in enumerate(cells):
                    item = QTableWidgetItem(str(value or "—"))
                    if (who and col == 1 and who not in topic.known) or (
                            col == 6 and topic.due and topic.due <= at and not topic.paid):
                        item.setForeground(Qt.darkRed)
                    self.table.setItem(i, col, item)
            if self.table.rowCount():
                self.table.setCurrentCell(current, 0)
        self.table.resizeRowsToContents()
        self._select()
        if not self.table.rowCount():
            self.status.setText("目前没有到期伏笔。" if self.due_only.isChecked() else
                                "当前范围暂无记录。请在侧栏框选原句，点「记侧栏选段」开始。")
        else:
            self.status.setText(f"截至第 {at} 章，当前显示 {self.table.rowCount()} 条。"
                                "切换侧栏章节后可补记同一作品的新来源。")

    def _select(self):
        topic = self.topics.get(self._topic())
        self.more.setEnabled(bool(topic))
        for button in self.actions:
            button.setEnabled(bool(topic and topic.planted and not topic.paid))
        self.log.clear()
        self.history = topic.events if topic else []
        for e in self.history:
            text = f"第 {e.chapter} 章  ·  {e.who}{e.kind}"
            if e.due:
                text += f"  ·  预计第 {e.due} 章回收"
            if e.quote:
                text += f"  ·  「{e.quote}」  ·  {e.stamp}"
            self.log.addItem(text)
        self.log.setCurrentRow(0 if self.history else -1)
        self._log_selected()

    def _log_selected(self):
        i = self.log.currentRow()
        self.locate.setEnabled(i >= 0 and bool(self.history[i].quote))
        self.remove.setEnabled(i >= 0)

    def _edit(self, title):
        panel = self.parent()
        snap = panel.reading.current
        if not snap or panel.reading.error or work_id(snap) != self.book:
            self.status.setText("侧栏没有本作品的可用章节。换作品请关闭本窗口再打开。")
            return
        self.snap = snap
        self.number.setValue(infer_number(snap.title) or 0)
        self.caption.setText(f"{snap.title}  ·  {snap.timestamp:%Y/%m/%d %H:%M:%S}")
        self.topic.setText(title)
        self.who.setText(self.person.text().strip() or ("" if title else "读者"))
        self.due.setValue(0)
        selected = panel._excerpt() if panel.preview.textCursor().hasSelection() else ""
        self.show_page(1)
        if not highlight(self.source, panel.reading.text, selected.strip()):
            self.status.setText(f"请拖选原句，需在全章唯一匹配且不超过 {MAX_QUOTE} 字。")

    def _save(self):
        quote = self.source.textCursor().selectedText().replace("\u2029", "\n")
        args = self.snap, self.number.value(), self.topic.text(), self.who.text(), self.due.value(), quote
        self.start(lambda _: record(*args), self._append, message="正在核对短引和版本")

    def _append(self, events):
        first = events[0]
        self._commit(self.entries + events, first.topic, max(self.at.value(), first.chapter),
                     clear_filter=bool(first.quote))

    def _commit(self, entries, title, at, *, clear_filter=False):
        try:
            as_of(entries, MAX_CHAPTER)
            if load_entries(ARCHIVE, self.book) != [asdict(e) for e in self.entries]:
                raise ValueError("本机记录已变化，请重开本窗口后再操作。")
            save_entries(ARCHIVE, self.book, [asdict(e) for e in entries])
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.entries = entries
        self.show_page(0)
        with QSignalBlocker(self.at), QSignalBlocker(self.due_only):
            self.at.setValue(at)
            if clear_filter:
                self.due_only.setChecked(False)
        self._refresh(select=title)
        self.status.setText("已更新本机记录。")

    def _mark(self, kind):
        title, at = self._topic(), self.at.value()
        topic = self.topics[title]
        what = f"延至第 {topic.due + 3} 章" if kind == "延后三章" else kind
        if self._confirm(f"第 {at} 章 · 「{title}」{what}？"):
            self._append([Event(title, at, kind)])

    def _confirm(self, message):
        answer = QMessageBox.question(self, "确认本机记录", message,
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return not self.closed and answer == QMessageBox.Yes

    def _remove(self):
        event = self.history[self.log.currentRow()]
        if self._confirm(f"删除「{event.topic}」第 {event.chapter} 章的{event.who}{event.kind}记录？"):
            self._commit([e for e in self.entries if e != event], event.topic, self.at.value())

    def _locate(self):
        event = self.history[self.log.currentRow()]
        root, book = self.root, self.book

        def display(text):
            if highlight(self.original, text, event.quote):
                self.show_page(2, f"第 {event.chapter} 章 · {event.stamp} 的版本")
            else:
                self.status.setText("原句未唯一匹配，请核对所存短引。")

        self.start(lambda _: recall(root, book, event), display)
