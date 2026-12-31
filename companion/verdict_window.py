"""从固定的快审回复或手动粘贴的双终端意见生成本机裁决清单。"""
from dataclasses import asdict
from pathlib import Path

from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtWidgets import QCheckBox, QLineEdit, QListWidget, QSizePolicy, QSpinBox

from .chapter_tools import highlight, infer_number, load_entries, save_entries, work_id
from .style import label
from .verdicts import Decision, MAX_QUOTE, STATES, digest, group
from .workshop import Workshop, action, card, reader, row

ARCHIVE = Path(__file__).resolve().parents[1] / "审稿裁决.local.json"


def _number(name, minimum=0):
    box = QSpinBox()
    box.setRange(minimum, 999999)
    box.setAccessibleName(name)
    box.setSpecialValueText("请填章号" if not minimum else "")
    box.setMinimumWidth(100)
    return box


class VerdictWindow(Workshop):
    def __init__(self, panel, review=None):
        super().__init__(panel, "审稿裁决去重")
        self.resize(880, min(735, panel.screen().availableGeometry().height() - 65))
        self.review = review
        snap = review.snapshot if review else panel.reading.current
        self.snapshot = snap
        self.work = work_id(snap)
        self.chapter_id = digest(snap.chapter_id)
        self.text = review.text if review else panel._excerpt()
        self.chapter_text = review.chapter_text if review else panel.reading.text
        self.original = digest(self.chapter_text, self.text)
        self.header.addWidget(label("仅在本机处理  ·  不调用 AI", "small"))

        form = self.page("01   核对原文和章号。每条意见单独一行，以「原句」开头。两边可以只填一边。")
        self.chapter = _number("原文章号")
        self.as_of = _number("本次复核截至章号")
        self.chapter.valueChanged.connect(self._number_changed)
        self.chapter.setValue(infer_number(snap.title) or 0)
        caption = label(f"{snap.title}   ·   {snap.timestamp:%Y/%m/%d %H:%M:%S}", "heading")
        caption.setToolTip(caption.text())
        caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        meta = row(caption, label("本章"), self.chapter, label("复核截至"), self.as_of)
        meta.setStretch(0, 1)
        form.addLayout(meta)
        source = reader("本次固定的原文")
        source.setPlainText(self.text)
        card(form).addWidget(source)
        columns = row()
        self.inputs = []
        for key, name in (("claude", "Claude"), ("codex", "Codex")):
            col = card(columns)
            col.addWidget(label(name, "heading"))
            edit = reader(name + " 的意见")
            edit.setReadOnly(False)
            edit.setPlaceholderText("粘贴意见，例如「门开了。」他是怎么拿到钥匙的？")
            edit.setPlainText(review.replies.get(key, "") if review else "")
            col.addWidget(edit)
            self.inputs.append(edit)
        form.addLayout(columns, 2)
        self.basis = QLineEdit()
        self.basis.setPlaceholderText("选填，例如双终端的档案版或本轮新增证据。变动后重新提示。")
        form.addLayout(row(label("核对依据"), self.basis))
        self.merge = action("合并同句意见", self._merge, "send")
        self.merge.setMinimumHeight(36)
        self.log = action("本章裁决记录", self._history)
        form.addLayout(row(self.log, self.merge))

        result = self.page("02   同句意见并排保留。核对后标记，待改项始终展开。")
        self.summary = label("", "heading")
        self.include = QCheckBox("显示已折叠")
        self.include.toggled.connect(self._render)
        result.addLayout(row(self.summary, self.include))
        self.items = QListWidget()
        self.items.setAccessibleName("按原句合并的问题")
        self.items.currentRowChanged.connect(self._select)
        result.addWidget(self.items, 2)
        panels = row()
        self.views = []
        for name in ("Claude", "Codex"):
            col = card(panels)
            col.addWidget(label(name, "heading"))
            edit = reader(name + " 的原始意见")
            self.views.append(edit)
            col.addWidget(edit)
        result.addLayout(panels, 2)
        self.source = reader("裁决原句及上下文")
        result.addWidget(self.source, 1)
        self.attach = action("关联所选原句", self._attach)
        self.through = _number("适用至章号", 1)
        self.decide = [action(state, lambda _, s=state: self._decide(s)) for state in STATES]
        result.addLayout(row(action("返回编辑", self._form), self.attach, label("适用至第"),
                             self.through, label("章"), *self.decide))

        history = self.page("本章裁决   ·   点击查看短引。其他章的记录不会显示在这里。")
        self.saved = QListWidget()
        self.saved.currentRowChanged.connect(self._saved_row)
        self.saved_source = reader("裁决原句在当前选段中的位置")
        history.addWidget(self.saved, 2)
        history.addWidget(self.saved_source, 1)
        self.remove = action("撤销所选裁决", self._remove)
        history.addLayout(row(action("返回编辑", self._form), self.remove))
        self._form()

    def _form(self):
        origin = "快审已带入，保留原送审范围。" if self.review else "请粘贴同一版双终端意见。"
        self.show_page(0, origin + " 仅在标记时保存短引、裁决、适用章和校验值。")

    def _number_changed(self, value):
        self.as_of.setSpecialValueText("" if value else "请填章号")
        self.as_of.setMinimum(value)
        self.as_of.setValue(value)

    def _load(self):
        try:
            data = load_entries(ARCHIVE, self.work)
            self.records = [Decision(**item) for item in data]
        except (TypeError, ValueError):
            self.status.setText("裁决文件无法读取，请检查「审稿裁决.local.json」。原文件未覆盖。")
            return False
        self.previous = {r.quote: r for r in self.records if r.chapter_id == self.chapter_id}
        return True

    def _merge(self):
        if not self.chapter.value():
            self.status.setText("请先确认原文的章号。")
            return
        if not self._load():
            return
        responses = [edit.toPlainText() for edit in self.inputs]
        if sum(map(len, responses)) > 40000 or sum(len(s.splitlines()) for s in responses) > 500:
            self.status.setText("请将两侧意见合计控制在 40,000 字、500 行内。")
            return
        self.issues = group(self.text, *responses, chapter_text=self.chapter_text)
        if not self.issues:
            self.status.setText("请至少填写一条意见。")
            return
        prompt = (self.review.mode, self.review.note) if self.review else "手动粘贴"
        self.basis_id = digest(prompt, self.basis.text().strip())
        self.through.setMinimum(self.as_of.value())
        with QSignalBlocker(self.include):
            self.include.setChecked(False)
        self.show_page(1)
        self._render()

    def _render(self):
        self.visible = []
        self.items.clear()
        folded = 0
        for issue in self.issues:
            state = "未裁决" if issue.quote else "需定位"
            old = self.previous.get(issue.quote)
            if old:
                state = old.check(self.chapter.value(), self.as_of.value(), self.original,
                                  issue.evidence(self.basis_id))
                if state in ("已改", "有意安排"):
                    folded += 1
                    if not self.include.isChecked():
                        continue
            self.visible.append(issue)
            description = issue.quote or (issue.claude or issue.codex)[0]
            self.items.addItem(f"{state}   ·   {description}")
        self.summary.setText(f"第 {self.chapter.value()} 章    /    共 {len(self.issues)} 项    /    可折叠 {folded} 项")
        self.include.setEnabled(bool(folded) or self.include.isChecked())
        self.items.setCurrentRow(0 if self.visible else -1)
        if not self.visible:
            self._select(-1)

    def _select(self, index):
        issue = self.visible[index] if index >= 0 else None
        for btn in self.decide:
            btn.setEnabled(bool(issue and issue.quote))
        self.attach.setVisible(bool(issue and not issue.quote))
        for view in self.views:
            view.clear()
        if not issue:
            self.source.clear()
            self.status.setText("有效裁决均已折叠。勾选「显示已折叠」可查看。")
            return
        for view, lines in zip(self.views, (issue.claude, issue.codex)):
            view.setPlainText("\n".join(lines) or "本端没有对应意见。")
        highlight(self.source, self.text, issue.quote)
        old = self.previous.get(issue.quote)
        self.through.setValue(max(old.through if old else 0, self.as_of.value()))
        if not issue.quote:
            self.status.setText("没有在本章唯一命中的引文。请在下方选中原句并关联，重复时请多选前后文。")
        elif old:
            self.status.setText(f"上次标为「{old.state}」，适用第 {old.chapter}–{old.through} 章。重新标记将替换该条。")
        else:
            self.status.setText("标记仅对这组意见生效。原文或依据有变化时重新显示。")

    def _attach(self):
        issue = self.visible[self.items.currentRow()]
        quote = self.source.textCursor().selectedText().strip()
        if (not quote or len(quote) > MAX_QUOTE or "」" in quote or quote not in self.text
                or self.chapter_text.find(quote) < 0
                or self.chapter_text.find(quote) != self.chapter_text.rfind(quote)):
            self.status.setText("请在同一段内选取全章唯一的短引，最多 200 字，避开右引号。")
            return
        edit = self.inputs[0 if issue.claude else 1]
        lines = edit.toPlainText().splitlines()
        line = (issue.claude or issue.codex)[0]
        index = next((i for i, value in enumerate(lines) if value.strip() == line), None)
        self._form()
        if index is None:
            self.status.setText("意见已变动，请核对后重新合并。")
            return
        lines[index] = f"「{quote}」{line}"
        edit.setPlainText("\n".join(lines))
        self._merge()

    def _replace(self, quote, entry=None):
        updated = [r for r in self.records if (r.chapter_id, r.quote) != (self.chapter_id, quote)]
        if entry:
            updated.append(entry)
        try:
            if load_entries(ARCHIVE, self.work) != [asdict(r) for r in self.records]:
                raise ValueError("本机记录已变化，请返回重新核对。")
            save_entries(ARCHIVE, self.work, [asdict(r) for r in updated])
        except ValueError as exc:
            self.status.setText(str(exc))
            return False
        return self._load()

    def _decide(self, state):
        issue = self.visible[self.items.currentRow()]
        entry = Decision(self.chapter_id, self.chapter.value(), self.through.value(), issue.quote,
                         self.original, issue.evidence(self.basis_id), state)
        if self._replace(issue.quote, entry):
            self._render()

    def _history(self):
        if not self._load():
            return
        self.show_page(2)
        self.saved.clear()
        for r in self.previous.values():
            self.saved.addItem(f"{r.state}   ·   第 {r.chapter}–{r.through} 章   ·   {r.quote}")
        self.remove.setEnabled(bool(self.previous))
        self.saved.setCurrentRow(0)
        if not self.previous:
            self.saved_source.clear()
            self.status.setText("本章还没有裁决。")

    def _saved_row(self, index):
        if index >= 0:
            entry = list(self.previous.values())[index]
            found = highlight(self.saved_source, self.text, entry.quote)
            message = "短引已定位，重新合并意见时再核对依据。" if found else "当前选段无法唯一定位这条短引。"
            self.status.setText(message)

    def _remove(self):
        index = self.saved.currentRow()
        if index >= 0 and self._replace(list(self.previous)[index]):
            self._history()
