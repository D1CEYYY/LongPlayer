"""Окно просмотра: увеличение колесом, мини-окно поверх других программ, субтитры из файла."""
import bisect
import ctypes
import html
import os
import re
from ctypes import wintypes

from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtWidgets import QFileDialog, QSizePolicy, QWidget

MAX_ZOOM = 4.0
MAX_SIDE = 8192  # больше не осилит видеопамять
SUB_TYPES = (".srt", ".vtt")
STAMP = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})")
SetWindowPos = ctypes.WinDLL("user32").SetWindowPos
SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]


class Stage(QWidget):
    """Рамка, внутри которой видео может быть больше самой рамки."""

    def __init__(self, video):
        super().__init__()
        self.setObjectName("stage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet("QWidget#stage { background: #000000; }")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video = video
        video.setParent(self)
        self.zoom, self.center = 1.0, (0.5, 0.5)

    def limit(self):
        return max(1.0, min(MAX_ZOOM, MAX_SIDE / max(1, self.width() * self.devicePixelRatioF())))

    def place(self):
        w, h, z = self.width(), self.height(), self.zoom
        big = round(w * z), round(h * z)
        x = min(0, max(w - big[0], round(w / 2 - self.center[0] * big[0])))
        y = min(0, max(h - big[1], round(h / 2 - self.center[1] * big[1])))
        self.center = (w / 2 - x) / max(1, big[0]), (h / 2 - y) / max(1, big[1])
        self.video.setGeometry(QRect(x, y, *big))

    def zoom_at(self, zoom, pos):
        """Меняет увеличение так, чтобы точка под мышью осталась на месте."""
        g = self.video.geometry()
        fx, fy = (pos.x() - g.x()) / max(1, g.width()), (pos.y() - g.y()) / max(1, g.height())
        self.zoom = min(self.limit(), max(1.0, zoom))
        w, h = self.width() * self.zoom, self.height() * self.zoom
        self.center = (self.width() / 2 - pos.x() + fx * w) / max(1, w), (self.height() / 2 - pos.y() + fy * h) / max(1, h)
        self.place()

    def pan(self, dx, dy):
        g = self.video.geometry()
        self.center = self.center[0] - dx / max(1, g.width()), self.center[1] - dy / max(1, g.height())
        self.place()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.zoom = min(self.zoom, self.limit())
        self.place()


def read_subs(path):
    """Файл .srt или .vtt -> [(начало, конец, текст)] по порядку."""
    if os.path.getsize(path) > 20_000_000:
        raise ValueError("слишком большой файл")
    with open(path, "rb") as f:
        raw = f.read()
    order = ("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1251", "latin-1")
    for code in order:
        try:
            text = raw.decode(code)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("непонятная кодировка")
    lines, out = text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), []
    marks = [(i, m) for i, m in ((i, STAMP.search(x)) for i, x in enumerate(lines)) if m]
    for n, (i, m) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(lines)
        body = lines[i + 1:end]
        if "" in body:
            body = body[:body.index("")]
        elif n + 1 < len(marks) and body and body[-1].strip().isdigit():
            body = body[:-1]
        words = html.unescape(re.sub(r"<[^>]*>|\{\\[^}]*\}", "", "\n".join(body))).strip()
        g = [int(x or 0) for x in m.groups()]
        g[3], g[7] = (int((m[k] + "00")[:3]) for k in (4, 8))
        a, b = (((h * 60 + mn) * 60 + s) * 1000 + ms for h, mn, s, ms in (g[:4], g[4:]))
        if words and b > a:
            out.append((a, b, words))
    return sorted(out)


class ViewMixin:
    mini = False
    press = None
    dragged = False
    subs, sub_path, sub_starts, sub_longest = [], "", [], 0

    # ---------- увеличение ----------
    def wheelEvent(self, e):
        if not self.on_picture(e) or not e.angleDelta().y():
            return super().wheelEvent(e)
        old = self.stage.zoom
        self.stage.zoom_at(old * 1.2 ** (e.angleDelta().y() / 120), self.stage.mapFrom(self, e.position().toPoint()))
        if self.stage.zoom < 1.02:
            self.stage.zoom = 1.0
            self.stage.place()
        if self.stage.zoom != old:
            self.toast(f"Увеличение {self.stage.zoom * 100:.0f} %" + (
                "  •  тащи мышью, Z — вернуть" if self.stage.zoom > 1 else ""), 2000)
        e.accept()

    def reset_zoom(self):
        self.stage.zoom, self.stage.center = 1.0, (0.5, 0.5)
        self.stage.place()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.on_picture(e):
            self.press, self.dragged = e.position().toPoint(), False

    def mouseMoveEvent(self, e):
        if self.press is not None and self.stage.zoom > 1:
            move = e.position().toPoint() - self.press
            if self.dragged or move.manhattanLength() > 6:
                self.dragged, self.press = True, e.position().toPoint()
                self.stage.pan(move.x(), move.y())

    def mouseReleaseEvent(self, e):
        # один щелчок по видео — пауза, двойной — весь экран
        if e.button() == Qt.MouseButton.LeftButton and self.press is not None:
            self.press = None
            if not self.dragged:
                self.click_timer.start()

    # ---------- мини-окно ----------
    def toggle_mini(self):
        if self.mini:
            return self.leave_mini()
        if not self.path:
            return
        self.leave_fullscreen()
        self.set_clip(False)
        self.mini_back = self.saveGeometry()
        self.mini = True
        if self.isMaximized():
            self.showNormal()
        self.bar.hide()
        self.marks.fullscreen(True)
        self.setMinimumSize(240, 135)
        size = self.video.videoSink().videoFrame().size()
        ratio = size.height() / size.width() if size.width() > 0 and size.height() > 0 else 9 / 16
        w = 480 if ratio <= 1 else 300
        area = self.screen().availableGeometry()
        w, h = w, min(round(w * ratio), area.height() - 80)
        self.resize(w, h)
        self.move(area.right() - w - 24, area.bottom() - h - 24 - (self.frameGeometry().height() - self.height()))
        self.keep_on_top(True)

    def leave_mini(self):
        if self.mini:
            self.mini = False
            self.keep_on_top(False)
            self.setMinimumSize(1000, 600)
            self.restoreGeometry(self.mini_back)
            self.marks.fullscreen(False)
            self.bar.show()

    def keep_on_top(self, on):
        # флаг Qt пересоздал бы окно и сбросил роллер, поэтому просим саму Windows
        SetWindowPos(int(self.winId()), -1 if on else -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    # ---------- субтитры из файла ----------
    def find_subs(self):
        """Субтитры, выбранные раньше, или файл с тем же именем рядом с видео."""
        chosen = self.state["subs"].get(self.path) if isinstance(self.state.get("subs"), dict) else None
        self.set_subs([], "")
        if chosen == "":
            return
        if isinstance(chosen, str) and os.path.isfile(chosen):
            return self.load_subs(chosen, True)
        stem = os.path.splitext(os.path.basename(self.path))[0].lower()
        try:
            names = [n for n in os.listdir(os.path.dirname(self.path)) if n.lower().endswith(SUB_TYPES)
                     and (n.lower()[:-4] == stem or n.lower().startswith(stem + "."))]
        except OSError:
            return
        rank = lambda n: (n.lower()[:-4] != stem, ".ru" not in n.lower() and ".rus" not in n.lower(), n)
        if names:
            self.load_subs(os.path.join(os.path.dirname(self.path), min(names, key=rank)), True)

    def load_subs(self, path, quiet=False):
        try:
            items = read_subs(path)
        except (OSError, ValueError) as e:
            return None if quiet else self.show_error(f"Не удалось открыть субтитры:\n{e}")
        if not items:
            return None if quiet else self.show_error("В этом файле нет субтитров.")
        self.media.setActiveSubtitleTrack(-1)
        self.set_subs(items, path)
        if not quiet:
            self.keep_subs(path)
            self.toast("Субтитры включены: " + os.path.basename(path))

    def set_subs(self, items, path):
        self.subs, self.sub_path = items, path
        self.sub_starts = [x[0] for x in items]
        self.sub_longest = max((b - a for a, b, _ in items), default=0)
        self.draw_subs("")
        self.sub_timer.start() if items else self.sub_timer.stop()
        self.show_subs()
        if not self.media.isPlaying() and self.own_frame is None and self.media.position() > 0:
            self.seek(self.position())  # на паузе просим кадр заново, уже с текстом или без

    def keep_subs(self, path):
        if not isinstance(self.state.get("subs"), dict):
            self.state["subs"] = {}
        keep = self.state["subs"]
        keep.pop(self.path, None)
        keep[self.path] = path
        while len(keep) > 300:
            keep.pop(next(iter(keep)))
        self.save_state()

    def subs_off(self):
        self.set_subs([], "")
        self.keep_subs("")

    def choose_subs(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть субтитры", os.path.dirname(self.path), "Субтитры (*.srt *.vtt)")
        if path:
            self.load_subs(path)

    def show_subs(self, now=None):
        if not self.subs:
            return
        now = self.position() if now is None else now
        i, words = bisect.bisect_right(self.sub_starts, now) - 1, []
        while i >= 0 and now - self.sub_starts[i] <= self.sub_longest:
            if self.subs[i][1] > now:
                words.insert(0, self.subs[i][2])
            i -= 1
        self.draw_subs("\n".join(words))

    def draw_subs(self, text):
        # Qt рисует текст вместе со следующим кадром, поэтому он должен стоять до прихода кадра
        if self.video.videoSink().subtitleText() != text:
            self.video.videoSink().setSubtitleText(text)
