"""独立工具窗共享侧栏的工作线程。工作线程永远不操作 Qt 控件。"""
import json
import re
from threading import Event
from time import monotonic

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QPlainTextEdit, QStackedWidget, QVBoxLayout, QWidget,
)

from providers import ProviderError
from .history import HistoryError
from .style import button, label


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _reply(text, name):
    # 只接受单个对象。允许 CLI 将完整回复包在代码块里。
    try:
        text = text.strip()
        fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.I | re.S)
        result = json.loads(fence[1] if fence else text, object_pairs_hook=_unique_fields)
        if not isinstance(result, dict):
            raise ValueError
        json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return result
    except (ValueError, RecursionError):
        raise ProviderError(f"{name} 未返回有效的 JSON 对象，请重试。") from None


class Request:
    def __init__(self, providers, message):
        self.providers = providers
        self.message = message
        self.cancel = Event()
        self.started = monotonic()

    def run(self, task, keys):
        # 同时需要两端时，先确认第二端也可用，避免无谓地发给第一端。
        for key in keys:
            provider = self.providers.get(key)
            if not provider:
                raise ProviderError(f"未接入 {key}，请检查本机 CLI。")
            ok, reason = provider.available()
            if not ok:
                raise ProviderError(reason)
        if not self.cancel.is_set():
            return task(self.ask)

    def ask(self, key, prompt):
        if self.cancel.is_set():
            raise ProviderError("已停止。")
        provider = self.providers[key]
        self.message = f"等待 {provider.name} 回复"
        try:
            reply = provider.review(prompt, self.cancel)
        except ProviderError:
            raise
        except Exception:
            raise ProviderError(f"{provider.name} 调用失败，请检查本机 CLI。") from None
        return _reply(reply, provider.name)


def row(*widgets):
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        layout.addWidget(w)
    return layout


def action(title, slot, style="pill"):
    item = button(title, style)
    item.setAutoDefault(False)
    item.clicked.connect(slot)
    return item


def reader(name):
    edit = QPlainTextEdit()
    edit.setObjectName("answer")
    edit.setReadOnly(True)
    edit.setAccessibleName(name)
    edit.setTabChangesFocus(True)
    edit.setMinimumHeight(65)
    return edit


def card(layout):
    frame = QFrame()
    frame.setObjectName("paper")
    layout.addWidget(frame, 1)
    body = QVBoxLayout(frame)
    body.setContentsMargins(14, 12, 14, 12)
    body.setSpacing(9)
    return body


class Workshop(QDialog):
    def __init__(self, panel, title):
        super().__init__(panel)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setStyleSheet("""
            QLineEdit, QListWidget, QTableWidget {
                padding: 5px; background: white; border: 1px solid #D8E0D9; border-radius: 7px;
            }
            QLineEdit:focus, QListWidget:focus, QTableWidget:focus { border-color: #78AB93; }
            QLineEdit { padding: 8px; font-size: 14px; }
            QHeaderView::section {
                background: #E3F2E8; color: #115B43; font-weight: 600; padding: 7px; border: none;
            }
            QTableWidget { gridline-color: #D9E2DA; }
            QTableWidget::item:selected { background: #DDF1E8; color: #115B43; }
        """)
        self.pool = panel.pool
        self.providers = panel.providers
        self.closed = False
        self.job = None
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._collect)
        self.finished.connect(self._shutdown)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 12)
        outer.setSpacing(10)
        self.banner = QWidget()
        self.header = row(label(title, "title"))
        self.header.addStretch()
        self.banner.setLayout(self.header)
        outer.addWidget(self.banner)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        self.status = label("", "hint")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(30)
        self.stop = action("停止", self._stop, "stop")
        self.stop.hide()
        bar = row(self.status, self.stop)
        bar.setStretch(0, 1)
        outer.addLayout(bar)

    def page(self, caption):
        page = QWidget()
        self.pages.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        hint = label(caption, "small")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return layout

    def show_page(self, index, message=""):
        self.pages.setCurrentIndex(index)
        self.status.setText(message)

    def start(self, task, done, *, keys=(), message="正在本地读取"):
        # 原生文件选择框运行嵌套事件循环，返回时侧栏可能已经自动退出。
        if self.closed or self.job is not None:
            return
        self.request = Request(self.providers, message)
        self.done_callback = done
        self.job = self.pool.submit(self.request.run, task, keys)
        self.pages.setEnabled(False)
        self.banner.setEnabled(False)
        self.stop.setEnabled(True)
        self.stop.show()
        self.status.setText(message)
        self.timer.start()

    def _collect(self):
        request = self.request
        if not self.job.done():
            if not request.cancel.is_set():
                self.status.setText(f"{request.message}  ·  {int(monotonic() - request.started)} 秒")
            return
        self.timer.stop()
        job, self.job = self.job, None
        done, self.done_callback = self.done_callback, None
        self.pages.setEnabled(True)
        self.banner.setEnabled(True)
        self.stop.hide()
        if request.cancel.is_set():
            self.status.setText("已停止。已发送的内容无法撤回。")
            return
        self.status.clear()
        try:
            result = job.result()
        except (ValueError, HistoryError, ProviderError) as exc:
            self.status.setText(str(exc))
        except Exception:
            self.status.setText("本次操作未完成，请检查输入和本机 CLI。")
        else:
            done(result)

    def _stop(self):
        self.request.cancel.set()
        self.stop.setEnabled(False)
        self.status.setText("正在停止…")

    def _shutdown(self):
        self.closed = True
        self.timer.stop()
        if self.job is not None:
            self.request.cancel.set()
            self.job.cancel()
            self.done_callback = None
