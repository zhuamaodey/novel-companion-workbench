"""主窗口。只在用户点发送时取一份固定的文本交给所选接口。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from threading import Event
from time import monotonic

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QPainter, QPen, QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
    QHBoxLayout, QListView, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget,
)

from providers import ProviderError, registry
from .follow import WindowFollower
from .history import DEFAULT_ROOT, Snapshot
from .reading import MAX_NOTE, MAX_TEXT, MODES, RANGES, Reading, load_reading, review_prompt
from .style import QSS, button, icon, label, rule
from .submission import submission_text


def row(spacing=6):
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


class Picker(QComboBox):
    """避免原生主题的箭头被圆角边框遮挡。"""
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#537263"), 1.6, Qt.SolidLine, Qt.RoundCap))
        x, y = self.width() - 13, self.height() // 2
        p.drawLine(x - 4, y - 2, x, y + 2)
        p.drawLine(x, y + 2, x + 4, y - 2)
        p.end()

    def wheelEvent(self, event):
        # 在侧栏滚动时，避免意外切换章节、范围或 AI。
        if self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()


def picker(role, tip):
    item = Picker()
    item.setObjectName(role)
    item.setToolTip(tip)
    item.setAccessibleName(tip)
    item.setView(QListView())
    item.setMinimumContentsLength(4)
    item.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    item.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return item


def text_area(role):
    widget = QPlainTextEdit()
    widget.setObjectName(role)
    widget.setReadOnly(role != "note")
    widget.setTabChangesFocus(True)
    widget.setMinimumHeight(52)
    widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
    widget.setUndoRedoEnabled(role == "note")
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    widget.document().setDocumentMargin(3)
    return widget


def shorten(widget, text, width):
    widget.setText(widget.fontMetrics().elidedText(text, Qt.ElideRight, width))
    widget.setToolTip(text)


@dataclass
class Review:
    title: str
    timestamp: datetime
    text: str
    note: str
    mode: str
    snapshot: Snapshot = field(repr=False)
    chapter_text: str = field(repr=False)
    started: float = field(default_factory=monotonic)
    cancel: Event = field(default_factory=Event)
    pending: dict = field(default_factory=dict)
    replies: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)


class Sidebar(QMainWindow):
    def __init__(self, root=DEFAULT_ROOT, providers=None, follow=True):
        super().__init__()
        self.setStyleSheet(QSS)
        self.setWindowTitle("陪写工作台")
        self.setWindowIcon(icon("logo"))
        self.setMinimumSize(380, 560)
        self.resize(414, 764)
        self.root = Path(root).absolute()
        self.providers = registry if providers is None else providers
        self.reading = Reading()
        self.review = None
        self.pinned = ""
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="peixie")
        self.loading = None
        self._generation = 0
        self._update_queued = False
        self._shown_answer = None
        self._closing = False
        self._submission_dialog = None
        self.tools = {}
        self._build(follow)
        self.follower = WindowFollower(self)
        self.follower.statusChanged.connect(self.window_state.setText)
        self.follow.toggled.connect(self.follower.set_enabled)
        QTimer.singleShot(0, self._start)
        self.poll = QTimer(self)
        self.poll.setInterval(140)
        self.poll.timeout.connect(self._collect)
        self.poll.start()
        self.refresh = QTimer(self)
        self.refresh.setInterval(4000)
        self.refresh.timeout.connect(self._auto_refresh)
        self.refresh.start()
        self._update_send()

    def _start(self):
        if not self._closing:
            self.follower.set_enabled(self.follow.isChecked())
            self.reload()

    def _build(self, follow):
        central = QWidget()
        self.setCentralWidget(central)
        stack = QVBoxLayout(central)
        stack.setContentsMargins(17, 14, 17, 13)
        stack.setSpacing(11)
        head = row(9)
        logo = label()
        logo.setPixmap(icon("logo").pixmap(34, 34))
        head.addWidget(logo)
        head.addWidget(label("陪写", "title"))
        self.window_state = label("等待作家助手", "hint")
        head.addWidget(self.window_state, 1)
        self.follow = QCheckBox("跟随")
        self.follow.setChecked(follow)
        self.follow.setToolTip("仅移动陪写窗口。外侧空间不足时会覆盖编辑器右缘，取消跟随即可自由拖动。")
        head.addWidget(self.follow)
        folder = button(tip="切换历史目录", image="folder")
        folder.clicked.connect(self._folder)
        self.folder = folder
        self._folder_tip()
        head.addWidget(folder)
        stack.addLayout(head)
        tabs = row(4)
        self.read_tab = button("稿件预览", "nav")
        self.answer_tab = button("AI 建议", "nav")
        self.answer_tab.setEnabled(False)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._draft_page())
        self.pages.addWidget(self._answer_page())
        self.nav = QButtonGroup(self)
        for i, tab in enumerate((self.read_tab, self.answer_tab)):
            self.nav.addButton(tab, i)
            tab.setCheckable(True)
            tab.setFixedHeight(36)
            tabs.addWidget(tab, 1)
        self.nav.idClicked.connect(self._switch_page)
        self.read_tab.setChecked(True)
        stack.addLayout(tabs)
        stack.addWidget(self.pages, 1)

    def _draft_page(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        choice = row()
        self.chapter = picker("chapter", "按最近保存时间选择，或锁定指定章节")
        self.chapter.addItem("正在查找章节…", "")
        self.chapter.activated.connect(self._change_chapter)
        choice.addWidget(self.chapter, 1)
        self.reload_btn = button(tip="立即重新读取本地历史", image="refresh")
        self.reload_btn.clicked.connect(self._manual_reload)
        choice.addWidget(self.reload_btn)
        layout.addLayout(choice)

        paper = QFrame()
        paper.setObjectName("paper")
        body = QVBoxLayout(paper)
        body.setContentsMargins(11, 9, 11, 9)
        body.setSpacing(7)
        meta = row()
        self.stamp = label("本地历史版本", "hint")
        meta.addWidget(self.stamp, 1)
        self.range = picker("range", "预览和发送的正文范围")
        self.range.setFixedWidth(122)
        for caption, size in RANGES:
            self.range.addItem(caption, size)
        self.range.currentIndexChanged.connect(self._draw_text)
        meta.addWidget(self.range)
        body.addLayout(meta)
        body.addWidget(rule())
        self.preview = text_area("draft")
        self.preview.setAccessibleName("待审正文，可选取片段")
        self.preview.selectionChanged.connect(self._update_send)
        body.addWidget(self.preview, 1)
        bottom = row()
        self.word_count = label("", "small")
        bottom.addWidget(self.word_count, 1)
        self.live = button("暂停刷新", tip="仅控制本地历史读取，不会自动请求 AI")
        self.live.setCheckable(True)
        self.live.toggled.connect(self._pause)
        bottom.addWidget(self.live)
        body.addLayout(bottom)
        layout.addWidget(paper, 1)

        modes = row()
        self.modes = QButtonGroup(self)
        for index, name in enumerate(MODES):
            option = button(name, "pill")
            option.setCheckable(True)
            option.setFixedHeight(33)
            self.modes.addButton(option, index)
            option.setChecked(index == 0)
            modes.addWidget(option, 1)
        layout.addLayout(modes)
        self.plan_btn = button("帮我理思路", "pill", "三问选路线，展开雪花法三场戏提纲")
        self.plan_btn.hide()
        self.plan_btn.clicked.connect(self._planning)
        self.modes.button(list(MODES).index("剧情灵感")).toggled.connect(self.plan_btn.setVisible)
        self.note = text_area("note")
        self.note.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.note.setPlaceholderText("补充问题（选填）\n例如，结尾的悬念够强吗？")
        self.note.setPlainText("")  # Qt 5 在初次绘制前初始化占位文字
        self.note.setAccessibleName("补充问题")
        self.note.setFixedHeight(59)
        self.note.textChanged.connect(self._update_send)
        questions = row()
        questions.addWidget(self.note, 1)
        questions.addWidget(self.plan_btn)
        layout.addLayout(questions)

        route = row(7)
        route.addWidget(label("发给", "heading"))
        self.ai_buttons = {}
        other = button("更多", tip="双终端、拆书、跨章工具和其他 AI 接口")
        menu = QMenu(other)
        other.setMenu(menu)
        self.open_dual = menu.addAction("打开双终端")
        self.open_dual.triggered.connect(self._open_terminals)
        self.copy_dual = menu.addAction("复制同版送审文字")
        self.copy_dual.triggered.connect(self._copy_submission)
        menu.addSeparator()
        self.compare_action = menu.addAction("拆书对照表")
        self.compare_action.triggered.connect(self._comparison)
        self.continuity_action = menu.addAction("按章知情与伏笔")
        self.continuity_action.triggered.connect(self._continuity)
        self.verdict_action = menu.addAction("审稿裁决去重")
        self.verdict_action.triggered.connect(lambda: self._verdicts())
        self.impact_action = menu.addAction("改稿影响分析")
        self.impact_action.triggered.connect(self._impact)
        menu.addSeparator()
        for provider_id, provider in self.providers.items():
            ok, message = provider.available()
            if not ok and provider_id not in ("claude", "codex"):
                action = menu.addAction(provider.name + "  ·  " + message)
                action.setEnabled(False)
                continue
            if len(self.ai_buttons) < 2:
                option = button(provider.name, "pill", message)
                route.addWidget(option, 1)
            else:
                option = menu.addAction(provider.name)
                option.setToolTip(message)
            option.setEnabled(ok)
            option.setCheckable(True)
            option.setChecked(ok and not any(b.isChecked() for b in self.ai_buttons.values()))
            option.toggled.connect(self._update_send)
            self.ai_buttons[provider_id] = option
        route.addWidget(other)
        layout.addLayout(route)

        self.send = button(style="send")
        self.send.setFixedHeight(42)
        self.send.setIcon(icon("send", "#FFFFFF"))
        self.send.clicked.connect(self._submit)
        layout.addWidget(self.send)
        self.info = label("", "hint")
        self.info.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.info)
        return panel

    def _answer_page(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.answer_title = label("", "heading")
        self.answer_title.setMinimumWidth(0)
        self.answer_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout.addWidget(self.answer_title)
        self.answer_info = label("", "hint")
        layout.addWidget(self.answer_info)
        self.question = label("", "hint")
        self.question.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.question.hide()
        layout.addWidget(self.question)
        head = row()
        self.author = picker("provider", "查看不同 AI 的建议")
        self.author.currentIndexChanged.connect(self._show_answer)
        head.addWidget(self.author, 1)
        self.show_text = button("对照原文", "pill")
        self.show_text.setCheckable(True)
        self.show_text.toggled.connect(self._show_answer)
        head.addWidget(self.show_text)
        self.copy = button("复制", tip="复制当前显示的建议或原文", image="copy")
        self.copy.clicked.connect(self._copy)
        head.addWidget(self.copy)
        layout.addLayout(head)
        paper = QFrame()
        paper.setObjectName("paper")
        body = QVBoxLayout(paper)
        body.setContentsMargins(12, 10, 12, 12)
        self.progress = label("", "small")
        body.addWidget(self.progress)
        body.addWidget(rule())
        self.answer = text_area("answer")
        self.answer.setAccessibleName("审稿建议")
        body.addWidget(self.answer, 1)
        layout.addWidget(paper, 1)
        self.next_btn = button("返回看稿", "send")
        self.next_btn.setFixedHeight(41)
        self.next_btn.clicked.connect(self._next)
        layout.addWidget(self.next_btn)
        foot = row()
        foot.addWidget(label("快审仅保留一轮，关窗清空。", "hint"), 1)
        self.review_verdict = button("合并裁决", "pill", "本机并排核对 Claude 与 Codex 的意见")
        self.review_verdict.setEnabled(False)
        self.review_verdict.clicked.connect(self._review_verdicts)
        foot.addWidget(self.review_verdict)
        layout.addLayout(foot)
        return panel

    def _folder_tip(self):
        self.folder.setToolTip(f"选择 LocalHistory 文件夹（本次会话）\n当前目录：{self.root}")

    def _folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择作家助手 LocalHistory 文件夹", str(self.root))
        if path:
            self.root = Path(path).absolute()
            self.pinned = ""
            self.note.clear()
            self._folder_tip()
            self._switch_page(0)
            self._manual_reload()

    def _change_chapter(self, index):
        new_pin = self.chapter.itemData(index)
        if new_pin is None:
            return
        self.pinned = new_pin
        self._manual_reload()

    def _manual_reload(self):
        self._generation += 1
        self.reading = Reading()
        self._draw_text()
        self.reload()

    def _pause(self, paused):
        self.live.setText("继续刷新" if paused else "暂停刷新")
        if not paused:
            self._auto_refresh()
        self._update_send()

    def _hold(self):
        return (self.live.isChecked() or self.preview.textCursor().hasSelection()
                or self.note.toPlainText().strip() or self.chapter.view().isVisible()
                or self.pages.currentIndex() != 0 or self._busy()
                or self._submission_dialog is not None)

    def _auto_refresh(self):
        if not self._hold() and self.loading is None:
            self.reload(auto=True)

    def reload(self, *, auto=False):
        if self._closing:
            return
        if self.loading is not None:
            self._update_queued = True
            return
        self.loading = (self._generation, auto, self.pool.submit(
            load_reading, self.root, self.pinned, self.reading))
        self.reload_btn.setEnabled(False)

    def _collect(self):
        if self.loading is not None:
            generation, auto, job = self.loading
            if job.done():
                self.loading = None
                self.reload_btn.setEnabled(True)
                if generation == self._generation and not (auto and self._hold()):
                    try:
                        update = job.result()
                    except Exception:
                        update = Reading(error="读稿失败。请检查本地历史目录和文件格式。")
                    if update != self.reading:
                        self._populate(update)
                if self._update_queued:
                    self._update_queued = False
                    self.reload()
        rv = self.review
        if not rv or not rv.pending:
            return
        for key, job in list(rv.pending.items()):
            if not job.done():
                continue
            del rv.pending[key]
            try:
                rv.replies[key] = job.result()
            except ProviderError as exc:
                rv.errors[key] = str(exc)
            except Exception:
                rv.errors[key] = "接口调用失败，请检查本机 CLI 或适配器。"
            pos = self.author.findData(key)
            state = "未完成" if key in rv.errors else "已完成"
            self.author.setItemText(pos, f"{self.providers[key].name}  ·  {state}")
            if not rv.pending:
                self._finished()
        self._show_answer()

    def _populate(self, update):
        changed = ((update.current, update.error, update.text) !=
                   (self.reading.current, self.reading.error, self.reading.text))
        self.reading = update
        self.chapter.clear()
        latest = update.choices[0].title if update.choices else "暂无章节"
        self.chapter.addItem("自动 · " + latest, "")
        for i, item in enumerate(update.choices):
            title = f"锁定 · {item.title}   {item.timestamp:%m/%d %H:%M}"
            self.chapter.addItem(title, item.chapter_id)
            self.chapter.setItemData(i + 1, f"{title}  ·  {item.words} 字", Qt.ToolTipRole)
        index = self.chapter.findData(self.pinned)
        if index < 0:
            self.chapter.addItem("锁定的章节不可用", self.pinned)
            index = self.chapter.count() - 1
        self.chapter.setCurrentIndex(index)
        self.chapter.setToolTip(self.chapter.currentText() + "\n自动模式依据最后保存时间，可能与当前编辑器不同。")
        if changed:
            self._draw_text()

    def _draw_text(self):
        now = self.reading.current
        self.stamp.setText(f"历史稿  ·  {now.timestamp:%m/%d %H:%M:%S}" if now else "本地历史版本")
        self.stamp.setToolTip(f"保存时间 {now.timestamp:%Y-%m-%d %H:%M:%S}" if now else "")
        limit = self.range.currentData()
        text = self.reading.text
        self.preview.setPlaceholderText(self.reading.error or "正在读取本地稿件…")
        self.preview.setPlainText(text[-limit:] if limit else text)
        if limit:
            self.preview.moveCursor(QTextCursor.End)
            self.preview.verticalScrollBar().setValue(self.preview.verticalScrollBar().maximum())
        self._update_send()

    def _excerpt(self):
        cursor = self.preview.textCursor()
        if cursor.hasSelection():
            return cursor.selectedText().replace("\u2029", "\n").replace("\u2028", "\n")
        return self.preview.toPlainText()

    def _selected(self):
        return [k for k, b in self.ai_buttons.items() if b.isChecked() and b.isEnabled()]

    def _busy(self):
        return bool(self.review and self.review.pending)

    def _update_send(self):
        if not hasattr(self, "send"):
            return
        excerpt = self._excerpt()
        count = len(excerpt)
        for tool in (self.continuity_action, self.verdict_action, self.impact_action):
            tool.setEnabled(bool(self.reading.current and not self.reading.error and self.reading.text))
        self.copy_dual.setEnabled(bool(
            self.reading.current and not self.reading.error and excerpt.strip()
            and count <= MAX_TEXT and len(self.note.toPlainText()) <= MAX_NOTE
        ))
        selection = self.preview.textCursor().hasSelection()
        total = len(self.reading.text)
        self.word_count.setText(
            f"{'选中' if selection else '预览'} {count:,} / {total:,} 字" if total else "等待读稿")
        keys = self._selected()
        enabled = False
        if self._busy():
            caption = "正在审稿，点击查看进度"
            enabled = True
        elif not count or not excerpt.strip():
            caption = "等待可读取的正文"
        elif count > MAX_TEXT:
            caption = "请选取不超过 40,000 字的片段"
        elif len(self.note.toPlainText()) > MAX_NOTE:
            caption = "补充问题超过 1,000 字"
        elif not keys:
            caption = "请选择可用的 AI"
        else:
            names = " + ".join(self.providers[k].name for k in keys)
            if len(names) > 16:
                names = f"{len(keys)} 个 AI"
            caption = f"发送 {count:,} 字给 {names}"
            enabled = True
        self.send.setText(caption)
        self.send.setEnabled(enabled)
        if self._busy():
            hint = "本次审稿已固定原文，可在 AI 建议页停止。"
        elif not any(b.isEnabled() for b in self.ai_buttons.values()):
            hint = "未找到 CLI，请检查安装路径后重启。"
        elif selection:
            hint = "已暂停刷新，仅发送选段和问题。"
        elif self.live.isChecked():
            hint = "已暂停刷新，发送前请核对版本。"
        elif self.note.toPlainText().strip():
            hint = "提问已锁定当前稿件，清空提问可恢复刷新。"
        else:
            hint = "仅本地自动刷新，点击发送才交给 AI。"
        self.info.setText(hint)

    def _switch_page(self, index):
        self.pages.setCurrentIndex(index)
        self.nav.button(index).setChecked(True)
        if index == 0:
            self._auto_refresh()

    def _submit(self):
        if self._busy():
            self._switch_page(1)
            return
        snap = self.reading.current
        keys = self._selected()
        if not snap or not keys or not self.send.isEnabled():
            return
        mode = self.modes.checkedButton().text()
        rv = Review(snap.title, snap.timestamp, self._excerpt(), self.note.toPlainText(), mode,
                    snap, self.reading.text)
        self.review_verdict.setEnabled(False)
        prompt = review_prompt(mode, rv.text, rv.note)
        self.review = rv
        self._shown_answer = None
        self.author.blockSignals(True)
        self.author.clear()
        for key in keys:
            self.author.addItem(self.providers[key].name + "  ·  审稿中", key)
            rv.pending[key] = self.pool.submit(self.providers[key].review, prompt, rv.cancel)
        self.author.blockSignals(False)
        self.show_text.setChecked(False)
        shorten(self.answer_title, rv.title, self.width() - 42)
        self.answer_info.setText(f"{rv.mode}   /   {len(rv.text):,} 字   /   {rv.timestamp:%m/%d %H:%M:%S} 的版本")
        self.answer_info.setToolTip(rv.note or rv.mode)
        shorten(self.question, "提问  ·  " + " ".join(rv.note.split()), self.width() - 42)
        self.question.setToolTip(rv.note)
        self.question.setVisible(bool(rv.note.strip()))
        self.answer_tab.setEnabled(True)
        self.answer_tab.setText("AI 建议  ·  审稿中")
        self._set_next(True)
        self._switch_page(1)
        self._show_answer()
        self._update_send()

    def _set_next(self, busy):
        self.next_btn.setObjectName("stop" if busy else "send")
        self.next_btn.setEnabled(True)
        self.next_btn.setText("停止本次审稿" if busy else "返回稿件预览")
        self.next_btn.style().unpolish(self.next_btn)
        self.next_btn.style().polish(self.next_btn)

    def _finished(self):
        self._set_next(False)
        self.review_verdict.setEnabled(bool(self.review.replies.keys() & {"claude", "codex"}))
        self.answer_tab.setText(f"AI 建议  ·  {len(self.review.replies)} 份" if self.review.replies else "AI 建议  ·  未完成")
        if self.review.replies and self.author.currentData() in self.review.errors:
            self.author.setCurrentIndex(self.author.findData(next(iter(self.review.replies))))
        self._update_send()

    def _next(self):
        if self._busy():
            self.review.cancel.set()
            self.next_btn.setEnabled(False)
            self.next_btn.setText("正在停止…")
        else:
            self._switch_page(0)

    def _show_answer(self):
        key = self.author.currentData()
        rv = self.review
        if not rv or not key:
            return
        original = self.show_text.isChecked()
        self.show_text.setText("返回建议" if original else "对照原文")
        if original:
            status, text = "本次发送的原文", rv.text
        elif key in rv.errors:
            status, text = "未完成", rv.errors[key]
        elif key in rv.replies:
            status, text = self.providers[key].name + " 的建议", rv.replies[key]
        else:
            elapsed = int(monotonic() - rv.started)
            status = f"正在阅读  ·  {elapsed} 秒"
            text = "等待 AI 回复。你可以回到作家助手继续写，建议会显示在这里。"
        self.progress.setText(status)
        self.copy.setEnabled(original or key in rv.replies)
        cache_key = (key, original, text)
        if cache_key != self._shown_answer:
            self._shown_answer = cache_key
            self.answer.setPlainText(text)
            self.copy.setText("复制")

    def _planning(self):
        from .plan_window import PlanWindow
        self._open_tool(PlanWindow)

    def _comparison(self):
        from .compare_window import CompareWindow
        self._open_tool(CompareWindow)

    def _continuity(self):
        from .chapter_tools import work_id
        from .continuity_window import ContinuityWindow
        window = self._open_tool(ContinuityWindow)
        if window and window.book != work_id(self.reading.current):
            window.status.setText("仍是开窗时的作品。要查看另一部作品的记录，请关闭本窗再打开。")

    def _impact(self):
        from .impact_window import ImpactWindow
        window = self._open_tool(ImpactWindow)
        if window and window.current != self.reading.current:
            window.status.setText("仍是开窗时的章节。要核对另一章，请关闭本窗再打开。")

    def _verdicts(self, review=None):
        from .verdict_window import VerdictWindow
        window = self._open_tool(VerdictWindow, review)
        if not window:
            return
        changed = window.snapshot != self.reading.current or window.text != self._excerpt()
        if window.review is not review or (not review and changed):
            window.status.setText("仍显示开窗时的原文和意见。要处理新选段或新一轮审稿，请关闭本窗再打开。")

    def _review_verdicts(self):
        if self.review and not self._busy():
            self._verdicts(self.review)

    def _open_tool(self, window_type, *args):
        if self._closing:
            return
        if window_type not in self.tools:
            window = window_type(self, *args)
            self.tools[window_type] = window
            window.finished.connect(lambda: self.tools.pop(window_type, None))
        window = self.tools[window_type]
        window.showNormal()
        window.raise_()
        window.activateWindow()
        return window

    def _open_terminals(self):
        try:
            from dual import open_terminals
            errors = open_terminals()
        except Exception:
            errors = ["请检查双终端启动模块和本机 CLI 是否可用。"]
        if errors:
            QMessageBox.warning(self, "双终端启动提示", "\n".join(errors))
        else:
            self.info.setText("请在两个终端中手动粘贴送审文字。")

    def _copy_submission(self):
        snapshot = self.reading.current
        if not snapshot or self.reading.error or self._closing or self._submission_dialog is not None:
            return
        try:
            # 在打开预览前固定内容。确认时不再读取当前稿件或选区。
            text = submission_text(snapshot.timestamp, self._excerpt(), self.note.toPlainText())
        except ValueError as exc:
            QMessageBox.warning(self, "无法生成送审文字", str(exc))
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("确认复制同版送审文字")
        dialog.resize(500, 520)
        layout = QVBoxLayout(dialog)
        hint = label("请核对下方完整内容。复制后需手动分别粘贴给 Claude 和 Codex。"
                     "系统剪贴板历史或同步功能可能保留稿件。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        preview = text_area("answer")
        preview.setAccessibleName("待复制的完整送审文字")
        preview.setTextInteractionFlags(Qt.NoTextInteraction)
        preview.setContextMenuPolicy(Qt.NoContextMenu)
        preview.setPlainText(text)
        layout.addWidget(preview, 1)
        actions = row()
        cancel = button("取消", "pill")
        cancel.setDefault(True)
        cancel.clicked.connect(dialog.reject)
        confirm = button("确认复制", "send")
        confirm.setAutoDefault(False)
        confirm.clicked.connect(dialog.accept)
        actions.addWidget(cancel)
        actions.addWidget(confirm, 1)
        layout.addLayout(actions)
        self._submission_dialog = dialog
        try:
            if dialog.exec_() == QDialog.Accepted and not self._closing:
                QApplication.clipboard().setText(text)
                self.info.setText("已复制。请分别粘贴给 Claude 和 Codex。")
        finally:
            self._submission_dialog = None
            dialog.deleteLater()

    def _copy(self):
        QApplication.clipboard().setText(self.answer.toPlainText())
        self.copy.setText("已复制")
        QTimer.singleShot(1500, lambda: self.copy.setText("复制"))

    def closeEvent(self, event):
        self._closing = True
        for window in list(self.tools.values()):
            window.reject()
        if self._submission_dialog is not None:
            self._submission_dialog.reject()
        self.refresh.stop()
        self.poll.stop()
        self.follower.set_enabled(False)
        if self.review:
            self.review.cancel.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)
