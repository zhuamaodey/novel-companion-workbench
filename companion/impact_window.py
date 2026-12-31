"""改稿影响分析。先本地选版核对，再逐步决定要送哪些材料。"""
from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QHeaderView, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
)

from .chapter_tools import highlight, infer_number
from .impact import analyze, catalog, prepare, reread, selected_text
from .panel import picker
from .style import label
from .workshop import Workshop, action, reader, row


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.verticalHeader().hide()
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    return table


def _cell(text, *, tick=False, editable=False):
    item = QTableWidgetItem(text)
    if not editable:
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if tick:
        item.setCheckState(Qt.Unchecked)
    return item


class ImpactWindow(Workshop):
    def __init__(self, panel):
        super().__init__(panel, "改稿影响分析")
        self.resize(880, min(710, panel.screen().availableGeometry().height() - 65))
        self.current = panel.reading.current
        self.root = panel.root
        self.others = []
        self.header.addWidget(label("只读历史  /  先核对再发送", "small"))
        select = self.page("01   选择同一章的两版，勾选要排查的后文。后文按章号排列，每章只取最近保存的一版。")
        self.number = QSpinBox()
        self.number.setRange(0, 999999)
        self.number.setSpecialValueText("请填写")
        self.number.setValue(infer_number(self.current.title) or 0)
        self.number.valueChanged.connect(self._filter)
        title = label(self.current.title, "heading")
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        title.setToolTip(self.current.title)
        select.addLayout(row(title, label("改稿章号"), self.number, action("刷新历史", self._scan)))
        self.old, self.new = picker("version", "旧版"), picker("version", "新版")
        select.addLayout(row(label("旧版"), self.old, label("新版"), self.new))
        self.candidates = _table(("勾选同作品的后文", "章号", "保存时间"))
        self.candidates.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.candidates.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        select.addWidget(self.candidates, 1)
        select.addWidget(label("没有识别到章号时，双击「填章号」补上。两版与所选后文合计最多 40,000 字。", "hint"))
        self.check = action("核对版本差异与全文", self._check, "send")
        select.addWidget(self.check)

        preview = self.page("02   下拉可核对每份全文。Codex 将收到改稿章号、两版全文以及所选后文的章号和全文。")
        self.which = picker("material", "本次分析材料")
        self.which.currentIndexChanged.connect(self._preview)
        preview.addWidget(self.which)
        self.preview = reader("差异及每份原文")
        preview.addWidget(self.preview, 1)
        self.send = action("发送给 Codex", self._send, "send")
        self.resume = action("回到分析结果", lambda: self.show_page(2))
        self.resume.hide()
        preview.addLayout(row(action("重新选版", lambda: self.show_page(0)), self.resume, self.send))

        results = self.page("03   点行回看证据。勾选要复读的场景，再核对将要交给 Claude 的片段。")
        self.table = _table(("类型", "旧版 → 新版", "可能受影响的后文"))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().sectionResized.connect(self.table.resizeRowsToContents)
        self.table.currentCellChanged.connect(self._locate)
        results.addWidget(self.table, 2)
        self.source = picker("location", "回看原句")
        self.source.addItems(("后文", "旧版", "新版"))
        self.source.currentIndexChanged.connect(self._locate)
        self.summary_label = label("", "hint")
        results.addLayout(row(label("回看"), self.source, self.summary_label))
        self.original = reader("本次核实的原句")
        results.addWidget(self.original, 1)
        self.choose = action("核对勾选场景", self._choose, "send")
        results.addLayout(row(action("回看版本差异", lambda: self.show_page(1)), self.choose))

        confirm = self.page("04   只把下面的材料交给 Claude 复读动机和节奏。未勾选的场景、版本全文和 Codex 评语均不附带。")
        self.excerpts = reader("复读材料")
        confirm.addWidget(self.excerpts, 1)
        self.reread = action("发送给 Claude", self._reread, "send")
        confirm.addLayout(row(action("返回勾选", lambda: self.show_page(2)), self.reread))
        final = self.page("05   Claude 复读  /  只依据勾选的场景，是否调整由作者判断。")
        self.reviews = reader("Claude 对动机和节奏的复读意见")
        final.addWidget(self.reviews, 1)
        final.addWidget(action("回到分析结果", lambda: self.show_page(2)))
        self._scan()

    def _scan(self):
        self.check.setEnabled(False)
        root, current = self.root, self.current
        self.start(lambda _: catalog(root, current), self._loaded, message="正在查找本章历史版本")

    def _loaded(self, result):
        versions, self.others = result
        for picker in (self.old, self.new):
            picker.clear()
            for item in versions:
                picker.addItem(f"{item.timestamp:%Y/%m/%d %H:%M:%S}  ·  {item.words:,} 字  ·  {item.title}", item)
        self.old.setCurrentIndex(1 if len(versions) > 1 else -1)
        self.candidates.setRowCount(len(self.others))
        for i, item in enumerate(self.others):
            number = infer_number(item.title)
            self.candidates.setItem(i, 0, _cell(item.title, tick=True))
            self.candidates.setItem(i, 1, _cell(str(number) if number else "填章号", editable=not number))
            self.candidates.setItem(i, 2, _cell(f"{item.timestamp:%Y/%m/%d %H:%M:%S}"))
        self.candidates.resizeRowsToContents()
        self._filter()
        self.check.setEnabled(len(versions) > 1)
        if len(versions) < 2:
            self.status.setText("本章还没有两份历史版本。等待作家助手保存，或关闭此窗后切换章节。")

    def _filter(self):
        count = 0
        for i, item in enumerate(self.others):
            number = infer_number(item.title)
            earlier = bool(number and number <= self.number.value())
            self.candidates.setRowHidden(i, earlier)
            if earlier:
                self.candidates.item(i, 0).setCheckState(Qt.Unchecked)
            else:
                count += 1
        self.status.setText(f"可选后文 {count} 章，请先核对章号。" if count else "没有找到可选的同作品后文。")

    def _check(self):
        later = []
        for i, item in enumerate(self.others):
            if not self.candidates.isRowHidden(i) and self.candidates.item(i, 0).checkState() == Qt.Checked:
                digits = self.candidates.item(i, 1).text().strip()
                if not digits.isdecimal() or len(digits) > 6:
                    self.status.setText("请双击补全勾选章节的数字章号。")
                    return
                later.append((int(digits), item))
        old, new, chapter = self.old.currentData(), self.new.currentData(), self.number.value()

        def load(_):
            material = prepare(old, new, chapter, later)
            return material, material.diff()

        self.start(load, self._ready)

    def _ready(self, result):
        self.material, diff = result
        data = self.material
        self.resume.hide()
        self.which.clear()
        self.which.addItem("本地逐行差异  ·  − 旧版  /  + 新版", diff)
        for name, version, text in (("旧版", self.old, data.old), ("新版", self.new, data.new)):
            self.which.addItem(f"{name}  ·  {version.currentText()}", text)
        for chapter, text in data.later.items():
            self.which.addItem(f"后文  ·  第 {chapter} 章  ·  {len(text):,} 字", text)
        self.send.setText(f"发送 {data.size():,} 字给 Codex")
        self.show_page(1, f"第 {data.chapter} 章的两版和 {len(data.later)} 章后文已固定。")

    def _preview(self):
        self.preview.setPlainText(self.which.currentData() or "")

    def _send(self):
        data = self.material
        self.start(lambda ask: analyze(data, ask), self._results, keys=("codex",), message="正在检查 Codex")

    def _results(self, result):
        self.findings, rejected = result
        count = sum(r.chapter is not None for r in self.findings)
        self.summary = f"{count} 处后文可复核。"
        if rejected:
            self.summary += f"另有 {rejected} 项格式异常、原句缺失或不唯一，已排除。"
        elif not self.findings:
            self.summary = "Codex 没有报告时间、物件或知情人的变化。"
        self.summary_label.setText(self.summary)
        self.choose.setEnabled(bool(count))
        self.resume.show()
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(self.findings))
            for i, entry in enumerate(self.findings):
                self.table.setItem(i, 0, _cell(entry.kind, tick=bool(entry.chapter)))
                self.table.setItem(i, 1, _cell(
                    f"{entry.summary}\n旧　{entry.before or '（无）'}\n新　{entry.after or '（无）'}"))
                self.table.setItem(i, 2, _cell(
                    f"第 {entry.chapter} 章　{entry.quote}\n{entry.reason}" if entry.chapter
                    else "所选后文暂无可核实的关联原句。"))
            self.table.setCurrentCell(0, 0)
        self.show_page(2)
        self.table.resizeRowsToContents()
        self.source.setCurrentIndex(0)
        self._locate()

    def _locate(self):
        index = self.table.currentRow()
        if index < 0:
            self.original.clear()
            return
        entry = self.findings[index]
        data = self.material
        text, quote = ((data.later.get(entry.chapter, ""), entry.quote),
                       (data.old, entry.before), (data.new, entry.after))[self.source.currentIndex()]
        highlight(self.original, text, quote)
        self.original.setPlaceholderText("没有已核实的后文原句，可切换到旧版或新版。")

    def _choose(self):
        self.chosen = [item for i, item in enumerate(self.findings)
                       if self.table.item(i, 0).checkState() == Qt.Checked]
        try:
            self.excerpts.setPlainText(selected_text(self.chosen))
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.show_page(3, f"共 {len(self.chosen)} 个场景。")

    def _reread(self):
        chosen = self.chosen
        self.start(lambda ask: reread(chosen, ask), self._complete, keys=("claude",), message="正在检查 Claude")

    def _complete(self, text):
        self.reviews.setPlainText(text)
        self.show_page(4, "仅本次窗口保留结果，不修改历史稿。")
