"""Маленький кадр над полосой времени: видно, что в этом месте видео, ещё до перемотки."""
from collections import OrderedDict

from PyQt6.QtCore import QEvent, QObject, QPoint, QProcess, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

from ui import BLUE, TEXT, fmt

WIDTH, HEIGHT, LINE = 240, 135, 24
CACHE = 250
TONEMAP = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,"


class Popup(QWidget):
    """Окошко поверх всего, которое не забирает ни фокус, ни мышь."""

    def __init__(self, parent):
        F = Qt.WindowType
        super().__init__(parent, F.ToolTip | F.FramelessWindowHint | F.WindowTransparentForInput | F.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedSize(WIDTH + 4, HEIGHT + LINE + 4)
        self.pix, self.text = None, ""

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#2c2c2e"))
        p.fillRect(2, 2, WIDTH, HEIGHT, QColor("#0b0c0f"))
        if self.pix:
            size = self.pix.deviceIndependentSize().toSize()
            size.scale(WIDTH, HEIGHT, Qt.AspectRatioMode.KeepAspectRatio)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(2 + (WIDTH - size.width()) // 2, 2 + (HEIGHT - size.height()) // 2, size.width(), size.height(), self.pix)
        else:
            p.setPen(QColor(BLUE))
            p.drawText(2, 2, WIDTH, HEIGHT, Qt.AlignmentFlag.AlignCenter, "…")
        p.setPen(QColor(TEXT))
        p.drawText(2, HEIGHT + 2, WIDTH, LINE, Qt.AlignmentFlag.AlignCenter, self.text)


class HoverPreview(QObject):
    def __init__(self, ffmpeg, timeline):
        super().__init__(timeline)
        self.ffmpeg, self.line = ffmpeg, timeline
        self.path, self.hdr = "", False
        self.cache = OrderedDict()  # номер места на полосе -> кадр
        self.proc = None
        self.wanted = None
        self.popup = None
        self.delay = QTimer(self, interval=40, singleShot=True)
        self.delay.timeout.connect(self.grab)
        timeline.installEventFilter(self)

    def set_source(self, path, hdr=False):
        if (path, hdr) == (self.path, self.hdr):
            return
        self.stop()
        self.path, self.hdr = path, hdr
        self.cache.clear()

    def close(self):
        self.stop()
        self.path = ""
        self.cache.clear()

    def stop(self):
        self.hide()
        if self.proc:
            proc, self.proc = self.proc, None
            proc.kill()
            proc.waitForFinished(1000)

    def hide(self):
        self.delay.stop()
        self.wanted = None
        if self.popup:
            self.popup.hide()

    def eventFilter(self, _, e):
        kind = e.type()
        if kind == QEvent.Type.MouseMove or kind == QEvent.Type.MouseButtonPress:
            self.show_at(e.position().x())
        elif kind in (QEvent.Type.Leave, QEvent.Type.Hide):
            self.hide()
        return False

    def step(self):
        """Сколько видео приходится на один кадр превью: не мельче точки на экране."""
        return max(1000, self.line.duration / max(1, self.line.width()))

    def show_at(self, x):
        if not self.path or not self.line.duration:
            return
        if self.popup is None:
            self.popup = Popup(self.line)
        ms = self.line.ms_at(x)
        self.wanted = int(ms / self.step())
        self.popup.text = fmt(ms)
        self.popup.pix = self.nearest(self.wanted)
        spot = self.line.mapToGlobal(QPoint(int(x), 0))
        area = self.line.screen().geometry()
        left = min(max(area.left() + 4, spot.x() - self.popup.width() // 2), area.right() - self.popup.width() - 4)
        self.popup.move(left, spot.y() - self.popup.height() - 6)
        self.popup.update()
        self.popup.show()
        if self.wanted not in self.cache and not self.delay.isActive():
            self.delay.start()

    def nearest(self, n):
        """Точный кадр, а пока его нет — соседний (до 3 точек в сторону)."""
        for i in (n, n - 1, n + 1, n - 2, n + 2, n - 3, n + 3):
            if self.cache.get(i):
                return self.cache[i]
        return None

    def grab(self):
        n = self.wanted
        if n is None or n in self.cache or self.proc or not self.path:
            return  # закончится текущий кадр — возьмём самый свежий запрос
        width = round(WIDTH * self.line.devicePixelRatioF() / 2) * 2
        tone = TONEMAP if self.hdr else ""
        proc = self.proc = QProcess(self)
        guard = QTimer(proc, interval=5000, singleShot=True)  # зависший файл не должен держать очередь
        guard.timeout.connect(proc.kill)
        guard.start()
        path, hdr = self.path, self.hdr

        def finished(*_):
            data = bytes(proc.readAllStandardOutput())
            proc.deleteLater()
            if self.proc is not proc:
                return
            self.proc = None
            pix = QPixmap()
            pix.loadFromData(data)
            if (path, hdr) == (self.path, self.hdr):
                self.cache[n] = None if pix.isNull() else pix  # None — чтобы не пробовать это место без конца
                while len(self.cache) > CACHE:
                    self.cache.popitem(last=False)
            if self.wanted is not None:
                self.popup.pix = self.nearest(self.wanted)
                self.popup.update()
                self.grab()

        proc.finished.connect(finished)
        proc.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and finished())
        proc.start(self.ffmpeg, ["-v", "error", "-nostdin", "-threads", "1", "-skip_frame", "nokey", "-noaccurate_seek",
                                 "-ss", f"{n * self.step() / 1000:.3f}", "-i", path, "-map", "0:v:0", "-frames:v", "1",
                                 "-vf", f"scale={width}:-2:flags=fast_bilinear,{tone}format=yuvj420p", "-c:v", "mjpeg",
                                 "-q:v", "4", "-f", "image2pipe", "pipe:1"])
