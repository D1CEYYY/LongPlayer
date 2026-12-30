"""Внешний вид LongPlayer: стиль, иконки, полосы времени, стартовый экран."""
import os

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QLinearGradient, QRadialGradient, QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF, QTextLayout, QTextOption
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QProgressBar, QPushButton,
                             QScrollArea, QToolButton, QVBoxLayout, QWidget)

from glass import soften, tiny

TEXT, MUTED, BLUE, AMBER, RED = "#f5f5f7", "#a1a1a8", "#0a84ff", "#ffd60a", "#ff453a"
ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), "art").replace("\\", "/")

# цвета деталей: со стеклом они полупрозрачные, без него сплошные
GLASS = {"@window": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #1c2a45, stop:0.45 #18181e, stop:1 #2d1f3a)",
         "@card": "rgba(255, 255, 255, 18)", "@line": "rgba(255, 255, 255, 30)", "@button": "rgba(255, 255, 255, 30)",
         "@hover": "rgba(255, 255, 255, 48)", "@press": "rgba(255, 255, 255, 66)", "@field": "rgba(0, 0, 0, 70)",
         "@group": "rgba(255, 255, 255, 20)", "@menu": "rgba(38, 38, 46, 240)", "@off": "rgba(255, 255, 255, 12)"}
SOLID = {"@window": "#121214", "@card": "#1c1c1e", "@line": "#2c2c2e", "@button": "#2c2c2e", "@hover": "#3a3a3c", "@press": "#48484a",
         "@field": "#242426", "@group": "#1f1f21", "@menu": "#242426", "@off": "#212123"}
SHEET = """
QWidget { color: #f5f5f7; font-family: 'Segoe UI'; font-size: 10pt; }
QMainWindow { background: #121214; } QDialog, QMessageBox, QInputDialog { background: @window; }
QFrame#clip, QFrame#card { background: @card; border: 1px solid @line; border-radius: 16px; }
QFrame#group { background: @group; border: 1px solid @line; border-radius: 18px; }
QLabel#muted { color: #b4b4bc; } QLabel#title { font-size: 11pt; font-weight: 600; }
QLabel#h1 { font-size: 21pt; font-weight: 600; } QLabel#h2 { font-size: 12pt; font-weight: 600; }
QLabel#key { background: @button; border: 1px solid @line; border-radius: 6px; padding: 3px 8px; }
QToolTip { background: #2c2c2e; color: #f5f5f7; border: 1px solid #48484a; padding: 4px; }
QPushButton { background: @button; border: 1px solid transparent; border-radius: 16px; padding: 7px 15px; }
QPushButton:hover { background: @hover; } QPushButton:pressed { background: @press; }
QPushButton:disabled { color: #77777f; background: @off; }
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #0a84ff; }
QPushButton#primary { background: #0a78ea; color: #ffffff; font-weight: 600; } QPushButton#primary:hover { background: #2b90fb; }
QPushButton[tall="1"] { border-radius: 23px; }
QPushButton#recent, QPushButton#hero { background: transparent; text-align: left; padding: 0; border-radius: 16px; }
QPushButton#hero { background: @card; border: 1px solid @line; border-radius: 22px; }
QPushButton#recent:hover { background: @card; } QPushButton#hero:hover { background: @button; }
QPushButton#flat { background: transparent; } QPushButton#flat:hover { background: @button; }
QPushButton#drop { background: @card; border: 2px dashed @hover; border-radius: 22px; }
QPushButton#drop:hover { background: @button; border-color: #0a84ff; }
QLabel#big { font-size: 17pt; font-weight: 600; }
QLabel#go { background: #0a78ea; border-radius: 17px; padding: 8px 20px 9px 20px; font-weight: 600; }
QLabel#qr { background: #ffffff; border-radius: 18px; padding: 6px; }
QToolButton { background: transparent; border: 1px solid transparent; border-radius: 12px; padding: 5px; }
QToolButton:hover { background: @hover; } QToolButton:pressed { background: @press; }
QToolButton#act { font-size: 9pt; padding: 5px 3px 3px 3px; min-width: 62px; color: #e2e2e7; }
QToolButton#act:hover { color: #ffffff; }
QToolButton#act[on="blue"] { background: #0a63c4; color: #ffffff; } QToolButton#act[on="red"] { background: #a3261e; color: #ffffff; }
QToolButton#play { border-radius: 23px; }
QMenu, QComboBox QAbstractItemView { background: @menu; border: 1px solid #55555e; border-radius: 12px; padding: 6px; }
QComboBox QAbstractItemView { background: #2c2c2e; border-radius: 0; outline: 0; selection-background-color: #0a78ea; }
QListWidget { background: @field; border: 1px solid @line; border-radius: 12px; padding: 6px; }
QLineEdit, QComboBox, QSpinBox { background: @field; border: 1px solid @line; border-radius: 10px; padding: 7px 10px; selection-background-color: #0a78ea; }
QLineEdit:hover, QComboBox:hover, QSpinBox:hover { border-color: #77777f; }
QLineEdit#link { font-size: 11pt; padding: 11px 18px; border-radius: 22px; }
QComboBox { padding-right: 28px; } QComboBox::drop-down { border: 0; width: 28px; }
QComboBox::down-arrow { image: url("ART/down.png"); width: 12px; height: 12px; }
QSpinBox { padding-right: 24px; } QSpinBox::up-button, QSpinBox::down-button { border: 0; width: 22px; background: transparent; }
QSpinBox::up-arrow { image: url("ART/up.png"); width: 10px; height: 10px; }
QSpinBox::down-arrow { image: url("ART/down.png"); width: 10px; height: 10px; }
QScrollArea#plain, QWidget#plain { background: transparent; border: 0; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 0; } QScrollBar:horizontal { background: transparent; height: 12px; margin: 0; }
QScrollBar::handle { background: rgba(255, 255, 255, 60); border-radius: 4px; margin: 2px; min-height: 32px; min-width: 32px; }
QScrollBar::handle:hover { background: rgba(255, 255, 255, 110); } QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMenu::item { padding: 8px 28px; border-radius: 8px; } QMenu::item:selected { background: #0a78ea; } QMenu::item:disabled { color: #77777f; }
QMenu::separator { height: 1px; background: rgba(255, 255, 255, 34); margin: 5px 10px; }
QSlider::groove:horizontal { height: 4px; background: rgba(255, 255, 255, 60); border-radius: 2px; }
QSlider::sub-page:horizontal { background: #f5f5f7; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; margin: -5px 0; border-radius: 7px; background: #ffffff; }
QProgressBar { border: 0; border-radius: 2px; background: rgba(255, 255, 255, 50); max-height: 4px; min-height: 4px; }
QProgressBar::chunk { background: #0a84ff; border-radius: 2px; }
"""


def make_style(glass):
    text = SHEET.replace("ART", ART)
    for name, color in (GLASS if glass else SOLID).items():
        text = text.replace(name, color)
    return text


STYLE = make_style(False)

ICONS = {"play": 0xE768, "pause": 0xE769, "volume": 0xE767, "mute": 0xE74F, "full": 0xE740, "window": 0xE73F,
         "camera": 0xE722, "cut": 0xE8C6, "phone": 0xE8EA, "more": 0xE712, "open": 0xE8E5, "back": 0xE892,
         "next": 0xE893, "left": 0xE76B, "right": 0xE76C, "check": 0xE73E, "close": 0xE711, "link": 0xE71B, "gear": 0xE713, "movie": 0xE8B2}


def icon(name, color=TEXT, size=20):
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if name in ("record", "stop"):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        box = QRectF(size * .16, size * .16, size * .68, size * .68)
        p.drawEllipse(box) if name == "record" else p.drawRoundedRect(box, 2, 2)
    elif name in ("playfill", "pausefill"):  # сплошные, как в плеерах Apple
        p.setPen(QPen(QColor(color), size * .1, join=Qt.PenJoinStyle.RoundJoin))
        p.setBrush(QColor(color))
        if name == "playfill":
            p.drawPolygon(QPolygonF([QPointF(size * .24, size * .14), QPointF(size * .88, size * .5), QPointF(size * .24, size * .86)]))
        else:
            for x in (.2, .62):
                p.drawRect(QRectF(size * x, size * .15, size * .18, size * .7))
    elif name in ("minus5", "plus5"):  # стрелка по кругу с числом секунд
        way = -1 if name == "minus5" else 1
        p.setPen(QPen(QColor(color), size * .075, cap=Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(size * .1, size * .14, size * .8, size * .8), 90 * 16, way * 300 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        x, y, a = size / 2, size * .14, size * .16
        p.drawPolygon(QPolygonF([QPointF(x - way * a * .3, y - a), QPointF(x + way * a * 1.2, y), QPointF(x - way * a * .3, y + a)]))
        font = QFont("Segoe UI", weight=QFont.Weight.Bold)
        font.setPixelSize(round(size * .42))
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(QRectF(0, size * .06, size, size), Qt.AlignmentFlag.AlignCenter, "5")
    else:
        font = QFont("Segoe MDL2 Assets")
        font.setPixelSize(size)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, chr(ICONS[name]))
    p.end()
    return QIcon(pix)


def dark_palette():
    """Цвета для того, что стиль не описывает: галочки, диалоги, выделение."""
    p = QPalette()
    R = QPalette.ColorRole
    for role, color in ((R.Window, "#121214"), (R.Base, "#2c2c2e"), (R.AlternateBase, "#1c1c1e"), (R.Button, "#2c2c2e"),
                        (R.WindowText, TEXT), (R.Text, TEXT), (R.ButtonText, TEXT), (R.Highlight, "#0a78ea"),
                        (R.HighlightedText, "#ffffff"), (R.PlaceholderText, MUTED)):
        p.setColor(role, QColor(color))
    return p


def dress(app):
    """Одинаковый вид для всего приложения, включая заголовки окон Windows."""
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setPalette(dark_palette())
    app.setStyleSheet(STYLE)


def fmt(ms, millis=False):
    ms = max(0, int(ms))
    s, rest = divmod(ms, 1000)
    text = f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}"
    return f"{text}.{rest:03}" if millis else text


def label(text="", name="", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def push(text, slot, name="", tip=""):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(lambda: slot())
    return b


def tool(icon_name, tip, slot, text="", name="", size=20):
    b = QToolButton()
    b.setObjectName(name)
    b.setIcon(icon(icon_name, size=size))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    b.setAccessibleName(text or tip)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # чтобы пробел всегда был паузой
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if text:
        b.setText(text)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    b.clicked.connect(lambda: slot())
    return b


def highlight(button, value):
    button.setProperty("on", value)
    button.style().unpolish(button)
    button.style().polish(button)


class Menu(QMenu):
    """Меню с настоящими скруглёнными углами."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def addMenu(self, title):
        sub = Menu(self)
        sub.setTitle(title)
        super().addMenu(sub)
        return sub


def group(layout):
    """Кнопки на общей стеклянной подложке."""
    f = QFrame()
    f.setObjectName("group")
    layout.setContentsMargins(7, 3, 7, 3)
    f.setLayout(layout)
    return f


class Timeline(QWidget):
    """Полоса всего видео."""
    seek = pyqtSignal(int, bool)  # позиция, отпущена ли мышь

    def __init__(self):
        super().__init__()
        self.duration = self.position = 0
        self.a = self.b = None
        self.show_marks = False
        self.marks = []  # закладки, мс
        self.dragging = False
        self.setFixedHeight(28)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def x_of(self, ms):
        return 8 + (self.width() - 16) * ms / max(1, self.duration)

    def ms_at(self, x):
        return int(min(1, max(0, (x - 8) / max(1, self.width() - 16))) * self.duration)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        h = 7 if self.underMouse() or self.dragging else 5
        top = (self.height() - h) / 2
        p.setBrush(QColor(255, 255, 255, 60))
        p.drawRoundedRect(QRectF(8, top, self.width() - 16, h), h / 2, h / 2)
        if not self.duration:
            return
        x = self.x_of(self.position)
        p.setBrush(QColor(BLUE))
        p.drawRoundedRect(QRectF(8, top, max(0, x - 8), h), h / 2, h / 2)
        if self.show_marks and self.a is not None:
            end = self.b if self.b is not None else max(self.a, self.position)
            p.setBrush(QColor(AMBER))
            p.drawRoundedRect(QRectF(self.x_of(self.a), top - 3, max(4, self.x_of(end) - self.x_of(self.a)), h + 6), 2, 2)
        p.setBrush(QColor("#30d158"))
        for ms in self.marks:
            if ms <= self.duration:
                p.drawRoundedRect(QRectF(self.x_of(ms) - 1.5, top - 5, 3, h + 10), 1.5, 1.5)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(x - 7, self.height() / 2 - 7, 14, 14))

    def enterEvent(self, _):
        self.update()

    def leaveEvent(self, _):
        self.update()

    def mousePressEvent(self, e):
        if self.duration and e.button() == Qt.MouseButton.LeftButton:
            self.dragging = True
            self.seek.emit(self.ms_at(e.position().x()), False)

    def mouseMoveEvent(self, e):
        if self.duration:
            ms = self.ms_at(e.position().x())
            if self.dragging:
                self.seek.emit(ms, False)

    def mouseReleaseEvent(self, e):
        if self.dragging:
            self.dragging = False
            self.seek.emit(self.ms_at(e.position().x()), True)


class ClipStrip(QWidget):
    """Увеличенный участок вокруг фрагмента: края можно тянуть мышью даже в 10-часовом видео."""
    changed = pyqtSignal(str, int, bool)  # 'a' / 'b' / 'pos', время, отпущена ли мышь

    def __init__(self, timeline):
        super().__init__()
        self.t = timeline
        self.view = (0, 1)
        self.drag = None
        self.setFixedHeight(54)
        self.setMinimumWidth(240)
        self.setMouseTracking(True)

    def refit(self):
        if self.t.a is not None and self.t.b is not None and not self.drag:
            pad = max(2000, (self.t.b - self.t.a) * 0.5)
            self.view = (max(0, self.t.a - pad), min(max(1, self.t.duration), self.t.b + pad))
        self.update()

    def x_of(self, ms):
        lo, hi = self.view
        return 14 + (self.width() - 28) * (ms - lo) / max(1, hi - lo)

    def ms_at(self, x):
        lo, hi = self.view
        return int(lo + min(1, max(0, (x - 14) / max(1, self.width() - 28))) * (hi - lo))

    def paintEvent(self, _):
        if self.t.a is None or self.t.b is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 34))
        p.drawRoundedRect(QRectF(14, 22, self.width() - 28, 26), 5, 5)
        a, b = self.x_of(self.t.a), self.x_of(self.t.b)
        p.setBrush(QColor(255, 214, 10, 90))
        p.drawRect(QRectF(a, 22, b - a, 26))
        p.setBrush(QColor(AMBER))
        p.drawRect(QRectF(a, 22, b - a, 3))
        p.drawRect(QRectF(a, 45, b - a, 3))
        p.drawRoundedRect(QRectF(a - 10, 20, 11, 30), 4, 4)
        p.drawRoundedRect(QRectF(b - 1, 20, 11, 30), 4, 4)
        lo, hi = self.view
        if lo <= self.t.position <= hi:
            p.setBrush(QColor("#ffffff"))
            p.drawRect(QRectF(self.x_of(self.t.position) - 1, 18, 2, 34))
        p.setPen(QColor(TEXT))
        w = 90
        ax = min(max(0, a - w / 2), self.width() - 2 * w)
        bx = min(max(ax + w, b - w / 2), self.width() - w)
        p.drawText(QRectF(ax, 0, w, 17), Qt.AlignmentFlag.AlignCenter, fmt(round(self.t.a, -2), True)[:-2])
        p.drawText(QRectF(bx, 0, w, 17), Qt.AlignmentFlag.AlignCenter, fmt(round(self.t.b, -2), True)[:-2])

    def part_at(self, x):
        da, db = abs(x - self.x_of(self.t.a) + 5), abs(x - self.x_of(self.t.b) - 5)
        return "pos" if min(da, db) > 14 else ("a" if da < db else "b")

    def mousePressEvent(self, e):
        if self.t.a is not None and self.t.b is not None and e.button() == Qt.MouseButton.LeftButton:
            self.drag = self.part_at(e.position().x())
            if self.drag == "pos":
                self.changed.emit("pos", self.ms_at(e.position().x()), False)

    def mouseMoveEvent(self, e):
        if self.t.a is None or self.t.b is None:
            return
        x = e.position().x()
        if self.drag:
            self.changed.emit(self.drag, self.ms_at(x), False)
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor if self.part_at(x) == "pos" else Qt.CursorShape.SizeHorCursor)

    def mouseReleaseEvent(self, e):
        if self.drag:
            part, self.drag = self.drag, None
            self.changed.emit(part, self.ms_at(e.position().x()), True)
            self.refit()


class Switch(QCheckBox):
    """Переключатель вместо мелкой галочки."""
    def __init__(self, text):
        super().__init__(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 58, 32)

    minimumSizeHint = sizeHint

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(1, self.height() / 2 - 12, 42, 24)
        p.setPen(QPen(QColor(BLUE), 1.5) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor("#30d158") if self.isChecked() else QColor(255, 255, 255, 60))
        p.drawRoundedRect(box, 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(box.x() + (20 if self.isChecked() else 2), box.y() + 2, 20, 20))
        p.setPen(QColor(TEXT if self.isEnabled() else MUTED))
        p.drawText(self.rect().adjusted(54, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())


class Lines(QWidget):
    """Название в одну или несколько строк; что не влезло, заменяется многоточием."""
    def __init__(self, text, points, lines=1):
        super().__init__()
        self.text, self.lines = text, lines
        font = QFont("Segoe UI")
        font.setPointSizeF(points)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)
        self.setStyleSheet(f"font-size:{points}pt;font-weight:600")
        self.ensurePolished()
        self.setFixedHeight(self.fontMetrics().height() * lines + 2)

    def split(self):
        """С какого знака начинается каждая строка."""
        parts, layout = [], QTextLayout(self.text, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        while len(parts) < self.lines and (line := layout.createLine()).isValid():
            line.setLineWidth(self.width())
            parts.append(line.textStart())
        layout.endLayout()
        return parts

    def resizeEvent(self, _):
        self.setFixedHeight(self.fontMetrics().height() * max(1, len(self.split())) + 2)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(QColor(TEXT))
        metrics, high, parts = self.fontMetrics(), self.fontMetrics().height(), self.split()
        for i, start in enumerate(parts):
            last = i == len(parts) - 1
            text = self.text[start:] if last else self.text[start:parts[i + 1]].rstrip()
            p.drawText(QRectF(0, i * high, self.width(), high), Qt.AlignmentFlag.AlignVCenter,
                       metrics.elidedText(text, Qt.TextElideMode.ElideRight, self.width()) if last else text)


class Poster(QWidget):
    """Кадр из видео с длительностью и полосой просмотренного."""
    def __init__(self, length=0, part=0.0):
        super().__init__()
        self.length, self.part, self.pix, self.ready = length, part, None, None

    def set(self, pix):
        self.pix, self.ready = pix, None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area, shape = QRectF(self.rect()), QPainterPath()
        shape.addRoundedRect(area, 12, 12)
        p.setClipPath(shape)
        p.fillRect(self.rect(), QColor("#232327"))
        if self.pix:
            ratio = self.devicePixelRatioF()
            size = self.size() * ratio
            if self.ready is None or self.ready[0] != size:
                self.ready = size, self.pix.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            pix = self.ready[1]
            p.drawPixmap(area, pix, QRectF((pix.width() - size.width()) / 2, (pix.height() - size.height()) / 2, size.width(), size.height()))
        else:
            icon("movie", "#55555e", 32).paint(p, self.rect())
        if self.length:
            text = fmt(self.length)
            wide = self.fontMetrics().horizontalAdvance(text) + 12
            badge = QRectF(area.right() - wide - 7, area.bottom() - 30, wide, 21)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(badge, 5, 5)
            p.setPen(QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        if self.part:
            p.fillRect(QRectF(0, area.bottom() - 4, area.width(), 4), QColor(255, 255, 255, 70))
            p.fillRect(QRectF(0, area.bottom() - 4, area.width() * min(1, self.part), 4), QColor(BLUE))


class StartPage(QWidget):
    """Экран до открытия видео: продолжить недавнее, открыть файл или скачать по ссылке."""
    chosen = pyqtSignal(str)
    COLUMNS = 4
    HINT = "Видео можно перетащить прямо в окно. Ссылки: YouTube, Instagram, X."

    def __init__(self, open_file, open_phone, clear, app_icon, download, submit, settings):
        super().__init__()
        self.setObjectName("start")
        self.glass, self.back = True, None  # размытый кадр последнего видео
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # чтобы рамка выбора не висела на первой кнопке
        self.thumbs, self.small, self.submit = {}, [], submit
        logo = QLabel()
        logo.setPixmap(QIcon(app_icon).pixmap(32, 32))
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(logo)
        head.addWidget(label("LongPlayer", "h2"))
        head.addStretch(1)
        for text, picture, slot in (("Загрузки", "link", download), ("Телефон", "phone", open_phone), ("Настройки", "gear", settings)):
            b = push(" " + text, slot, "flat")
            b.setAccessibleName(text)
            b.setIcon(icon(picture, MUTED, 16))
            b.setIconSize(QSize(16, 16))
            head.addWidget(b)
        self.link = QLineEdit()
        self.link.setObjectName("link")
        self.link.setPlaceholderText("Вставь ссылку, чтобы скачать видео")
        self.link.setClearButtonEnabled(True)
        self.link.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.link.setAcceptDrops(False)  # перетащенное принимает всё окно
        self.link.returnPressed.connect(self.send)
        first = push(" Открыть видео", open_file, "primary")
        first.setAccessibleName("Открыть видео")
        first.setIcon(icon("open", "#ffffff", 16))
        first.setMinimumWidth(170)
        second = push("Скачать", self.send)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(first)
        row.addWidget(self.link, 1)
        row.addWidget(second)
        for b in (first, second, self.link):
            b.setFixedHeight(46)
            b.setProperty("tall", "1")
        self.hint = label(self.HINT, "muted")
        self.hero = QVBoxLayout()
        self.recent_title = label("Недавние", "h2")
        self.clear = push("Очистить список", clear, "flat")
        titles = QHBoxLayout()
        titles.addWidget(self.recent_title)
        titles.addStretch(1)
        titles.addWidget(self.clear)
        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        self.drop = QPushButton()
        self.drop.setObjectName("drop")
        self.drop.setMinimumHeight(300)
        self.drop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.drop.setAccessibleName("Выбрать видео на компьютере")
        self.drop.clicked.connect(lambda: open_file())
        picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        picture.setPixmap(icon("movie", BLUE, 44).pixmap(44, 44))
        inner = QVBoxLayout(self.drop)
        inner.setSpacing(8)
        inner.addStretch(1)
        inner.addWidget(picture)
        for text, name in (("Перетащи видео сюда", "big"), ("или нажми, чтобы выбрать файл. Плеер запомнит место остановки.", "muted")):
            line = label(text, name)
            line.setAlignment(Qt.AlignmentFlag.AlignCenter)
            inner.addWidget(line)
        inner.addStretch(1)
        for w in self.drop.findChildren(QWidget):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.column = QWidget()
        self.column.setObjectName("plain")
        self.column.setMaximumWidth(1240)
        box = QVBoxLayout(self.column)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        for part, gap in ((head, 22), (row, 8), (self.hint, 22), (self.hero, 0), (self.drop, 0), (titles, 8), (self.grid, 0)):
            box.addWidget(part) if isinstance(part, QWidget) else box.addLayout(part)
            box.addSpacing(gap)
        box.addStretch(1)
        page = QWidget()
        page.setObjectName("plain")
        middle = QHBoxLayout(page)
        middle.setContentsMargins(32, 20, 32, 24)
        middle.addStretch(1)
        middle.addWidget(self.column, 1000)
        middle.addStretch(1)
        area = QScrollArea()
        area.setObjectName("plain")
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.viewport().setObjectName("plain")
        area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        area.setWidget(page)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(area)

    def set_glass(self, on):
        self.glass = on
        self.update()

    def paintEvent(self, _):
        p, area = QPainter(self), QRectF(self.rect())
        p.fillRect(self.rect(), QColor("#121214"))
        if not self.glass:
            return
        if self.back:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setOpacity(0.75)
            p.drawPixmap(self.rect(), self.back)
            p.setOpacity(1)
            shade = QLinearGradient(0, 0, 0, area.height())
            shade.setColorAt(0, QColor(14, 14, 20, 150))
            shade.setColorAt(1, QColor(14, 14, 20, 205))
            return p.fillRect(self.rect(), shade)
        for x, y, color in ((.12, .05, QColor(10, 100, 230, 95)), (.92, .3, QColor(150, 70, 220, 80)), (.45, 1.05, QColor(230, 70, 130, 55))):
            spot = QRadialGradient(QPointF(area.width() * x, area.height() * y), area.width() * .55)
            spot.setColorAt(0, color)
            spot.setColorAt(1, QColor(color.red(), color.green(), color.blue(), 0))
            p.fillRect(self.rect(), spot)

    def send(self):
        if self.submit(self.link.text()):
            self.link.clear()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def fit(self):
        """Кадры в карточках всегда 16:9, какой бы ширины ни было окно."""
        wide = (min(1240, self.width() - 76) - 8 * (self.COLUMNS - 1)) // self.COLUMNS - 16
        for box, poster in self.small:
            poster.setFixedHeight(wide * 9 // 16)
            box.setFixedHeight(wide * 9 // 16 + 72)

    def show_recent(self, items):
        """items: (путь, позиция, длительность); первое видео показывается крупно"""
        self.thumbs, self.small, self.back = {}, [], None
        self.update()
        for layout in (self.hero, self.grid):
            while layout.count():
                old = layout.takeAt(0).widget()
                if old:
                    old.hide()
                    old.deleteLater()
        self.hint.setText(self.HINT)
        self.drop.setVisible(not items)
        self.clear.setVisible(bool(items))
        self.recent_title.setVisible(len(items) > 1)
        for i, (path, pos, length) in enumerate(items):
            box = QPushButton()
            box.setObjectName("recent" if i else "hero")
            box.setToolTip(path)
            box.setCursor(Qt.CursorShape.PointingHandCursor)
            box.clicked.connect(lambda _=False, p=path: self.chosen.emit(p))
            text = os.path.splitext(os.path.basename(path))[0]
            box.setAccessibleName(text)
            self.thumbs[path] = poster = Poster(length, pos / length if length else 0)
            if i:
                where = f"Остановка на {fmt(pos)}" if pos else "Смотреть с начала"
                inside = QVBoxLayout(box)
                inside.setContentsMargins(8, 8, 8, 8)
                inside.setSpacing(4)
                inside.addWidget(poster)
                inside.addSpacing(4)
                inside.addWidget(Lines(text, 10.5))
                inside.addWidget(label(where, "muted"))
                inside.addStretch(1)
                self.small.append((box, poster))
                self.grid.addWidget(box, (i - 1) // self.COLUMNS, (i - 1) % self.COLUMNS)
            else:
                where = (f"Остановка на {fmt(pos)}" + (f", осталось {fmt(length - pos)}" if length > pos else "")) if pos else "Ещё не начато"
                box.setFixedHeight(230)
                poster.setFixedSize(366, 206)
                go = label("Продолжить" if pos else "Смотреть", "go")
                words = QVBoxLayout()
                words.setSpacing(8)
                words.addStretch(1)
                words.addWidget(Lines(text, 17, 2))
                words.addWidget(label(where, "muted"))
                words.addSpacing(10)
                words.addWidget(go, 0, Qt.AlignmentFlag.AlignLeft)
                words.addStretch(1)
                inside = QHBoxLayout(box)
                inside.setContentsMargins(12, 12, 24, 12)
                inside.setSpacing(26)
                inside.addWidget(poster)
                inside.addLayout(words, 1)
                self.hero.addWidget(box)
                self.hero.addSpacing(18)
            for w in box.findChildren(QWidget):
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        for i in range(self.COLUMNS):
            self.grid.setColumnStretch(i, 1)
        self.fit()

    def set_thumb(self, path, file):
        pix = QPixmap(file)
        if path in self.thumbs and not pix.isNull():
            self.thumbs[path].set(pix)
            if path == next(iter(self.thumbs)):  # фон берётся от видео, которое показано крупно
                self.back = QPixmap.fromImage(soften(tiny(pix.toImage()), 4))
                self.update()


KEYS = [
    ("Просмотр", [("Пробел", "Пауза"), ("← →", "5 секунд"), ("Shift + ← →", "1 минута"), ("Ctrl + ← →", "10 минут"),
                  (",  .", "Кадр назад / вперёд"), ("T", "Перейти ко времени"), ("N,  Shift + N", "Следующая / прошлая сцена"), ("↑ ↓", "Громкость в плеере"),
                  ("M", "Без звука"), ("F", "На весь экран"), ("W", "Мини-окно"),
                  ("Колесо мыши", "Увеличить картинку"), ("Z", "Убрать увеличение")]),
    ("Сохранение", [("S", "Скриншот кадра"), ("Ctrl + C", "Скопировать кадр"), ("R", "Начать / закончить запись"),
                    ("X", "Вырезать фрагмент"), ("I", "Начало фрагмента здесь"), ("O", "Конец фрагмента здесь"),
                    ("G", "Фрагмент в GIF")]),
    ("Остальное", [("B", "Закладка здесь"), ("L", "Список закладок"), ("PgUp  PgDn", "Прошлая / следующая закладка"),
                   ("Backspace", "На главный экран"), ("Ctrl + O", "Открыть видео"), ("Ctrl + V", "Скачать по ссылке из буфера"), ("P", "Телефон"), ("Поворот роллера", "Перемотка, шаг в настройках"),
                   ("Shift + роллер", "По кадру"), ("Ctrl + роллер", "По минуте"),
                   ("Ctrl + Shift + роллер", "По закладкам"), ("Нажатие роллера", "Пауза")]),
]


class KeysDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Горячие клавиши")
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 24, 24, 24)
        row.setSpacing(14)
        for title, keys in KEYS:
            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(7)
            grid.setColumnStretch(1, 1)
            for i, (key, what) in enumerate(keys):
                grid.addWidget(label(key, "key"), i, 0, Qt.AlignmentFlag.AlignLeft)
                grid.addWidget(label(what), i, 1)
            row.addWidget(card(label(title, "h2"), grid), 0, Qt.AlignmentFlag.AlignTop)


def card(*rows):
    f = QFrame()
    f.setObjectName("card")
    box = QVBoxLayout(f)
    box.setContentsMargins(18, 16, 18, 18)
    box.setSpacing(10)
    for r in rows:
        box.addWidget(r) if isinstance(r, QWidget) else box.addLayout(r)
    return f
