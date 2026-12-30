"""Вырезание: обрезка кадра, замедление, список фрагментов, серия кадров."""
import glob
import os
import shutil
import tempfile

from PyQt6.QtCore import (QObject, QPointF, QProcess, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, pyqtSignal)
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QProgressBar,
                             QSpinBox, QVBoxLayout, QWidget)

from ui import Menu, Switch, AMBER, fmt, label, push

SPEEDS = ((1, "Обычная скорость"), (0.5, "Медленнее в 2 раза"), (0.25, "Медленнее в 4 раза"))
SHAPES = (("Свободно", None), ("9:16", 9 / 16), ("1:1", 1.0), ("16:9", 16 / 9))
FULL = (0.0, 0.0, 1.0, 1.0)


# ---------- команды ffmpeg ----------
def picture_filters(crop, speed):
    """Общая для MP4 и GIF часть: обрезка и замедление. Пустой список — ничего не выбрано."""
    out = []
    if crop:
        x, y, w, h = ("2*trunc({}*{:.6f}/2+0.01)".format(side, v) for side, v in zip(("iw", "ih", "iw", "ih"), crop["rect"]))
        out.append(f"crop=w={w}:h={h}:x={x}:y={y}")  # ffmpeg уже повернул кадр, поэтому доли те же, что на экране
    if speed != 1:
        out.append(f"setpts=PTS/{speed:g}")
    return out


def clip_filters(crop, speed):
    video = picture_filters(crop, speed)
    if crop and crop["tall"]:
        video.append("scale=1080:1920:flags=lanczos,setsar=1")
    out = ["-vf", ",".join(video)] if video else []
    if speed != 1:
        out += ["-af", ",".join(["atempo=0.5"] * (1 if speed == 0.5 else 2))]
    return out


def encoders(ten_bit):
    """Видеокарта и запасной вариант на процессоре."""
    if ten_bit:
        gpu = ["-c:v", "hevc_nvenc", "-profile:v", "main10", "-pix_fmt", "p010le", "-tag:v", "hvc1"]
        cpu = ["-c:v", "libx265", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"]
    else:
        gpu = ["-c:v", "h264_nvenc", "-pix_fmt", "yuv420p"]
        cpu = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
    return gpu + ["-preset", "p5", "-rc", "vbr", "-cq", "20", "-b:v", "0"], cpu


def source(path, a, length):
    return ["-ss", f"{a / 1000:.3f}", "-t", f"{length / 1000:.3f}", "-i", path]


def clip_steps(src, out, maps, filters, ten_bit, audio=("-c:a", "aac", "-b:a", "192k"), end=("-movflags", "+faststart")):
    gpu, cpu = encoders(ten_bit)
    tail = [*audio, *end, out]
    return [[["-hwaccel", "auto"] + src + maps + filters + gpu + tail, src + maps + filters + cpu + tail]]


def join_steps(path, parts, out, maps, filters, ten_bit):
    """Каждый фрагмент кодируется отдельно, потом они склеиваются: память не зависит от их числа."""
    steps, temps = [], []
    for i, (a, b) in enumerate(parts):
        temp = f"{out}.{i}.mov"
        temps.append(temp)  # звук пока без сжатия, чтобы на стыках не было щелчков
        steps += clip_steps(source(path, a, b - a), temp, maps, filters, ten_bit, ("-c:a", "pcm_s16le"), ())
    names = out + ".txt"
    with open(names, "w", encoding="utf-8") as f:
        f.writelines("file '%s'\n" % t.replace("\\", "/").replace("'", "'\\''") for t in temps)
    steps.append([["-f", "concat", "-safe", "0", "-i", names, "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy",
                   *(["-tag:v", "hvc1"] if ten_bit else []), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]])
    return steps, temps + [names]


# ---------- обрезка ----------
class CropView(QWidget):
    changed = pyqtSignal()

    def __init__(self, image):
        super().__init__()
        self.size0 = image.size()
        self.pix = QPixmap.fromImage(image.scaled(1600, 1000, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation))
        self.ratio = None
        self.rect = QRectF(0, 0, image.width(), image.height())  # в точках исходного кадра
        self.drag = None
        self.setMinimumSize(560, 360)
        self.setMouseTracking(True)

    def sizeHint(self):
        return QSize(860, 520)

    def area(self):
        s = self.size0.scaled(self.width() - 24, self.height() - 24, Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF((self.width() - s.width()) / 2, (self.height() - s.height()) / 2, s.width(), s.height())

    def shown(self):
        a, k = self.area(), self.area().width() / self.size0.width()
        return QRectF(a.x() + self.rect.x() * k, a.y() + self.rect.y() * k, self.rect.width() * k, self.rect.height() * k)

    def set_ratio(self, ratio):
        self.ratio = ratio
        if ratio:
            W, H = self.size0.width(), self.size0.height()
            w = min(W, H * ratio)
            h = w / ratio
            c = self.rect.center()
            self.rect = QRectF(min(max(0, c.x() - w / 2), W - w), min(max(0, c.y() - h / 2), H - h), w, h)
        self.update()
        self.changed.emit()

    def fractions(self):
        W, H = self.size0.width(), self.size0.height()
        return self.rect.x() / W, self.rect.y() / H, self.rect.width() / W, self.rect.height() / H

    def pixels(self):
        """Как обрежет ffmpeg: чётные размеры."""
        W, H = self.size0.width(), self.size0.height()
        return tuple(2 * int(side * v / 2 + 0.01) for side, v in zip((W, H, W, H), self.fractions()))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        a, r = self.area(), self.shown()
        p.drawPixmap(a, self.pix, QRectF(self.pix.rect()))
        dark = QColor(0, 0, 0, 160)
        p.fillRect(QRectF(a.left(), a.top(), a.width(), r.top() - a.top()), dark)
        p.fillRect(QRectF(a.left(), r.bottom(), a.width(), a.bottom() - r.bottom()), dark)
        p.fillRect(QRectF(a.left(), r.top(), r.left() - a.left(), r.height()), dark)
        p.fillRect(QRectF(r.right(), r.top(), a.right() - r.right(), r.height()), dark)
        p.setPen(QColor(255, 255, 255, 70))
        for i in (1, 2):
            p.drawLine(QPointF(r.x() + r.width() * i / 3, r.top()), QPointF(r.x() + r.width() * i / 3, r.bottom()))
            p.drawLine(QPointF(r.left(), r.y() + r.height() * i / 3), QPointF(r.right(), r.y() + r.height() * i / 3))
        p.setPen(QColor(AMBER))
        p.drawRect(r)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(AMBER))
        for x in (r.left(), r.right()):
            for y in (r.top(), r.bottom()):
                p.drawEllipse(QPointF(x, y), 7, 7)

    def part_at(self, pos):
        """(по горизонтали, по вертикали): -1/1 — край, 0 — нет; None — мимо рамки."""
        r = self.shown()
        if not r.adjusted(-12, -12, 12, 12).contains(pos):
            return None
        h = -1 if abs(pos.x() - r.left()) < 12 else (1 if abs(pos.x() - r.right()) < 12 else 0)
        v = -1 if abs(pos.y() - r.top()) < 12 else (1 if abs(pos.y() - r.bottom()) < 12 else 0)
        if self.ratio and (not h or not v):
            h = v = 0  # с заданной формой размер меняют только углы
        return h, v

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            part = self.part_at(e.position())
            self.drag = part and (part, e.position(), QRectF(self.rect))

    def mouseReleaseEvent(self, _):
        self.drag = None

    def mouseMoveEvent(self, e):
        if not self.drag:
            part = self.part_at(e.position())
            C = Qt.CursorShape
            self.setCursor(C.ArrowCursor if part is None else C.SizeAllCursor if part == (0, 0) else C.SizeHorCursor if not part[1]
                           else C.SizeVerCursor if not part[0] else C.SizeFDiagCursor if part[0] == part[1] else C.SizeBDiagCursor)
            return
        (h, v), start, r0 = self.drag
        k = self.size0.width() / self.area().width()
        d = (e.position() - start) * k
        W, H = self.size0.width(), self.size0.height()
        if not h and not v:
            self.rect = QRectF(min(max(0, r0.x() + d.x()), W - r0.width()), min(max(0, r0.y() + d.y()), H - r0.height()),
                               r0.width(), r0.height())
        else:
            low = min(160, W, H)  # меньше видеокарта не кодирует
            free_w = r0.right() if h < 0 else W - r0.left()  # сколько места от закреплённого края
            free_h = r0.bottom() if v < 0 else H - r0.top()
            w = min(max(low, r0.width() + h * d.x()), free_w) if h else r0.width()
            t = min(max(low, r0.height() + v * d.y()), free_h) if v else r0.height()
            if self.ratio:
                w = min(max(w, t * self.ratio, low, low * self.ratio), free_w, free_h * self.ratio)
                t = w / self.ratio
            self.rect = QRectF(r0.right() - w if h < 0 else r0.left(), r0.bottom() - t if v < 0 else r0.top(), w, t)
        self.update()
        self.changed.emit()


class CropDialog(QDialog):
    def __init__(self, player, image, ms):
        super().__init__(player)
        self.setWindowTitle("Обрезать кадр")
        self.player, self.image, self.ms = player, image, ms
        self.view = CropView(image)
        self.shapes = []
        row = QHBoxLayout()
        row.addWidget(label("Форма", "muted"))
        for name, ratio in SHAPES:
            b = push(name, lambda r=ratio: self.shape(r))
            b.setCheckable(True)
            b.setStyleSheet("QPushButton:checked { background: #0a78ea; }")
            self.shapes.append((b, ratio))
            row.addWidget(b)
        row.addStretch(1)
        self.info = label("", "muted")
        row.addWidget(self.info)
        self.tall = Switch("Сделать видео 1080×1920 для Reels и TikTok")
        self.tall.setChecked(True)
        foot = QHBoxLayout()
        foot.addWidget(push("Сохранить кадр", self.save_picture, tip="Сохранить этот кадр обрезанной картинкой"))
        foot.addStretch(1)
        foot.addWidget(push("Без обрезки", self.drop))
        ok = push("Обрезать видео и GIF", self.apply, "primary", "Рамка подействует при сохранении фрагмента")
        ok.setDefault(True)
        foot.addWidget(ok)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 18)
        box.setSpacing(12)
        box.addLayout(row)
        box.addWidget(self.view, 1)
        box.addWidget(self.tall)
        box.addLayout(foot)
        self.view.changed.connect(self.refresh)
        old = player.crop
        self.shape(old["ratio"] if old else None)
        if old:
            x, y, w, h = old["rect"]
            W, H = image.width(), image.height()
            self.view.rect = QRectF(x * W, y * H, w * W, h * H)
            self.tall.setChecked(old["tall"] or old["ratio"] != 9 / 16)
            self.refresh()

    def shape(self, ratio):
        for b, r in self.shapes:
            b.setChecked(r == ratio)
        self.tall.setVisible(ratio == 9 / 16)
        self.view.set_ratio(ratio)

    def refresh(self):
        self.info.setText("{2} × {3}".format(*self.view.pixels()))

    def save_picture(self):
        self.player.save_picture(self.image.copy(*self.view.pixels()), self.ms)
        self.accept()

    def drop(self):
        self.player.set_crop(None)
        self.accept()

    def apply(self):
        rect = self.view.fractions()
        whole = rect[2] > 0.999 and rect[3] > 0.999
        tall = self.view.ratio == 9 / 16 and self.tall.isChecked()
        self.player.set_crop(None if whole and not tall else {"rect": rect, "ratio": self.view.ratio, "tall": tall})
        self.accept()


# ---------- серия кадров ----------
class CopySignals(QObject):
    done = pyqtSignal(list, str)


class CopyFiles(QRunnable):
    def __init__(self, pairs):
        super().__init__()
        self.pairs, self.signals = pairs, CopySignals()

    def run(self):
        saved, error = [], ""
        for src, dst in self.pairs:
            try:
                shutil.copyfile(src, dst)
                saved.append(dst)
            except OSError as e:
                error = str(e)
                break
        self.signals.done.emit(saved, error)


def series_steps(path, start_ms, count, step, folder, tone, untagged_hd):
    """Полные кадры в PNG и маленькие копии в JPG за один проход."""
    matrix = "in_color_matrix=bt709:" if untagged_hd else ""
    pick = f"select='not(mod(n,{step}))'," if step > 1 else ""
    chain = (f"[0:v:0]{pick}{tone}scale={matrix}out_range=pc,format=rgb24,split[full][x];"
             "[x]scale=240:150:force_original_aspect_ratio=decrease,format=yuvj420p[small]")
    out = ["-frames:v", str(count), "-fps_mode", "passthrough", "-atomic_writing", "1"]
    return ["-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{max(0, start_ms - 2) / 1000:.4f}", "-i", path,
            "-filter_complex", chain,
            "-map", "[full]", *out, "-c:v", "png", "-compression_level", "1", "-pred", "sub", os.path.join(folder, "%03d.png"),
            "-map", "[small]", *out, "-c:v", "mjpeg", "-q:v", "3", os.path.join(folder, "%03d.jpg")]


class SeriesDialog(QDialog):
    def __init__(self, player, ms, tone):
        super().__init__(player)
        self.setWindowTitle("Серия кадров")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.player, self.ms, self.tone = player, ms, tone
        self.path, self.fps, self.untagged = player.path, player.fps, player.untagged_hd
        self.temp = tempfile.mkdtemp(prefix="LongPlayer_")
        self.folder = self.proc = None
        self.copying = self.closing = False
        self.times = []
        self.count = QSpinBox()
        self.count.setRange(10, 20)
        self.count.setValue(12)
        self.step = QComboBox()
        for name, n in (("Каждый кадр", 1), ("Каждый 2-й", 2), ("Каждый 5-й", 5), ("Каждый 10-й", 10)):
            self.step.addItem(name, n)
        self.where = QComboBox()
        self.where.addItem("До и после момента", True)
        self.where.addItem("Начиная с момента", False)
        row = QHBoxLayout()
        row.setSpacing(10)
        for w in (label("Кадров", "muted"), self.count, self.step, self.where):
            row.addWidget(w)
        row.addStretch(1)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(200, 125))
        self.list.setGridSize(QSize(216, 162))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        self.list.setStyleSheet("QListWidget::item { border-radius: 8px; padding: 6px; } QListWidget::item:selected { background: #0a78ea; }")
        self.list.itemSelectionChanged.connect(self.refresh)
        self.info = label("", "muted")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(140)
        self.all = push("Выбрать все", self.list.selectAll)
        self.save_btn = push("Сохранить", self.save, "primary")
        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addWidget(self.info)
        foot.addWidget(self.bar)
        foot.addStretch(1)
        foot.addWidget(self.all)
        foot.addWidget(self.save_btn)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 18)
        box.setSpacing(12)
        box.addLayout(row)
        box.addWidget(self.list, 1)
        box.addLayout(foot)
        self.resize(940, 640)
        self.timer = QTimer(self, interval=150)
        self.timer.timeout.connect(self.collect)
        self.delay = QTimer(self, interval=350, singleShot=True)
        self.delay.timeout.connect(self.load)
        self.count.valueChanged.connect(lambda: self.delay.start())
        self.step.currentIndexChanged.connect(lambda: self.delay.start())
        self.where.currentIndexChanged.connect(lambda: self.delay.start())
        self.load()

    def load(self):
        self.stop()
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
        self.folder = tempfile.mkdtemp(dir=self.temp)
        self.list.clear()
        n, step, length = self.count.value(), self.step.currentData(), 1000 / self.fps
        before = min(int(self.ms / length / step + 0.1), n // 2) if self.where.currentData() else 0
        first = self.ms - before * step * length
        self.times = [max(0, first + i * step * length) for i in range(n)]
        self.now = before
        self.variants = [series_steps(self.path, first, n, step, self.folder, tone, self.untagged)
                         for tone in ([self.tone, ""] if self.tone else [""])]
        self.bar.setRange(0, n)
        self.bar.setValue(0)
        self.bar.show()
        self.info.setText("Достаю кадры…")
        self.run()
        self.timer.start()
        self.refresh()

    def run(self):
        self.proc = proc = QProcess(self)
        proc.finished.connect(lambda code, _s: self.finished(proc, code))
        proc.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and self.finished(proc, 1))
        proc.start(self.player.ffmpeg, self.variants.pop(0))

    def stop(self):
        self.timer.stop()
        proc, self.proc = self.proc, None
        if proc and proc.state() != QProcess.ProcessState.NotRunning:
            proc.kill()
            proc.waitForFinished(2000)

    def finished(self, proc, code):
        if proc is not self.proc:
            return
        if code and self.variants and not self.list.count():
            return self.run()
        self.proc = None
        self.timer.stop()
        self.collect()
        self.bar.hide()
        self.info.setText("Не удалось достать кадры из этого места" if not self.list.count() else "")
        self.refresh()

    def collect(self):
        for file in sorted(glob.glob(os.path.join(self.folder, "*.jpg")))[self.list.count():]:
            i = self.list.count()
            if not os.path.exists(file[:-4] + ".png") or i >= len(self.times):
                break
            picture = QIcon(QPixmap(file))
            picture.addPixmap(QPixmap(file), QIcon.Mode.Selected)  # без синей пелены на выбранном
            item = QListWidgetItem(picture, fmt(self.times[i], True) + ("  ●" if i == self.now else ""))
            item.setData(Qt.ItemDataRole.UserRole, (file[:-4] + ".png", int(self.times[i])))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            if i == self.now:
                item.setToolTip("Кадр, на котором стоит видео")
            self.list.addItem(item)
            self.bar.setValue(i + 1)

    def refresh(self):
        n = len(self.list.selectedItems())
        self.save_btn.setEnabled(n > 0 and not self.copying)
        self.save_btn.setText(f"Сохранить: {n}" if n else "Сохранить")
        self.all.setEnabled(self.list.count() > 0)
        if self.proc is None and self.list.count():
            self.info.setText("Нажми на кадры, которые нужно сохранить" if not n else "")

    def save(self):
        items = sorted((self.list.row(i), i.data(Qt.ItemDataRole.UserRole)) for i in self.list.selectedItems())
        if not items or self.copying:
            return
        try:
            taken, pairs = set(), []
            for _, (src, ms) in items:
                pairs.append((src, self.player.free_target(ms, ".png", taken, self.path)))
        except OSError as e:
            return self.player.show_error(f"Папка для сохранения недоступна:\n{e}")
        self.copying = True
        self.setEnabled(False)
        self.job = CopyFiles(pairs)
        self.job.setAutoDelete(False)
        self.job.signals.done.connect(self.copied, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self.job)

    def copied(self, saved, error):
        self.copying = False
        self.setEnabled(True)
        self.player.saved_many(saved, "Кадров сохранено")
        if error:
            self.player.show_error("Не удалось сохранить кадр:\n" + error)
        self.closing = True
        self.close()

    def done(self, result):  # Esc тоже приходит сюда
        if self.copying:
            return
        self.delay.stop()
        self.stop()
        shutil.rmtree(self.temp, ignore_errors=True)
        super().done(result)

    def closeEvent(self, e):
        if self.copying:
            return e.ignore()
        self.delay.stop()
        self.stop()
        shutil.rmtree(self.temp, ignore_errors=True)
        super().closeEvent(e)


# ---------- список фрагментов ----------
class PartsDialog(QDialog):
    def __init__(self, player):
        super().__init__(player)
        self.setWindowTitle("Список фрагментов")
        self.player = player
        self.list = QListWidget()
        self.list.setMinimumHeight(220)
        self.list.setToolTip("Двойной щелчок покажет фрагмент в плеере")
        self.list.itemDoubleClicked.connect(lambda _: self.show_part())
        self.list.currentRowChanged.connect(lambda _: self.refresh())
        self.info = label("", "muted")
        self.remove = push("Убрать", self.remove_part)
        self.apart = push("Сохранить отдельно", self.save_apart, tip="Каждый фрагмент — свой файл MP4")
        self.join = push("Склеить в одно видео", self.save_joined, "primary", "Один MP4: фрагменты идут по порядку списка")
        row = QHBoxLayout()
        row.setSpacing(10)
        for w in (self.remove, self.info):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.apart)
        row.addWidget(self.join)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 18)
        box.setSpacing(12)
        box.addWidget(self.list)
        box.addLayout(row)
        self.resize(640, 360)
        self.fill()

    def fill(self, at=0):
        self.list.clear()
        for i, (a, b) in enumerate(self.player.parts):
            self.list.addItem(f"{i + 1}.   {fmt(a, True)[:-2]} – {fmt(b, True)[:-2]}   ·   {(b - a) / 1000:.1f} с")
        self.list.setCurrentRow(min(at, self.list.count() - 1))
        self.refresh()

    def refresh(self):
        n = len(self.player.parts)
        self.remove.setEnabled(self.list.currentRow() >= 0)
        self.apart.setEnabled(n > 0)
        self.join.setEnabled(n > 1)
        total = sum(b - a for a, b in self.player.parts) / self.player.slow
        self.info.setText(f"Всего {total / 1000:.1f} с" if n else "Список пуст")

    def remove_part(self):
        i = self.list.currentRow()
        if i >= 0:
            del self.player.parts[i]
            self.player.update_cut()
            self.fill(i)

    def show_part(self):
        i = self.list.currentRow()
        if i >= 0:
            self.player.show_part(*self.player.parts[i])
            self.accept()

    def save_apart(self):
        if self.player.save_parts():
            self.accept()

    def save_joined(self):
        if self.player.save_joined():
            self.accept()


# ---------- часть окна плеера ----------
class CutMixin:
    crop = None  # {"rect": доли кадра, "ratio", "tall"}
    slow = 1
    parts = ()
    jobs = ()  # ждут своей очереди
    batch = None  # (сколько всего, сохранённые файлы)

    def cut_buttons(self):
        self.crop_btn = push("Обрезать кадр", self.open_crop, tip="Оставить только часть картинки, например 9:16")
        self.slow_btn = push("Скорость 1x", self.slow_menu, tip="Замедлить сохранённое видео или GIF")
        self.add_btn = push("Добавить в список", self.add_part, tip="Собрать несколько фрагментов, чтобы сохранить их вместе")
        self.parts_btn = push("", self.open_parts, tip="Показать список, сохранить фрагменты")
        self.parts_btn.hide()

    def reset_cut(self):
        self.crop, self.slow, self.parts = None, 1, []
        self.update_cut()

    def update_cut(self):
        on = "background: #123a66;"
        self.crop_btn.setText("Обрезка включена" if self.crop else "Обрезать кадр")
        self.crop_btn.setStyleSheet(on if self.crop else "")
        self.slow_btn.setText(f"Скорость {self.slow:g}x")
        self.slow_btn.setStyleSheet(on if self.slow != 1 else "")
        self.parts_btn.setText(f"Список: {len(self.parts)}")
        self.parts_btn.setVisible(bool(self.parts))
        plain = not self.crop and self.slow == 1
        self.copy_btn.setEnabled(plain)
        self.copy_btn.setToolTip("Не меняет качество и сохраняет сразу, но начало может быть на пару секунд раньше" if plain
                                 else "Недоступно с обрезкой или замедлением: видео нужно пересобрать")

    # обрезка
    def open_crop(self):
        if self.path:
            self.scrub_play = False
            self.media.pause()
            self.when_exact(self.show_crop)

    def show_crop(self):
        image, ms = self.current_frame()
        if image is not None:
            self.leave_fullscreen()
            CropDialog(self, image, ms).exec()

    def set_crop(self, crop):
        self.crop = crop
        self.update_cut()
        if crop and not self.clip.isVisible() and not self.recording:
            self.toggle_clip()

    # замедление
    def slow_menu(self):
        menu = Menu(self)
        for value, name in SPEEDS:
            act = menu.addAction(f"{value:g}x — {name}", lambda v=value: self.set_slow(v))
            act.setCheckable(True)
            act.setChecked(value == self.slow)
        self.popup(menu, self.slow_btn)

    def set_slow(self, value):
        self.slow = value
        self.update_cut()

    # серия
    def open_series(self):
        if self.path:
            self.scrub_play = False
            self.media.pause()
            self.when_exact(self.show_series)

    def show_series(self):
        frame = self.video.videoSink().videoFrame()
        ms = frame.startTime() / 1000 if frame.isValid() and frame.startTime() >= 0 else self.position()
        self.leave_fullscreen()
        SeriesDialog(self, ms, self.hdr_filter if self.hdr else "").exec()

    # фрагменты
    def add_part(self):
        t = self.timeline
        if t.a is None or t.b is None:
            return
        part = (t.a, t.b)
        if part in self.parts:
            return self.toast("Этот фрагмент уже в списке")
        self.parts = sorted([*self.parts, part])
        self.update_cut()
        self.toast(f"В списке фрагментов: {len(self.parts)}. Выбери следующий", 3000)

    def open_parts(self):
        PartsDialog(self).exec()

    def show_part(self, a, b):
        self.timeline.a, self.timeline.b = a, b
        self.set_clip(True)
        self.go(a)

    def free_target(self, ms, ext, taken, path=None):
        """Свободное имя с учётом файлов, которые ещё только будут сохранены."""
        now, self.path = self.path, path or self.path
        try:
            first = self.target(ms, ext)
        finally:
            self.path = now
        name, n = first, 2
        while name in taken or os.path.exists(name):
            name, n = f"{first[:-len(ext)]}_{n}{ext}", n + 1
        taken.add(name)
        return name

    def saved_many(self, files, text):
        for f in files:
            self.saved(f)
        if len(files) > 1:
            folder = os.path.dirname(files[-1])
            self.toast(f"✓  {text}: {len(files)}", 10_000, [("Показать в папке", lambda: QProcess.startDetached(
                "explorer.exe", ["/select,", os.path.normpath(files[-1])]))] if folder else (), "#30d158")

    def ready_to_save(self):
        if self.export:
            self.toast("Подожди: ещё сохраняется предыдущий файл")
        return not self.export and bool(self.parts)

    def save_parts(self):
        """Все фрагменты по одному. Команды собираются сразу: видео в плеере потом можно сменить."""
        if not self.ready_to_save():
            return False
        taken, jobs = set(), []
        filters = clip_filters(self.crop, self.slow)
        try:
            for a, b in self.parts:
                final = self.free_target(a, ".mp4", taken)
                part = final[:-4] + ".part.mp4"
                steps = clip_steps(source(self.path, a, b - a), part, self.maps(), filters, self.ten_bit)
                jobs.append((steps, part, final, (b - a) / self.slow, []))
        except OSError as e:
            self.show_error(f"Папка для сохранения недоступна:\n{e}")
            return False
        self.jobs, self.batch = jobs, (len(jobs), [])
        self.next_job()
        return True

    def next_job(self):
        total, files = self.batch
        self.export_label.setText(f"Сохраняю фрагмент {total - len(self.jobs) + 1} из {total}…")
        self.start_export(*self.jobs.pop(0))

    def batch_done(self, path, error):
        """True — обычное сообщение о сохранении не нужно."""
        if not self.batch:
            return False
        total, files = self.batch
        if path:
            files.append(path)
            if self.jobs:
                self.next_job()
                return True
        self.jobs, self.batch = [], None
        self.export_label.setText("Сохраняю фрагмент…")
        if files:
            self.saved_many(files, "Фрагментов сохранено")
        if path:
            return True
        if error == "Отменено" and files:
            self.toast(f"Сохранение отменено. Готовых файлов: {len(files)}")
            return True
        return False

    def save_joined(self):
        if not self.ready_to_save():
            return False
        a = self.parts[0][0]
        try:
            final = self.free_target(a, ".mp4", set())
            part = final[:-4] + ".part.mp4"
            steps, temps = join_steps(self.path, self.parts, part, self.maps(), clip_filters(self.crop, self.slow), self.ten_bit)
        except OSError as e:
            self.show_error(f"Папка для сохранения недоступна:\n{e}")
            return False
        lengths = [(b - a) / self.slow for a, b in self.parts]
        self.start_export(steps, part, final, lengths + [sum(lengths)], temps)
        return True
