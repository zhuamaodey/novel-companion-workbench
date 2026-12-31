"""侧栏视觉样式和内置矢量图标，离线运行。"""
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QFrame, QLabel, QPushButton, QSizePolicy

GREEN = "#146752"
INK = "#192F2A"


def icon(name, color=GREEN):
    pix = QPixmap(96, 96)
    pix.fill(Qt.transparent)
    pix.setDevicePixelRatio(4)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    if name == "logo":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(GREEN))
        p.drawRoundedRect(QRectF(0, 0, 24, 24), 7, 7)
        leaf = QPainterPath(QPointF(6, 16))
        leaf.cubicTo(6, 9, 11, 5, 19, 5)
        leaf.cubicTo(18, 10, 16, 17, 8, 17)
        leaf.lineTo(15.8, 8.4)
        leaf.closeSubpath()
        p.setBrush(QColor("#F3F7DD"))
        p.drawPath(leaf)
        p.setPen(QPen(QColor("#EEBF64"), 1.6, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(5.8, 19), QPointF(11.8, 12.3))
    elif name == "folder":
        path = QPainterPath(QPointF(2.5, 7))
        for pt in [(2.5, 5), (9, 5), (11.5, 7.5), (21, 7.5), (21, 18.5), (2.5, 18.5)]:
            path.lineTo(*pt)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(3, 11, 20, 11)
    elif name == "refresh":
        p.drawArc(QRectF(4, 4, 16, 16), 49 * 16, 275 * 16)
        p.drawLine(18, 3, 18, 7)
        p.drawLine(18, 7, 14, 7)
    elif name == "send":
        p.drawLine(4, 12, 20, 12)
        p.drawLine(13, 5, 20, 12)
        p.drawLine(13, 19, 20, 12)
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 12, 13), 2, 2)
        p.drawLine(4, 15, 4, 4)
        p.drawLine(4, 4, 14, 4)
    elif name == "book":
        for end in [2, 22]:
            path = QPainterPath(QPointF(12, 7))
            path.quadTo((end + 12) / 2, 4, end, 5)
            path.lineTo(end, 18)
            path.quadTo((end + 12) / 2, 17, 12, 20)
            path.closeSubpath()
            p.drawPath(path)
    elif name == "stop":
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(6, 6, 12, 12), 2, 2)
    p.end()
    return QIcon(pix)


def label(text="", role="normal"):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setObjectName(role)
    return item


def button(text="", style="subtle", tip="", image=None):
    item = QPushButton(text)
    item.setObjectName(style)
    item.setCursor(Qt.PointingHandCursor)
    item.setToolTip(tip)
    if not text:
        item.setAccessibleName(tip)
    if image:
        item.setIcon(icon(image))
    item.setMinimumHeight(30)
    item.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
    return item


def rule():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


QSS = """
QWidget {
    background: #F6F7F3; color: #192F2A; font-family: 'Microsoft YaHei UI'; font-size: 13px;
    selection-color: #103F33; selection-background-color: #C1E6D6;
}
QLabel, QCheckBox, QStackedWidget { background: transparent; }
QLabel#title { font-weight: 700; font-size: 19px; }
QLabel#hint { color: #596F67; font-size: 12px; }
QLabel#small { color: #236F56; font-size: 12px; font-weight: 600; }
QLabel#heading { font-size: 13px; font-weight: 600; }
QLabel#warning { color: #AB4E32; font-size: 12px; }
QFrame#paper { background: #FFFFFF; border: 1px solid #D9E2DA; border-radius: 12px; }
QFrame#rule { background-color: #DCE3DC; border: none; }
QPushButton {
    background: transparent; color: #506960; font-weight: 500; padding: 2px 7px;
    border: 1px solid transparent; border-radius: 7px;
}
QPushButton:hover { background: #E7EFE7; color: #11553F; }
QPushButton:pressed { background: #D6EBDF; }
QPushButton:focus { border-color: #88AE9E; }
QPushButton:disabled { color: #91A197; }
QPushButton#nav { color: #62766E; padding: 4px 10px; font-size: 14px; font-weight: 600; }
QPushButton#nav:checked { background: #E0EDE4; color: #14583F; }
QPushButton#nav:disabled { color: #88978E; }
QPushButton#pill { background: #FFFFFF; border-color: #D8E0D9; color: #465F55; padding: 2px 8px; }
QPushButton#pill:hover, QPushButton#pill:focus { border-color: #82AC99; }
QPushButton#pill:checked { color: #115B43; border-color: #79AB93; background: #E3F2E8; font-weight: 600; }
QPushButton#pill:disabled { color: #9FA9A2; background: #F4F5F1; border-color: #E2E6E1; }
QPushButton#send, QPushButton#stop {
    background: #146752; color: #FFFFFF; font-size: 14px; font-weight: 600; border-radius: 10px;
}
QPushButton#send:hover { background: #10533F; }
QPushButton#send:disabled { background: #DCE5DE; color: #637B6F; }
QPushButton#stop { background: #934B37; }
QPushButton#stop:hover { background: #7D3A28; }
QCheckBox { color: #285D48; spacing: 5px; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #9EB3A7; border-radius: 5px; background: white; }
QCheckBox::indicator:checked { background: #1B775A; border: 3px solid #D3EADF; width: 10px; height: 10px; }
QComboBox {
    background: #FFFFFF; border-radius: 7px; border: 1px solid #D8E0D9;
    min-height: 28px; padding: 1px 6px; color: #253B34;
}
QComboBox:focus, QComboBox:hover { border-color: #93B6A7; }
QComboBox::drop-down { width: 21px; border: none; }
QComboBox { padding-right: 20px; }
QComboBox#chapter { font-size: 14px; font-weight: 600; padding-left: 8px; }
QComboBox#range { background: #EDF3EC; border: 0; min-height: 24px; font-size: 12px; color: #20593F; }
QComboBox QAbstractItemView, QMenu {
    background: white; border: 1px solid #D9E2DA; outline: 0; padding: 4px;
    selection-background-color: #E4F1E9; selection-color: #10533F;
}
QAbstractItemView::item, QMenu::item { padding: 6px; }
QMenu::item:selected { background: #E4F1E9; }
QPlainTextEdit { background: white; border: none; font-size: 15px; color: #273C34; }
QPlainTextEdit#draft { font-family: 'Microsoft YaHei UI'; }
QPlainTextEdit#answer { font-size: 14px; }
QPlainTextEdit#note {
    padding: 5px 7px; font-size: 13px; background: #FFFFFF; border: 1px solid #D8E0D9; border-radius: 8px;
}
QPlainTextEdit#note:focus { border-color: #78AB93; }
QScrollBar:vertical { background: transparent; width: 7px; margin: 0; }
QScrollBar::handle:vertical { background: #CDD9CF; min-height: 26px; border-radius: 3px; }
QScrollBar::handle:vertical:hover { background: #97B6A5; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QToolTip { color: white; background: #233E35; border: none; padding: 5px; }
"""
