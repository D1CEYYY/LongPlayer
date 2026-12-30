"""Закладки: моменты видео с названием и картинкой, список справа и отметки на полосе времени."""
import subprocess

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

import ui
from glass import GlassBar
from ui import MUTED, fmt, highlight, icon, label, push, tool

ui.ICONS.update(mark=0xE8A4, edit=0xE70F, trash=0xE74D)
THUMB = (96, 54)


class ThumbSignals(QObject):
    done = pyqtSignal(str, int, QImage)


class Thumb(QRunnable):
    """Картинка закладки из файла."""

    def __init__(self, ffmpeg, path, ms, wanted):
        super().__init__()
        self.args = ffmpeg, path, ms
        self.wanted = wanted
        self.signals = ThumbSignals()

    def run(self):
        ffmpeg, path, ms = self.args
        data = b""
        if self.wanted(path, ms):
            try:
                data = subprocess.run(
                    [ffmpeg, "-v", "error", "-nostdin", "-hwaccel", "auto", "-ss", f"{max(0, ms - 20) / 1000:.3f}", "-i", path,
                     "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={THUMB[0] * 2}:-2", "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1"],
                    capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW).stdout
            except (OSError, subprocess.SubprocessError):
                pass
        self.signals.done.emit(path, ms, QImage.fromData(data))


class Row(QFrame):
    def __init__(self, marks, item):
        super().__init__()
        self.marks, self.item = marks, item
        self.setObjectName("card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Перейти к этому моменту")
        self.thumb = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.thumb.setFixedSize(*THUMB)
        self.thumb.setStyleSheet("background:#0b0c0f;border-radius:5px")
        self.thumb.setPixmap(icon("mark", MUTED, 18).pixmap(18, 18))
        name = label()
        name.setText(name.fontMetrics().elidedText(item["name"] or "Без названия", Qt.TextElideMode.ElideRight, 124))
        name.setTextFormat(Qt.TextFormat.PlainText)
        if not item["name"]:
            name.setObjectName("muted")
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(name)
        low = QHBoxLayout()
        low.setSpacing(0)
        low.addWidget(label(fmt(item["ms"]), "muted"))
        low.addStretch(1)
        low.addWidget(tool("edit", "Переименовать", lambda: marks.rename(item), size=14))
        low.addWidget(tool("trash", "Удалить закладку", lambda: marks.delete(item), size=14))
        words.addLayout(low)
        box = QHBoxLayout(self)
        box.setContentsMargins(8, 6, 6, 6)
        box.setSpacing(10)
        box.addWidget(self.thumb)
        box.addLayout(words, 1)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.marks.jump(self.item["ms"])
        e.accept()  # иначе щелчок дойдёт до окна

    def mouseDoubleClickEvent(self, e):
        e.accept()


class Marks(QObject):
    def __init__(self, player, ffmpeg):
        super().__init__(player)
        self.player, self.ffmpeg = player, ffmpeg
        self.items, self.rows, self.pictures, self.jobs = [], [], {}, set()
        self.closed = False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.button = tool("mark", "Закладки (L), добавить закладку (B)", self.toggle, "Закладки", "act")

        self.panel = GlassBar(player.glass, "right")
        self.panel.setFixedWidth(290)
        head = QHBoxLayout()
        head.addWidget(label("Закладки", "title"))
        head.addStretch(1)
        head.addWidget(tool("close", "Закрыть список (L)", lambda: self.show(False), size=14))
        add = push("Добавить закладку здесь", self.add, tip="Отметить кадр, который сейчас на экране (B)")
        add.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.empty = label("Закладок пока нет. Нажми B, чтобы отметить момент и потом вернуться к нему.", "muted", True)
        inner = QWidget()
        self.list = QVBoxLayout(inner)
        self.list.setContentsMargins(0, 0, 4, 0)
        self.list.setSpacing(6)
        self.list.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidget(inner)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent}")
        inner.setStyleSheet("QWidget#marks{background:transparent}")
        inner.setObjectName("marks")
        box = QVBoxLayout(self.panel)
        box.setContentsMargins(12, 10, 8, 8)
        box.setSpacing(8)
        box.addLayout(head)
        box.addWidget(add)
        box.addWidget(self.empty)
        box.addWidget(self.scroll, 1)
        self.panel.hide()

    # ---------- хранение ----------
    def load(self):
        """Закладки открытого видео. Испорченные записи пропускаются."""
        saved = self.player.state.get("bookmarks")
        saved = saved.get(self.player.path) if isinstance(saved, dict) else None
        self.items, self.pictures = [], {}
        for x in saved if isinstance(saved, list) else []:
            if isinstance(x, dict) and type(x.get("ms")) in (int, float) and 0 <= x["ms"] < 1e10:
                name = x.get("name")
                self.items.append({"ms": int(x["ms"]), "name": name if isinstance(name, str) else ""})
        self.items.sort(key=lambda x: x["ms"])
        self.refresh()

    def store(self):
        p = self.player
        if not isinstance(p.state.get("bookmarks"), dict):
            p.state["bookmarks"] = {}
        if self.items:
            p.state["bookmarks"][p.path] = [dict(x) for x in self.items]
        else:
            p.state["bookmarks"].pop(p.path, None)
        p.save_state()
        self.refresh()

    # ---------- действия ----------
    def frame_ms(self):
        """Середина показанного кадра: переход по закладке вернёт именно его."""
        p, length = self.player, 1000 / self.player.fps
        frame, pos = p.video.videoSink().videoFrame(), p.position()
        start = frame.startTime() / 1000 if frame.isValid() else -1
        shown = start >= 0 and abs(start - pos) <= 2 * length + 50
        return (int(start + length / 2), frame) if shown else (int(pos), None)

    def add(self):
        p = self.player
        if not p.path or p.media.duration() <= 0:
            return
        ms, frame = self.frame_ms()
        same = next((x for x in self.items if abs(x["ms"] - ms) < 500 / p.fps), None)
        if same:
            return p.toast("Здесь уже есть закладка", 2500, [("Назвать", lambda: self.rename(same))])
        item = {"ms": ms, "name": ""}
        if frame is not None and not p.hdr:
            self.pictures[ms] = self.pixmap(frame.toImage())
        self.items.append(item)
        self.items.sort(key=lambda x: x["ms"])
        self.store()
        for row in self.rows:
            if row.item is item:
                QTimer.singleShot(0, lambda r=row: r in self.rows and self.scroll.ensureWidgetVisible(r))
        path = p.path
        p.toast(f"Закладка на {fmt(ms)}", 4000, [("Назвать", lambda: path == p.path and self.rename(item)),
                                                 ("Список", lambda: self.show(True))])

    def rename(self, item):
        path = self.player.path
        name, ok = QInputDialog.getText(self.player, "Закладка", f"Название для {fmt(item['ms'])}:",
                                        QLineEdit.EchoMode.Normal, item["name"])
        if ok and path == self.player.path and item in self.items:
            item["name"] = " ".join(name.split())[:120]
            self.store()

    def delete(self, item):
        if item not in self.items:
            return
        path = self.player.path
        self.items = [x for x in self.items if x is not item]
        self.store()

        def undo():
            if path == self.player.path and item not in self.items:
                self.items.append(item)
                self.items.sort(key=lambda x: x["ms"])
                self.store()
                self.player.toast("Закладка возвращена", 2000)
        self.player.toast(f"Закладка {fmt(item['ms'])} удалена", 8000, [("Вернуть", undo)])

    def jump(self, ms):
        p = self.player
        p.previewing = False
        p.seek_soon(ms)

    def next(self, direction):
        """Соседняя закладка. Возвращает True, если она есть."""
        p = self.player
        if not p.path:
            return False
        # на паузе считаем от показанного кадра: закладка стоит на его середине
        pos, half = p.position() if p.media.isPlaying() else self.frame_ms()[0], 500 / p.fps
        if direction > 0:
            item = next((x for x in self.items if x["ms"] > pos + half), None)
        else:
            back = max(half, 1500 if p.media.isPlaying() else 0)  # на ходу иначе не уйти дальше только что пройденной
            item = next((x for x in reversed(self.items) if x["ms"] < pos - back), None)
        if item is None:
            p.toast("Закладок пока нет, добавить: B" if not self.items else
                    "Дальше закладок нет" if direction > 0 else "Раньше закладок нет", 2000)
            return False
        self.jump(item["ms"])
        p.toast(f"{item['name'] or 'Закладка'} · {fmt(item['ms'])}", 2000)
        return True

    # ---------- список ----------
    def toggle(self):
        self.show(not self.panel.isVisible())

    def show(self, on):
        if on and self.player.isFullScreen():
            self.player.leave_fullscreen()
        self.panel.setVisible(on)
        highlight(self.button, "blue" if on else "")
        if on:
            self.load_pictures()

    def fullscreen(self, on):
        """На весь экран список прячется, потом возвращается."""
        self.panel.setVisible(not on and self.button.property("on") == "blue")

    def refresh(self):
        for row in self.rows:
            row.hide()
            self.list.removeWidget(row)
            row.deleteLater()
        self.rows = [Row(self, x) for x in self.items]
        for i, row in enumerate(self.rows):
            self.list.insertWidget(i, row)
            self.set_picture(row)
        self.empty.setVisible(not self.items)
        self.player.timeline.marks = [x["ms"] for x in self.items]
        self.player.timeline.update()
        if self.panel.isVisible():
            self.load_pictures()

    def pixmap(self, image):
        w, h = THUMB
        return QPixmap.fromImage(image.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def set_picture(self, row):
        pix = self.pictures.get(row.item["ms"])
        if pix is not None and not pix.isNull():
            row.thumb.setPixmap(pix)

    def wanted(self, path, ms):
        return not self.closed and path == self.player.path

    def load_pictures(self):
        path, busy = self.player.path, {j.args[1:] for j in self.jobs}
        for x in self.items:
            if x["ms"] not in self.pictures and (path, x["ms"]) not in busy:
                job = Thumb(self.ffmpeg, path, x["ms"], self.wanted)
                job.setAutoDelete(False)
                self.jobs.add(job)
                job.signals.done.connect(lambda p, ms, im, j=job: self.got_picture(j, p, ms, im), Qt.ConnectionType.QueuedConnection)
                self.pool.start(job)

    def got_picture(self, job, path, ms, image):
        self.jobs.discard(job)
        if path == self.player.path and not self.closed:
            self.pictures[ms] = QPixmap() if image.isNull() else self.pixmap(image)
            for row in self.rows:
                if row.item["ms"] == ms:
                    self.set_picture(row)

    def close(self):
        self.closed = True
        self.pool.waitForDone(5000)
