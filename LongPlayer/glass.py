"""Матовое стекло: за панелями видны размытые цвета самого видео.

Цвета берутся с экрана сильно уменьшенной картинкой в отдельном потоке, поэтому видео и перемотка не ждут.
"""
import ctypes
import os
import queue
import threading
from ctypes import wintypes

from PyQt6.QtCore import QObject, QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

W, H = 48, 27
SOLID = "#161618"


class Header(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG), ("planes", wintypes.WORD), ("bits", wintypes.WORD),
                ("rest", wintypes.DWORD * 6)]


def api(dll, name, result, *args):
    f = getattr(ctypes.WinDLL(dll), name)
    f.restype, f.argtypes = result, args
    return f


P, I = ctypes.c_void_p, ctypes.c_int
GetDC, ReleaseDC = api("user32", "GetDC", P, P), api("user32", "ReleaseDC", I, P, P)
ClientToScreen = api("user32", "ClientToScreen", I, P, ctypes.POINTER(wintypes.POINT))
WindowFromPoint = api("user32", "WindowFromPoint", P, wintypes.POINT)
Owner = api("user32", "GetWindowThreadProcessId", wintypes.DWORD, P, ctypes.POINTER(wintypes.DWORD))
CreateCompatibleDC, DeleteDC = api("gdi32", "CreateCompatibleDC", P, P), api("gdi32", "DeleteDC", I, P)
CreateDIBSection = api("gdi32", "CreateDIBSection", P, P, P, wintypes.UINT, P, P, wintypes.DWORD)
SelectObject, DeleteObject = api("gdi32", "SelectObject", P, P, P), api("gdi32", "DeleteObject", I, P)
SetStretchBltMode = api("gdi32", "SetStretchBltMode", I, P, I)
StretchBlt = api("gdi32", "StretchBlt", I, P, I, I, I, I, P, I, I, I, I, wintypes.DWORD)


def ours(x, y, w, h):
    """Видео не закрыто чужим окном: иначе панели окрасились бы в его цвета."""
    pid = wintypes.DWORD()
    for part in (0.15, 0.5, 0.85):
        for down in (0.2, 0.8):
            Owner(WindowFromPoint(wintypes.POINT(round(x + w * part), round(y + h * down))), ctypes.byref(pid))
            if pid.value != os.getpid():
                return False
    return True


def soften(image, times=3):
    """Плавно увеличивает крошечную картинку: получается размытие без лесенки."""
    for _ in range(times):
        image = image.scaled(image.size() * 2, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return image


def tiny(image):
    return image.scaled(W, H, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation) \
        .convertToFormat(QImage.Format.Format_RGB32)


class Glass(QObject):
    changed = pyqtSignal()
    got = pyqtSignal(bytes)

    def __init__(self, player):
        super().__init__(player)
        self.player, self.on, self.busy = player, True, False
        self.shown = self.last = None  # что нарисовано сейчас; последний снимок
        self.same = 0
        self.jobs = queue.SimpleQueue()
        self.got.connect(self.take)
        self.timer = QTimer(self, interval=200)
        self.timer.timeout.connect(self.ask)
        self.timer.start()
        threading.Thread(target=self.work, daemon=True).start()

    def close(self):
        self.timer.stop()
        self.jobs.put(None)

    def set(self, on):
        self.on, self.last, self.same = on, None, 0
        self.changed.emit()

    def ask(self):
        p = self.player
        if not self.on or self.busy or not p.bar.isVisible() or p.isMinimized() or not p.isVisible():
            return
        if self.same > 8 and not p.media.isPlaying() and self.same % 5:  # на паузе картинка стоит, смотрим реже
            self.same += 1
            return
        area = QRect(p.stage.mapTo(p, QPoint(0, 0)), p.stage.size())
        if p.isFullScreen():  # сами панели в снимок попадать не должны
            area.adjust(0, p.top.height(), 0, -p.bar.height())
            if p.marks.panel.isVisible():
                area.setRight(p.marks.panel.x())
        if area.width() < 50 or area.height() < 50:
            return
        ratio, zero = p.devicePixelRatioF(), wintypes.POINT(0, 0)
        ClientToScreen(int(p.winId()), ctypes.byref(zero))
        place = (zero.x + round(area.x() * ratio), zero.y + round(area.y() * ratio), round(area.width() * ratio), round(area.height() * ratio))
        if ours(*place):
            self.busy = True
            self.jobs.put(place)

    def work(self):
        info, bits = Header(ctypes.sizeof(Header), W, -H, 1, 32), ctypes.c_void_p()
        memory = CreateCompatibleDC(None)
        picture = CreateDIBSection(memory, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        old = SelectObject(memory, picture)
        SetStretchBltMode(memory, 4)
        while (job := self.jobs.get()) is not None:
            screen = GetDC(None)
            ok = screen and StretchBlt(memory, 0, 0, W, H, screen, *job, 0x00CC0020)
            ReleaseDC(None, screen)
            try:
                self.got.emit(ctypes.string_at(bits, W * H * 4) if ok else b"")
            except RuntimeError:  # плеер уже закрыт
                break
        SelectObject(memory, old)
        DeleteObject(picture)
        DeleteDC(memory)

    def take(self, data):
        self.busy = False
        if not data or not self.on:
            return
        self.same = self.same + 1 if data == self.last else 0
        if self.same > 8:
            return
        self.last = data
        fresh = QImage(data, W, H, W * 4, QImage.Format.Format_RGB32).copy()
        if self.shown is None:
            self.shown = fresh
        else:  # цвета перетекают, а не мигают
            p = QPainter(self.shown)
            p.setOpacity(0.45)
            p.drawImage(0, 0, fresh)
            p.end()
        self.changed.emit()


# какой край видео отражается в панели
PARTS = {"top": QRect(0, 0, W, 6), "bottom": QRect(0, H - 10, W, 10), "right": QRect(W - 12, 0, 12, H)}


class GlassBar(QWidget):
    def __init__(self, glass, side):
        super().__init__()
        self.glass, self.side, self.back = glass, side, None
        glass.changed.connect(self.renew)

    def renew(self):
        self.back = None
        if self.isVisible():
            self.update()

    def resizeEvent(self, e):
        self.back = None
        super().resizeEvent(e)

    def paint_back(self):
        """Готовый фон хранится, чтобы движение полосы времени не рисовало его заново."""
        ratio = self.devicePixelRatioF()
        pix = QPixmap(self.size() * ratio)
        pix.setDevicePixelRatio(ratio)
        pix.fill(QColor("#1a1a1f"))
        p = QPainter(pix)
        area = QRectF(self.rect())
        if self.glass.shown is not None:
            part = self.glass.shown.copy(PARTS[self.side])
            part = part.flipped(Qt.Orientation.Horizontal if self.side == "right" else Qt.Orientation.Vertical)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(area, soften(part, 2))
        p.fillRect(self.rect(), QColor(20, 20, 26, 178))
        light = QColor(255, 255, 255, 34)  # блик по краю стекла
        if self.side == "bottom":
            p.fillRect(QRectF(0, 0, area.width(), 1), light)
        elif self.side == "top":
            p.fillRect(QRectF(0, area.height() - 1, area.width(), 1), light)
        else:
            p.fillRect(QRectF(0, 0, 1, area.height()), light)
        p.end()
        return pix

    def paintEvent(self, _):
        p = QPainter(self)
        if not self.glass.on:
            return p.fillRect(self.rect(), QColor(SOLID))
        if self.back is None:
            self.back = self.paint_back()
        p.drawPixmap(0, 0, self.back)
