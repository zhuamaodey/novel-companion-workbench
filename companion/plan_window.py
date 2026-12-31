"""剧情灵感的三步工具窗。备选只收录未选路线，不保存输入和对话。"""
import json
from pathlib import Path

from PyQt5.QtCore import QIODevice, QSaveFile
from PyQt5.QtWidgets import QApplication, QCheckBox, QComboBox, QLineEdit, QMessageBox

from .planning import QUESTIONS, outline, propose
from .style import label
from .workshop import Workshop, action, card, reader, row


ARCHIVE = Path(__file__).resolve().parents[1] / "备选路线.local.json"


def _read_archive():
    if ARCHIVE.is_symlink():
        raise ValueError
    try:
        saved = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(saved, list) or not all(isinstance(s, str) and s.strip() for s in saved):
        raise ValueError
    return saved


def _write_archive(items):
    data = json.dumps(items, ensure_ascii=False, indent=2).encode("utf-8")
    file = QSaveFile(str(ARCHIVE))
    if not file.open(QIODevice.WriteOnly) or file.write(data) != len(data) or not file.commit():
        raise OSError


class PlanWindow(Workshop):
    def __init__(self, panel):
        super().__init__(panel, "帮我理思路")
        self.resize(690, 580)
        self.archive_button = action("查看备选", self._archive)
        self.header.addWidget(self.archive_button)

        form = self.page("01   给一点线索，选路线后展开雪花法三场戏。三问可跳过。")
        body = card(form)
        self.answers = []
        examples = ("例如，信使想在天亮前进城", "例如，守门人认出了他", "例如，信落到另一个人手里")
        for question, example in zip(QUESTIONS, examples):
            body.addWidget(label(question, "heading"))
            answer = QLineEdit()
            answer.setPlaceholderText(example)
            answer.setAccessibleName(question)
            body.addWidget(answer)
            self.answers.append(answer)

        self.excerpt = panel._excerpt()
        source = "选段" if panel.preview.textCursor().hasSelection() else "预览"
        self.attach = QCheckBox(f"附上开窗时的{source} · {len(self.excerpt):,} 字")
        body.addWidget(self.attach)
        preview = reader("可选的稿件片段")
        preview.setPlainText(self.excerpt)
        preview.setPlaceholderText("没有预览稿件，直接填写上面的线索即可。")
        self.attach.setEnabled(bool(self.excerpt.strip()))
        body.addWidget(preview, 1)
        self.generate = action("发送给 Claude 出两条路线，再交 Codex 补铺垫", self._propose, "send")
        self.generate.setMinimumHeight(38)
        form.addWidget(self.generate)
        self.show_page(0, "三问合计不超过 1,000 字。只发送这里的答案和勾选的片段。")

        options = self.page("02   从人物动机选一条路线。Claude 会用原线索和选定的路线生成三场戏。")
        columns = row()
        self.views = []
        self.choose = []
        for i, letter in enumerate("AB"):
            col = card(columns)
            col.addWidget(label(f"路线 {letter}", "heading"))
            view = reader(f"路线 {letter} 的动机、走向和铺垫")
            self.views.append(view)
            col.addWidget(view, 1)
            choose = action(f"选 {letter} · 生成三场戏", lambda _, n=i: self._outline(n), "send")
            self.choose.append(choose)
            col.addWidget(choose)
        options.addLayout(columns, 1)
        options.addWidget(label("生成成功后，另一条路线自动存入本机的「备选路线.local.json」。", "hint"))
        self.resume = action("回到提纲", lambda: self.show_page(2))
        self.resume.hide()
        options.addLayout(row(action("返回修改线索", lambda: self.show_page(0)), self.resume))

        plan = self.page("03   雪花法  /  一句话 → 一段梗概 → 三张场景卡")
        self.result = reader("三场戏提纲")
        card(plan).addWidget(self.result)
        self.copy = action("复制三场戏提纲", lambda: self._copy(self.result), "send")
        plan.addLayout(row(action("返回选路线", lambda: self.show_page(1)), self.copy))

        shelf = self.page("本机备选   ·   仅保存未选路线的动机、走向和铺垫。")
        self.saved = QComboBox()
        self.saved.currentIndexChanged.connect(self._show_saved)
        shelf.addWidget(self.saved)
        self.alternate = reader("备选路线")
        self.alternate.setPlaceholderText("暂时没有备选路线。")
        card(shelf).addWidget(self.alternate)
        self.remove = action("删除这条", self._remove)
        self.copy_saved = action("复制备选", lambda: self._copy(self.alternate), "send")
        shelf.addLayout(row(self.remove, self.copy_saved))

    def _copy(self, view):
        QApplication.clipboard().setText(view.toPlainText())
        self.status.setText("已复制。")

    def _propose(self):
        answers = tuple(item.text() for item in self.answers)
        excerpt = self.excerpt if self.attach.isChecked() else ""
        self.context = (answers, excerpt)
        self.start(lambda ask: propose(answers, excerpt, ask), self._options,
                   keys=("claude", "codex"), message="正在检查两家 CLI")

    def _options(self, routes):
        self.resume.hide()
        self.routes = routes
        for view, route in zip(self.views, routes):
            view.setPlainText(route.text())
        self.show_page(1, "Claude 提出动机和走向，Codex 核对每条路线需要的铺垫。")

    def _outline(self, index):
        route = self.routes[index]
        context = self.context
        self.start(lambda ask: outline(route, *context, ask),
                   lambda text: self._complete(index, text), keys=("claude",), message="正在整理提纲")

    def _complete(self, index, text):
        self.resume.show()
        self.result.setPlainText(text)
        alternate = self.routes[1 - index].text()
        try:
            saved = _read_archive()
            _write_archive([alternate] + [s for s in saved if s != alternate])
            message = f"已选路线 {'AB'[index]}，路线 {'BA'[index]} 已存入备选。提纲只在本窗口保留。"
        except (OSError, ValueError, RecursionError):
            message = "备选保存失败，请返回选路线页手动复制。原有备选未覆盖。"
        self.show_page(2, message)

    def _archive(self):
        if self.pages.currentIndex() == 3:
            self.archive_button.setText("查看备选")
            self.show_page(self.return_page, self.return_message)
            return
        try:
            items = _read_archive()
        except (OSError, ValueError, RecursionError):
            self.status.setText("备选文件无法读取，请检查「备选路线.local.json」。")
            return
        self.return_page = self.pages.currentIndex()
        self.return_message = self.status.text()
        self.archive_button.setText("返回构思")
        self.show_page(3)
        self._populate_saved(items)

    def _populate_saved(self, items):
        self.saved.clear()
        for i, text in enumerate(items, 1):
            self.saved.addItem(f"{i}   {text.splitlines()[0][:36]}", text)
        self.copy_saved.setEnabled(bool(items))
        self.remove.setEnabled(bool(items))

    def _show_saved(self):
        self.alternate.setPlainText(self.saved.currentData() or "")

    def _remove(self):
        if QMessageBox.question(self, "删除备选", "从本机删除这条备选路线？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes or self.closed:
            return
        try:
            items = _read_archive()
            items.remove(self.saved.currentData())
            _write_archive(items)
        except (OSError, ValueError, RecursionError):
            self.status.setText("删除失败，请重新打开备选并核对文件。")
            return
        self._populate_saved(items)
        self.status.setText("已删除。")
