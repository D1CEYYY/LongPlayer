"""LongPlayer: плеер для длинных видео (до 4K) со скриншотом, GIF, записью момента и отправкой на телефон."""
import ctypes
import glob
import json
import os
import re
import subprocess
import sys
from ctypes import wintypes

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(APP_DIR, "libs"))
os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")

import segno
from PyQt6.QtCore import (QElapsedTimer, QEvent, QObject, QPoint, QProcess, QRunnable, QSize, QStandardPaths, Qt,
                          QThreadPool, QTimer, QUrl, pyqtSignal)
from PyQt6.QtGui import QAction, QColor, QCursor, QDesktopServices, QIcon, QImage, QPixmap
from PyQt6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtNetwork import QAbstractSocket, QNetworkInterface
from PyQt6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
                             QLabel, QListWidget, QMainWindow, QMessageBox, QProgressBar, QSizePolicy, QSlider, QSpinBox,
                             QStackedWidget, QVBoxLayout, QWidget)

import background
from background import BackgroundMixin
from cut import CutMixin, clip_filters, clip_steps, picture_filters, source
from downloads import Downloads, ask_to_quit
from marks import Marks
from scenes import Scenes
from scrub import LOOSE, Scrubber
from thumbs import HoverPreview
from share import ShareServer, find_links, video_key
from glass import Glass, GlassBar
from ui import (Menu, Switch, dress, group, make_style, AMBER, BLUE, MUTED, RED, ClipStrip, KeysDialog, StartPage, Timeline, card, dark_palette, fmt, highlight, icon,
                label, push, tool)
from view import SUB_TYPES, Stage, ViewMixin

FFMPEG = (glob.glob(os.path.join(APP_DIR, "libs", "imageio_ffmpeg", "binaries", "ffmpeg*.exe")) or ["ffmpeg"])[0]
STATE_FILE = os.path.join(APP_DIR, "settings.json")
VIDEO_FILTER = ("Видео (*.mp4 *.mkv *.avi *.mov *.webm *.m4v *.ts *.m2ts *.mts *.wmv *.flv *.mpg *.mpeg *.3gp *.vob);;"
                "Все файлы (*)")
HDR_TO_SDR = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
              "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")

# Роллер клавиатуры посылает клавиши громкости: код клавиши -> направление перемотки, 0 — пауза
WM_HOTKEY = 0x0312
KNOB_KEYS = {0xAF: 1, 0xAE: -1, 0xAD: 0}  # VK_VOLUME_UP, VK_VOLUME_DOWN, VK_VOLUME_MUTE
MOD_NOREPEAT, MOD_CTRL, MOD_SHIFT = 0x4000, 2, 4
# с зажатыми Shift и Ctrl у роллера свои шаги, Ctrl + Shift прыгает по закладкам
KNOB_MODS = {MOD_SHIFT: "knob_shift", MOD_CTRL: "knob_ctrl"}
KNOB_DEFAULTS = {"knob_step": (1, "s"), "knob_shift": (1, "frame"), "knob_ctrl": (1, "min")}
# номер горячей клавиши -> (клавиша, что зажато)
KNOB_HOTKEYS = {key | mod << 8: (key, mod) for key in KNOB_KEYS for mod in ((0, 2, 4, 6) if KNOB_KEYS[key] else (0,))}
KNOB_UNITS = {"ms": "мс", "frame": "кадр.", "s": "сек.", "min": "мин."}
KNOB_PRESETS = [(1, "ms"), (10, "ms"), (100, "ms"), (1, "frame"), (1, "s"), (5, "s"), (10, "s"), (1, "min")]
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

def parse_time(text):
    """'1:23:45', '83:45', '90' (секунды), '1ч 20м 5с' -> мс или None."""
    text = text.strip().lower().replace(",", ".")
    m = re.fullmatch(r"(?:(\d+)\s*[чh]\s*)?(?:(\d+)\s*[мm]\s*)?(?:(\d+(?:\.\d+)?)\s*[сs]?)?", text)
    if text and m:
        h, mn, s = (float(x) if x else 0 for x in m.groups())
        return int((h * 3600 + mn * 60 + s) * 1000)
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}(\.\d+)?", text):
        total = 0.0
        for part in text.split(":"):
            total = total * 60 + float(part)
        return int(total * 1000)
    return None


class Export(QObject):
    """Очередь команд ffmpeg для одного файла. Каждый шаг — список запасных вариантов."""
    progress = pyqtSignal(int)
    done = pyqtSignal(str, str)  # путь, ошибка

    def __init__(self, steps, part, final, length_ms, parent, temps=()):
        super().__init__(parent)
        self.steps, self.part, self.final, self.temps = steps, part, final, temps
        self.lengths = length_ms if isinstance(length_ms, list) else [length_ms] * len(steps)
        self.step = self.variant = 0
        self.cancelled = False
        self.err = ""
        self.proc = None

    def start(self):
        self.err = ""
        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self.read_progress)
        self.proc.readyReadStandardError.connect(self.read_error)
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.failed_to_start)
        self.proc.start(FFMPEG, ["-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-progress", "pipe:1"]
                        + self.steps[self.step][self.variant])

    def read_progress(self):
        found = re.findall(rb"out_time_us=(\d+)", bytes(self.proc.readAllStandardOutput()))
        if found:
            part = min(1.0, int(found[-1]) / 1000 / max(1, self.lengths[self.step]))
            self.progress.emit(int(100 * (self.step + part) / len(self.steps)))

    def read_error(self):
        self.err = (self.err + bytes(self.proc.readAllStandardError()).decode("utf-8", "replace"))[-1500:]

    def failed_to_start(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.end("Не найден ffmpeg в папке libs.")

    def finished(self, code, _status):
        if self.cancelled:
            return self.end("Отменено")
        if code == 0:
            self.step, self.variant = self.step + 1, 0
            if self.step == len(self.steps):
                return self.end("")
            return self.start()
        self.variant += 1
        if self.variant < len(self.steps[self.step]):
            return self.start()
        self.end(self.err.strip() or f"ffmpeg завершился с кодом {code}")

    def cancel(self):
        self.cancelled = True
        self.proc.kill()

    def end(self, error):
        palette = self.part + ".png"
        try:
            for extra in (palette, *self.temps):
                if os.path.exists(extra):
                    os.remove(extra)
            if error:
                if os.path.exists(self.part):
                    os.remove(self.part)
            else:
                os.replace(self.part, self.final)
        except OSError as e:
            error = error or str(e)
        self.done.emit("" if error else self.final, error)


# панель поверх видео — отдельное окно Windows; соседние виджеты трогать нельзя, иначе пропадает картинка
QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)


class SaveSignals(QObject):
    done = pyqtSignal(str, bool)


class SaveImage(QRunnable):
    def __init__(self, image, path):
        super().__init__()
        self.image, self.path, self.signals = image, path, SaveSignals()

    def run(self):
        ok = self.image.save(self.path)
        self.signals.done.emit(self.path, ok)


class PhoneDialog(QDialog):
    def __init__(self, server, parent):
        super().__init__(parent)
        self.server = server
        self.setWindowTitle("Телефон")
        self.qr = label("", "qr")
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.addr = QComboBox()
        self.link = label("", "muted")
        self.link.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.link.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        left = QVBoxLayout()
        left.setSpacing(12)
        for w in (self.qr, self.link, self.addr):
            left.addWidget(w)

        self.folders = QListWidget()
        self.folders.setFixedHeight(92)
        self.fill_folders(parent.state["shared_folders"])
        self.video = push("Передать открытое видео", self.add_video)
        buttons = QHBoxLayout()
        buttons.addWidget(push("Добавить папку", self.add_folder))
        buttons.addWidget(push("Убрать выбранную", self.remove_folder))
        right = QVBoxLayout()
        right.setSpacing(14)
        right.addWidget(card(
            label("Как подключить", "h2"),
            label("1.  Подключи телефон к тому же Wi-Fi, что и компьютер.\n"
                  "2.  Наведи камеру телефона на код и открой ссылку.\n"
                  "3.  Оставь страницу открытой: новые снимки появятся сами."),
            label("Страница не открывается? Разреши Python в брандмауэре Windows для частных сетей.", "muted", True)))
        right.addWidget(card(
            label("Видео, доступные с телефона", "h2"),
            label("Телефон видит только видео из этих папок и вложенных в них.", "muted", True),
            self.folders, buttons, self.video))
        self.keep = Switch("Работать, когда плеер закрыт")
        self.keep.setChecked(parent.state.get("phone_keep", True))
        self.keep.toggled.connect(self.set_keep)
        self.auto = Switch("Включать вместе с Windows")
        self.auto.setChecked(background.autostart())
        self.auto.toggled.connect(self.set_autostart)
        left.addWidget(card(
            label("Постоянный доступ", "h2"), self.keep, self.auto,
            label("Ссылка не меняется, пока не нажать «Отключить телефон». Компьютер должен быть включён и не спать.",
                  "muted", True)))
        left.addStretch(1)
        right.addStretch(1)
        off = QHBoxLayout()
        off.addStretch(1)
        off.addWidget(push("Отключить телефон", self.stop))
        off.addWidget(push("Готово", self.close, "primary"))
        right.addLayout(off)
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 24, 24, 24)
        row.setSpacing(24)
        row.addLayout(left)
        row.addLayout(right, 1)
        self.addr.currentIndexChanged.connect(self.draw)

    def open(self):
        self.server.start()
        self.addr.blockSignals(True)
        self.addr.clear()
        kinds = QNetworkInterface.InterfaceType
        found = []
        for iface in QNetworkInterface.allInterfaces():
            flags = iface.flags()
            if not flags & QNetworkInterface.InterfaceFlag.IsRunning or flags & QNetworkInterface.InterfaceFlag.IsLoopBack:
                continue
            for entry in iface.addressEntries():
                ip = entry.ip()
                if ip.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
                    continue
                text = ip.toString()
                if text.startswith("169.254."):
                    continue
                virtual = re.search(r"virtual|vethernet|vpn|tap|tun|wsl|vmware|hyper-v", iface.humanReadableName(), re.I)
                rank = (bool(virtual), iface.type() not in (kinds.Wifi, kinds.Ethernet), not text.startswith("192.168."))
                found.append((rank, text, iface.humanReadableName()))
        for _, text, name in sorted(found):
            self.addr.addItem(f"{text}  ({name})", text)
        self.addr.setVisible(len(found) > 1)
        self.addr.blockSignals(False)
        self.video.setEnabled(bool(self.parent().path))
        self.draw()
        self.show()
        self.raise_()
        self.parent().save_state()

    def draw(self):
        ip = self.addr.currentData()
        if not ip:
            self.qr.clear()
            self.link.setText("ПК не подключён к сети.")
            return
        url = self.server.url(ip)
        rows = [bytes(r) for r in segno.make(url, error="m", micro=False).matrix]
        n, quiet = len(rows), 4
        img = QImage(n + 2 * quiet, n + 2 * quiet, QImage.Format.Format_RGB32)
        img.fill(QColor("white"))
        for y, row in enumerate(rows):
            for x, dark in enumerate(row):
                if dark:
                    img.setPixelColor(x + quiet, y + quiet, QColor("black"))
        side = img.width() * 7
        self.qr.setPixmap(QPixmap.fromImage(img.scaled(QSize(side, side))))
        self.link.setText(url)

    def fill_folders(self, folders):
        self.folders.clear()
        self.folders.addItems(folders or ["Папок пока нет. Нажми «Добавить папку»."])
        self.folders.setEnabled(bool(folders))

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Какую папку открыть для телефона", self.parent().state["last_dir"])
        if path:
            self.change_folders(self.parent().state["shared_folders"] + [os.path.abspath(path)])

    def remove_folder(self):
        row = self.folders.currentRow()
        if not self.parent().state["shared_folders"]:
            return
        if row < 0:
            return QMessageBox.information(self, "Телефон", "Сначала нажми на папку в списке.")
        folders = list(self.parent().state["shared_folders"])
        del folders[row]
        self.change_folders(folders)

    def change_folders(self, folders):
        folders = list(dict.fromkeys(folders))
        self.parent().state["shared_folders"] = folders
        self.server.set_folders(folders)
        self.fill_folders(folders)
        self.parent().save_state()

    def add_video(self):
        if self.parent().path:
            self.server.add(self.parent().path)
            self.parent().toast("Файл появится на странице в телефоне")

    def set_keep(self, on):
        self.parent().state["phone_keep"] = on
        self.parent().save_state()

    def set_autostart(self, on):
        try:
            background.set_autostart(on)
        except OSError as e:
            QMessageBox.warning(self, "Телефон", f"Windows не дала изменить автозапуск:\n{e}")
        if on:
            self.keep.setChecked(True)

    def stop(self):
        self.server.stop()
        self.parent().save_state()
        self.parent().update_phone_button()
        self.close()


class ThumbSignals(QObject):
    done = pyqtSignal(str, str)


class LoadThumb(QRunnable):
    def __init__(self, server, path):
        super().__init__()
        self.server, self.path, self.signals = server, path, ThumbSignals()

    def run(self):
        try:
            file = self.server.thumbnail(video_key(self.path), self.path)
        except OSError:
            file = None
        self.signals.done.emit(self.path, file or "")


class SettingsDialog(QDialog):
    def __init__(self, player):
        super().__init__(player)
        self.player = player
        self.setWindowTitle("Настройки")
        self.setMinimumWidth(520)
        self.folder = label("", "muted")
        self.show_folder()
        look = Switch("Эффект стекла")
        look.setChecked(player.glass.on)
        look.toggled.connect(player.set_glass)
        knob = Switch("Роллер клавиатуры управляет видео")
        knob.setChecked(player.state["knob_seek"])
        knob.toggled.connect(player.set_knob)
        step = QGridLayout()
        step.setColumnStretch(3, 1)
        self.steps = {}
        for i, (which, name) in enumerate((("knob_step", "Просто поворот:"), ("knob_shift", "С зажатым Shift:"),
                                           ("knob_ctrl", "С зажатым Ctrl:"))):
            value, unit = player.knob_step(which)
            amount = QSpinBox()
            amount.setRange(1, 999)
            amount.setValue(value)
            amount.setFixedWidth(90)
            units = QComboBox()
            for key, text in (("ms", "миллисекунд"), ("frame", "кадров"), ("s", "секунд"), ("min", "минут")):
                units.addItem(text, key)
            units.setCurrentIndex(units.findData(unit))
            amount.valueChanged.connect(lambda _, w=which: self.change_step(w))
            units.currentIndexChanged.connect(lambda _, w=which: self.change_step(w))
            for col, w in enumerate((label(name), amount, units)):
                step.addWidget(w, i, col)
            self.steps[which] = amount, units
        self.amount, self.unit = self.steps["knob_step"]
        row = QHBoxLayout()
        row.addWidget(push("Изменить папку", self.change))
        row.addWidget(push("Открыть папку", player.open_folder))
        row.addStretch(1)
        end = QHBoxLayout()
        end.addStretch(1)
        end.addWidget(push("Готово", self.accept, "primary"))
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 24, 24, 24)
        box.setSpacing(14)
        box.addWidget(card(label("Куда сохранять снимки, GIF и видео", "h2"), self.folder, row))
        box.addWidget(card(label("Оформление", "h2"), look,
                           label("Сквозь панели просвечивают размытые цвета видео. Выключи, если нужен спокойный тёмный фон.", "muted", True)))
        box.addWidget(card(label("Роллер клавиатуры", "h2"), knob, step,
                           label("Нажатие ставит на паузу, поворот с Ctrl + Shift прыгает по закладкам. Если шаг меньше секунды, видео "
                                 "само встаёт на паузу. Картинка меняется не чаще, чем идут кадры: при 30 кадрах/с это 33 мс. "
                                 "В других программах роллер по-прежнему меняет громкость.", "muted", True)))
        box.addLayout(end)

    def change_step(self, which):
        amount, unit = self.steps[which]
        self.player.set_knob_step(amount.value(), unit.currentData(), which)

    def change(self):
        self.player.choose_folder()
        self.show_folder()

    def show_folder(self):
        path = self.player.folder()
        self.folder.setText(self.fontMetrics().elidedText(path, Qt.TextElideMode.ElideMiddle, 440))
        self.folder.setToolTip(path)


class Player(ViewMixin, BackgroundMixin, QMainWindow, CutMixin):
    ffmpeg, hdr_filter = FFMPEG, HDR_TO_SDR
    play_request = pyqtSignal(str)  # приходит из потока сервера
    remote_request = pyqtSignal(str, int, str)  # пульт: команда, число, путь видео
    download_request = pyqtSignal(str, str)  # ссылка с телефона, качество
    closed = pyqtSignal()
    closing = False
    knob_target = None  # куда перемотал последний щелчок роллера
    scrub_at = None  # место, куда листает роллер; плеер догоняет его, когда роллер остановится
    scrub_help = None  # куда плеер сам перематывает, пока кадры в памяти не готовы
    scrub_shown = 0.0  # какой момент сейчас на экране во время листания
    scrub_dir = 1
    scrub_step = None  # шаг в мс, под который подобраны кадры в памяти; None — шаг роллера
    scrub_play = False  # после листания продолжить воспроизведение
    bridge_from = 0  # откуда идёт воспроизведение, пока картинку дают кадры из памяти
    bridge_paused = None
    own_frame = None  # кадр из памяти, который сейчас на экране вместо кадра плеера
    pushing = False
    seek_wait = None  # плеер ещё не показал кадр после перемотки
    knob_hwnd = None  # нужен до __init__: события Windows приходят уже при создании окна

    def __init__(self):
        super().__init__()
        self.setWindowTitle("LongPlayer")
        self.resize(1280, 800)
        self.setAcceptDrops(True)
        self.state = {"positions": {}, "volume": 80, "folder": "", "last_dir": "", "knob_seek": True, "knob_step": [1, "s"], "subs": {}, "shared_folders": []}
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                self.state.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.path = ""
        self.fps = 25.0
        self.hdr = self.ten_bit = False
        self.codec = ""
        self.resume_at = None
        self.recording = False
        self.export = None
        self.probe = None
        self.pending_seek = None
        self.savers = set()
        self.previewing = False
        self.thumb_jobs = set()
        self.click_timer = QTimer(self, interval=230, singleShot=True)
        self.click_timer.timeout.connect(self.toggle)
        self.server = ShareServer(FFMPEG, self.play_request.emit, self.remote_request.emit, self.download_request.emit)
        self.server.set_folders(self.state["shared_folders"])
        self.play_request.connect(self.open_from_phone)
        self.remote_request.connect(self.remote)
        self.remote_timer = QTimer(self, interval=500)
        self.remote_timer.timeout.connect(self.tell_phone)
        self.remote_timer.start()

        self.video = QVideoWidget()
        self.video.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stage = Stage(self.video)
        self.sub_timer = QTimer(self, interval=80)
        self.sub_timer.timeout.connect(self.show_subs)
        self.audio = QAudioOutput()
        self.media = QMediaPlayer()
        self.media.setAudioOutput(self.audio)
        self.media.setVideoOutput(self.video)

        self.glass = Glass(self)
        self.build_ui()
        self.phone = PhoneDialog(self.server, self)
        self.set_glass(self.state.get("glass", True) is not False)
        self.downloads = Downloads(self, FFMPEG)
        self.download_request.connect(self.downloads.add)

        self.media.positionChanged.connect(self.on_position)
        self.media.durationChanged.connect(self.on_duration)
        self.media.playbackStateChanged.connect(self.on_state)
        self.media.mediaStatusChanged.connect(self.on_status)
        self.media.errorOccurred.connect(lambda _e, text: self.show_error("Не удалось открыть видео:\n" + text))
        self.volume.setValue(int(self.state["volume"]))
        self.audio.mutedChanged.connect(lambda m: self.mute_btn.setIcon(icon("mute" if m else "volume", AMBER if m else MUTED)))
        self.show_start()

        self.seek_timer = QTimer(self, interval=20, singleShot=True)
        self.seek_timer.timeout.connect(self.flush_seek)
        self.scrub = Scrubber(FFMPEG)
        self.hover = HoverPreview(FFMPEG, self.timeline)
        self.bridge_timer = QTimer(self, interval=15)
        self.bridge_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.bridge_timer.timeout.connect(self.bridge_tick)
        self.scrub_timer = QTimer(self, interval=15)
        self.scrub_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.scrub_timer.timeout.connect(self.scrub_tick)
        self.settle_timer = QTimer(self, singleShot=True)
        self.settle_timer.timeout.connect(self.settle_soon)
        self.ready_timer = QTimer(self, interval=120, singleShot=True)
        self.ready_timer.timeout.connect(self.prepare_scrub)
        self.free_timer = QTimer(self, interval=8000, singleShot=True)
        self.free_timer.timeout.connect(self.scrub.clear)
        self.bridge_wait = QElapsedTimer()
        self.on_exact = []
        self.video.videoSink().videoFrameChanged.connect(self.on_frame)
        self.save_timer = QTimer(self, interval=5000)
        self.save_timer.timeout.connect(self.save_state)
        self.save_timer.start()
        self.toast_timer = QTimer(self, singleShot=True)
        self.toast_timer.timeout.connect(lambda: self.notice(""))
        self.idle = QElapsedTimer()
        self.idle.start()
        self.cursor_pos = QCursor.pos()
        self.idle_timer = QTimer(self, interval=200)
        self.idle_timer.timeout.connect(self.check_idle)

    # ---------- интерфейс ----------
    def build_ui(self):
        self.setMinimumSize(1000, 600)
        self.timeline = Timeline()
        self.timeline.seek.connect(self.on_timeline)
        self.time = label("0:00:00")
        self.total = label("0:00:00", "muted")

        # строка сообщений: постоянной высоты, чтобы видео не прыгало
        self.title = label()
        self.message = label()
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        self.export_label = label("Сохраняю фрагмент…")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(130)
        self.cancel = push("Отмена", lambda: self.export and self.export.cancel())
        self.cancel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        status = GlassBar(self.glass, "top")
        status.setFixedHeight(46)
        row = QHBoxLayout(status)
        row.setContentsMargins(10, 0, 12, 0)
        row.setSpacing(10)
        self.home_btn = push("Главная", self.go_home, tip="Закрыть видео и вернуться на главный экран (Backspace)")
        self.home_btn.setIcon(icon("left", size=12))
        self.home_btn.setIconSize(QSize(12, 12))
        self.home_btn.setStyleSheet("padding: 5px 14px 5px 9px; border-radius: 14px")
        self.home_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(self.home_btn)
        row.addWidget(self.title)
        row.addWidget(self.message)
        row.addLayout(self.actions)
        row.addStretch(1)
        for w in (self.export_label, self.progress, self.cancel):
            row.addWidget(w)
        self.show_export(False)

        line = QHBoxLayout()
        line.setSpacing(6)
        line.addWidget(self.time)
        line.addWidget(self.timeline, 1)
        line.addWidget(self.total)

        # слева — файл и звук
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(84)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume.setToolTip("Громкость (↑ ↓)")
        self.volume.valueChanged.connect(self.set_volume)
        self.open_btn = tool("open", "Открыть другое видео (Ctrl+O)", self.open_menu, "Открыть", "act")
        self.mute_btn = tool("volume", "Выключить звук (M)", self.toggle_mute)
        self.mute_btn.setIcon(icon("volume", MUTED))
        left = QHBoxLayout()
        left.setSpacing(4)
        for w in (self.open_btn, self.mute_btn, self.volume):
            left.addWidget(w)

        # в центре — просмотр
        self.play = tool("playfill", "Пауза (Пробел)", self.toggle, name="play", size=26)
        self.play.setFixedSize(48, 48)
        middle = QHBoxLayout()
        middle.setSpacing(6)
        for w in (tool("back", "Кадр назад ( , )", lambda: self.step(-1)),
                  tool("minus5", "Назад на 5 секунд (←)", lambda: self.skip(-5), size=26), self.play,
                  tool("plus5", "Вперёд на 5 секунд (→)", lambda: self.skip(5), size=26),
                  tool("next", "Кадр вперёд ( . )", lambda: self.step(1))):
            middle.addWidget(w)

        # справа — что сделать с моментом
        self.rec = tool("record", "Записать момент: нажми в начале и ещё раз в конце (R)", self.record, "Записать", "act")
        self.rec.setIcon(icon("record", RED))
        self.clip_btn = tool("cut", "Вырезать фрагмент в видео или GIF (X)", self.toggle_clip, "Вырезать", "act")
        self.phone_btn = tool("phone", "Смотреть и скачивать на телефоне (P)", self.open_phone, "Телефон", "act")
        self.speed = tool("play", "Скорость", self.speed_menu)
        self.speed.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.speed.setText("1x")
        self.more = tool("more", "Ещё: звук, субтитры, настройки", self.more_menu)
        self.full_btn = tool("full", "На весь экран (F)", self.fullscreen)
        right = QHBoxLayout()
        right.setSpacing(2)
        for w in (tool("camera", "Сохранить этот кадр картинкой (S)", self.screenshot, "Скриншот", "act"),
                  self.rec, self.clip_btn, self.phone_btn, self.speed, self.more, self.full_btn):
            right.addWidget(w)
        controls = QHBoxLayout()
        for part, side in ((left, -1), (middle, 0), (right, 1)):
            place = QHBoxLayout()
            if side > 0:
                place.addStretch(1)
            place.addWidget(group(part))
            if side < 0:
                place.addStretch(1)
            controls.addLayout(place, abs(side))

        self.marks = Marks(self, FFMPEG)
        self.scenes = Scenes(self, FFMPEG)
        right.insertWidget(right.indexOf(self.phone_btn), self.marks.button)
        self.build_clip()
        self.bar = GlassBar(self.glass, "bottom")
        box = QVBoxLayout(self.bar)
        box.setContentsMargins(14, 10, 14, 12)
        box.setSpacing(6)
        box.addWidget(self.clip)
        # верхняя полоса: выход на главный экран, название, сообщения; видна вместе с нижней
        self.top = status
        self.bar.installEventFilter(self)
        box.addLayout(line)
        box.addLayout(controls)

        self.start = StartPage(self.open_dialog, self.open_phone, self.clear_recent, os.path.join(APP_DIR, "LongPlayer.ico"),
                               lambda: self.downloads.open(), self.download_links, lambda: SettingsDialog(self).exec())
        self.start.chosen.connect(self.open)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.start)
        self.pages.addWidget(self.stage)
        root = QWidget()
        self.root_box = QVBoxLayout(root)
        self.root_box.setContentsMargins(0, 0, 0, 0)
        self.root_box.setSpacing(0)
        view = QHBoxLayout()
        view.setSpacing(0)
        view.addWidget(self.pages, 1)
        view.addWidget(self.marks.panel)
        self.root_box.addWidget(self.top)
        self.root_box.addLayout(view, 1)
        self.root_box.addWidget(self.bar)
        self.setCentralWidget(root)

        keys = {
            "Space": self.toggle, "S": self.screenshot, "R": self.record, "P": self.open_phone, "X": self.toggle_clip,
            "I": lambda: self.mark("a"), "O": lambda: self.mark("b"), "G": lambda: self.save_gif(640, 15),
            "Z": self.reset_zoom, "W": self.toggle_mini,
            "F": self.fullscreen, "F11": self.fullscreen, "Esc": self.escape, "Ctrl+O": self.open_dialog, "Backspace": self.go_home,
            "B": self.marks.add, "L": self.marks.toggle,
            "PgDown": lambda: self.next_mark(1), "PgUp": lambda: self.next_mark(-1),
            "N": lambda: self.next_scene(1), "Shift+N": lambda: self.next_scene(-1),
            "T": self.jump_dialog, "M": self.toggle_mute, "Ctrl+C": self.copy_frame, "Ctrl+V": lambda: self.downloads.paste(), "F1": self.show_keys,
            ",": lambda: self.step(-1), ".": lambda: self.step(1),
            "Left": lambda: self.skip(-5), "Right": lambda: self.skip(5),
            "Shift+Left": lambda: self.skip(-60), "Shift+Right": lambda: self.skip(60),
            "Ctrl+Left": lambda: self.skip(-600), "Ctrl+Right": lambda: self.skip(600),
            "Up": lambda: self.volume.setValue(self.volume.value() + 5),
            "Down": lambda: self.volume.setValue(self.volume.value() - 5),
        }
        # буквенные клавиши работают и в русской раскладке
        ru = {"S": "Ы", "R": "К", "P": "З", "I": "Ш", "O": "Щ", "G": "П", "F": "А", "T": "Е", "M": "Ь", "X": "Ч", "Z": "Я", "W": "Ц",
              "B": "И", "L": "Д", "N": "Т", "Shift+N": "Shift+Т",
              ",": "Б", ".": "Ю", "Ctrl+O": "Ctrl+Щ", "Ctrl+C": "Ctrl+С", "Ctrl+V": "Ctrl+М"}
        for key, slot in keys.items():
            act = QAction(self)
            act.setShortcuts([key] + ([ru[key]] if key in ru else []))
            act.setAutoRepeat(key in (",", ".", "Left", "Right", "Shift+Left", "Shift+Right", "Up", "Down"))
            act.triggered.connect(lambda _checked=False, s=slot: s())
            self.addAction(act)

    def build_clip(self):
        self.clip = QFrame()
        self.clip.setObjectName("clip")
        self.strip = ClipStrip(self.timeline)
        self.strip.changed.connect(self.on_clip)
        self.clip_info = label("", "muted")
        self.cut_buttons()
        self.gif_btn = push("Сохранить GIF", self.gif_menu, tip="Выбрать размер GIF (G — обычный)")
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(label("Вырезать фрагмент", "title"))
        head.addWidget(self.clip_info)
        head.addStretch(1)
        head.addWidget(self.crop_btn)
        head.addWidget(self.slow_btn)
        head.addWidget(tool("close", "Закрыть (Esc)", lambda: self.set_clip(False), size=14))
        strip = QHBoxLayout()
        strip.setSpacing(10)
        strip.addWidget(push("Начать здесь", lambda: self.mark("a"), tip="Начало фрагмента — текущий кадр (I)"), 0, Qt.AlignmentFlag.AlignBottom)
        strip.addWidget(self.strip, 1)
        strip.addWidget(push("Закончить здесь", lambda: self.mark("b"), tip="Конец фрагмента — текущий кадр (O)"), 0, Qt.AlignmentFlag.AlignBottom)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addWidget(push("Просмотреть фрагмент", self.preview))
        foot.addWidget(self.add_btn)
        foot.addWidget(self.parts_btn)
        foot.addStretch(1)
        self.copy_btn = push("Быстро, без потерь", self.save_copy, tip="Не меняет качество и сохраняет сразу, но начало может быть на пару секунд раньше")
        foot.addWidget(self.copy_btn)
        foot.addWidget(self.gif_btn)
        foot.addWidget(push("Сохранить видео", self.save_clip, "primary", "MP4 точно по отметкам"))
        box = QVBoxLayout(self.clip)
        box.setContentsMargins(14, 8, 14, 12)
        box.setSpacing(8)
        for part in (head, strip, foot):
            box.addLayout(part)
        for b in self.clip.findChildren(QWidget):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clip.hide()

    # ---------- стартовый экран ----------
    def show_start(self):
        self.bar.hide()
        self.pages.setCurrentWidget(self.start)
        self.start.setFocus()
        def resume(path):
            at = self.state["positions"].get(path, 0)
            return at if at > 10_000 else 0  # с первых секунд плеер начинает сначала

        items = [(r["path"], resume(r["path"]), r.get("length", 0))
                 for r in self.recent() if os.path.isfile(r["path"])][:9]
        self.start.show_recent(items)
        for path, _, _ in items:
            job = LoadThumb(self.server, path)
            job.setAutoDelete(False)
            self.thumb_jobs.add(job)
            job.signals.done.connect(self.start.set_thumb, Qt.ConnectionType.QueuedConnection)
            job.signals.done.connect(lambda *_, j=job: self.thumb_jobs.discard(j), Qt.ConnectionType.QueuedConnection)
            QThreadPool.globalInstance().start(job)

    def set_glass(self, on):
        self.state["glass"] = self.server.glass = on
        QApplication.instance().setStyleSheet(make_style(on))
        self.start.set_glass(on)
        self.glass.set(on)

    def download_links(self, text):
        """Ссылка из строки на главном экране. Плохая ссылка остаётся в строке, чтобы её можно было поправить."""
        if not text.strip():
            return self.downloads.open()
        if not find_links(text):
            return self.start.hint.setText("Это не похоже на ссылку. Скопируй её целиком, она начинается с https://")
        self.downloads.edit.setText(text)
        self.downloads.open()
        self.downloads.submit()
        return True

    def go_home(self):
        """Из видео на главный экран. Место просмотра запоминается."""
        if not self.path:
            return
        self.save_state()
        if self.recording:
            self.finish_recording(self.position())
        self.leave_fullscreen()
        self.leave_mini()
        self.unload()
        self.save_state()

    def recent(self):
        if "recent" not in self.state:
            self.state["recent"] = [{"path": p, "length": 0} for p in reversed(self.state["positions"])][:12]
        return self.state["recent"]

    def remember(self, path, length=0):
        old = next((r for r in self.recent() if r["path"] == path), {"path": path, "length": 0})
        old["length"] = length or old["length"]
        self.state["recent"] = ([old] + [r for r in self.recent() if r["path"] != path])[:12]

    def clear_recent(self):
        self.state["recent"] = []
        self.save_state()
        self.start.show_recent([])

    # ---------- сообщения и меню ----------
    def notice(self, text, actions=(), color=AMBER):
        while self.actions.count():
            old = self.actions.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.message.setText(text)
        self.message.setStyleSheet(f"color:{color}")
        self.message.setVisible(bool(text))
        self.title.setVisible(not text)
        for name, slot in actions:
            b = push(name, slot)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.actions.addWidget(b)

    def toast(self, text, ms=5000, actions=(), color=AMBER):
        if self.pages.currentWidget() is self.start:
            return self.start.hint.setText(text)
        self.notice(text, actions, color)
        self.toast_timer.start(ms)
        self.idle.restart()
        self.show_bar()

    def show_export(self, on):
        for w in (self.export_label, self.progress, self.cancel):
            w.setVisible(on)

    def show_error(self, text):
        QMessageBox.warning(self, "LongPlayer", text)

    def popup(self, menu, button):
        menu.exec(button.mapToGlobal(QPoint(0, -menu.sizeHint().height())))

    def open_menu(self):
        menu = Menu(self)
        menu.addAction("Выбрать файл…", self.open_dialog)
        menu.addAction("Скачать по ссылке…", self.downloads.open)
        others = [r["path"] for r in self.recent() if r["path"] != self.path and os.path.isfile(r["path"])][:8]
        if others:
            menu.addSeparator()
            for path in others:
                name = self.fontMetrics().elidedText(os.path.basename(path), Qt.TextElideMode.ElideMiddle, 420)
                menu.addAction(name.replace("&", "&&"), lambda p=path: self.open(p))
        self.popup(menu, self.open_btn)

    def speed_menu(self):
        menu = Menu(self)
        for r in (0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3):
            act = menu.addAction(f"{r:g}x" + ("  (обычная)" if r == 1 else ""),
                                 lambda r=r: (self.media.setPlaybackRate(r), self.speed.setText(f"{r:g}x")))
            act.setCheckable(True)
            act.setChecked(r == self.media.playbackRate())
        self.popup(menu, self.speed)

    def gif_menu(self):
        menu = Menu(self)
        for name, width, fps in (("Маленький, для чата", 480, 12), ("Обычный", 640, 15), ("Большой", 960, 20),
                                 ("Максимальный, тяжёлый файл", 1280, 25)):
            menu.addAction(f"{name} — {width}px", lambda w=width, f=fps: self.save_gif(w, f))
        self.popup(menu, self.gif_btn)

    def more_menu(self):
        menu = Menu(self)
        menu.addAction("Перейти ко времени…", self.jump_dialog)
        menu.addAction("Скопировать кадр", self.copy_frame)
        menu.addAction("Следующая сцена", lambda: self.next_scene(1))
        menu.addAction("Предыдущая сцена", lambda: self.next_scene(-1))
        menu.addAction("Обрезать кадр…", self.open_crop)
        menu.addAction("Серия кадров…", self.open_series)
        for title, tracks, active, setter in (
                ("Звуковая дорожка", self.media.audioTracks(), self.media.activeAudioTrack(), self.media.setActiveAudioTrack),
                ("Субтитры", self.media.subtitleTracks(), self.media.activeSubtitleTrack(), self.media.setActiveSubtitleTrack)):
            sub = menu.addMenu(title if tracks else f"{title}: нет в этом видео")
            sub.setEnabled(bool(tracks))
            names = ([(-1, "Выключить")] if title == "Субтитры" else []) + [
                (i, " ".join(filter(None, (f"{i + 1}.", t.stringValue(QMediaMetaData.Key.Language),
                                          t.stringValue(QMediaMetaData.Key.Title))))) for i, t in enumerate(tracks)]
            for i, name in names:
                act = sub.addAction(name, lambda i=i, s=setter, t=title: self.pick_track(t, s, i))
                act.setCheckable(True)
                act.setChecked(i == active)
            if title == "Субтитры":
                sub.setTitle(title)
                sub.setEnabled(True)
                sub.addSeparator()
                sub.addAction("Открыть файл .srt…", self.choose_subs)
                if self.subs:
                    act = sub.addAction(os.path.basename(self.sub_path).replace("&", "&&"), self.subs_off)
                    act.setCheckable(True)
                    act.setChecked(True)
        menu.addAction("Обычное окно" if self.mini else "Мини-окно поверх других программ", self.toggle_mini)
        now = self.knob_step()
        knob = menu.addMenu(f"Шаг роллера: {now[0]} {KNOB_UNITS[now[1]]}")
        for value, unit in KNOB_PRESETS:
            act = knob.addAction(f"{value} {KNOB_UNITS[unit]}", lambda v=value, u=unit: (
                self.set_knob_step(v, u), self.toast(f"Шаг роллера: {v} {KNOB_UNITS[u]}")))
            act.setCheckable(True)
            act.setChecked((value, unit) == now)
        knob.addSeparator()
        knob.addAction("Своё значение…", lambda: SettingsDialog(self).exec())
        menu.addSeparator()
        menu.addAction("Скачать по ссылке…", self.downloads.open)
        menu.addAction("Папка с сохранённым", self.open_folder)
        menu.addAction("Горячие клавиши", self.show_keys)
        act = menu.addAction("Эффект стекла", lambda: self.set_glass(not self.glass.on))
        act.setCheckable(True)
        act.setChecked(self.glass.on)
        menu.addAction("Настройки", lambda: SettingsDialog(self).exec())
        if self.keep_phone():
            menu.addAction("Выйти и закрыть доступ телефону", self.quit)
        self.popup(menu, self.more)

    def pick_track(self, title, setter, i):
        if title == "Субтитры" and self.subs:
            self.subs_off()
        setter(i)

    def show_keys(self):
        KeysDialog(self).exec()

    # ---------- воспроизведение ----------
    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть видео", self.state["last_dir"], VIDEO_FILTER)
        if path:
            self.open(path)

    def open(self, path):
        self.save_state()
        self.path = os.path.abspath(path)
        self.phone.video.setEnabled(True)
        self.previewing = False
        self.set_clip(False)
        self.reset_cut()
        self.pages.setCurrentWidget(self.stage)
        self.bar.setVisible(not self.mini)
        self.reset_zoom()
        self.title.setText(self.title.fontMetrics().elidedText(os.path.basename(self.path), Qt.TextElideMode.ElideMiddle, 560))
        self.remember(self.path)
        self.state["last_dir"] = os.path.dirname(self.path)
        self.recording = False
        self.update_rec()
        self.pending_seek = self.scrub_at = self.own_frame = self.seek_wait = None
        self.scrub_play = False
        self.on_exact = []
        for t in (self.scrub_timer, self.settle_timer, self.ready_timer, self.bridge_timer):
            t.stop()
        self.scrub.clear()
        self.timeline.a = self.timeline.b = None
        self.notice("")
        self.fps, self.hdr, self.ten_bit, self.codec = 25.0, False, False, ""
        self.untagged_hd = False
        self.resume_at = self.state["positions"].get(self.path)
        self.setWindowTitle(f"{os.path.basename(self.path)} — LongPlayer")
        self.hover.set_source(self.path)
        self.marks.load()
        self.scenes.reset()
        self.start_probe()
        self.find_subs()
        self.media.setSource(QUrl.fromLocalFile(self.path))
        self.media.play()

    def start_probe(self):
        """Читает из файла частоту кадров, кодек и признак HDR."""
        proc = self.probe = QProcess(self)
        path = self.path

        def finished(*_):
            text = bytes(proc.readAllStandardError()).decode("utf-8", "replace")
            proc.deleteLater()
            if path != self.path:
                return
            line = next((x for x in text.splitlines() if "Video:" in x and "attached pic" not in x), "")
            m = re.search(r"([\d.]+) fps", line)
            if m and float(m[1]) > 0:
                self.fps = float(m[1])
            m = re.search(r"Video: (\w+)", line)
            self.codec = m[1] if m else ""
            self.ten_bit = bool(re.search(r"p(010|10|12)(le|be)?\b|\w+p1[02]le", line))
            self.hdr = "smpte2084" in line or "arib-std-b67" in line
            self.hover.set_source(path, self.hdr)
            size = re.search(r", \d+x(\d+)", line)
            # HD без цветовой метки: ffmpeg иначе примет его за старый SD и сдвинет цвета
            self.untagged_hd = bool(size) and int(size[1]) >= 720 and not re.search(r"bt\d|smpte", line)
            QTimer.singleShot(2500, lambda: self.check_picture(path))

        proc.finished.connect(finished)
        proc.start(FFMPEG, ["-hide_banner", "-nostdin", "-i", path])

    def check_picture(self, path):
        if path == self.path and self.codec == "av1" and not self.video.videoSink().videoFrame().isValid():
            self.media.pause()
            self.show_error("Это видео в формате AV1. Видеокарта этого ПК не умеет его декодировать, поэтому картинки нет.\n\n"
                            "Скачай то же видео в H.264, HEVC или VP9: 4K в них работает.")

    def on_status(self, status):
        S = QMediaPlayer.MediaStatus
        if status in (S.LoadedMedia, S.BufferedMedia) and self.resume_at:
            at, self.resume_at = self.resume_at, None
            if 10_000 < at < self.media.duration() - 10_000:
                self.media.setPosition(at)
                self.toast(f"Продолжаем с {fmt(at)}")
        elif status == S.EndOfMedia:
            self.state["positions"].pop(self.path, None)
            if self.recording:
                self.finish_recording(self.media.duration())

    def on_state(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState or self.scrub_play
        if playing:
            self.ready_timer.stop()
            self.free_timer.start()
            if self.own_frame is not None and self.scrub_at is None and self.media.isPlaying() and self.loose():
                self.bridge_wait.start()
                self.bridge_timer.start()
        else:
            if self.bridge_timer.isActive() and self.scrub_at is None and self.bridge_paused is not None:
                self.seek(self.bridge_paused)
            self.bridge_paused = None
            self.free_timer.stop()
            self.ready_timer.start()
        self.play.setIcon(icon("pausefill" if playing else "playfill", "#ffffff", 26))
        self.play.setToolTip("Пауза (Пробел)" if playing else "Смотреть (Пробел)")

    def on_duration(self, ms):
        self.timeline.duration = ms
        self.total.setText(fmt(ms))
        if ms > 0 and self.path:
            self.remember(self.path, ms)
        self.timeline.update()

    def on_position(self, ms):
        if self.scrub_at is not None:
            ms = self.scrub_at
        elif self.bridging():
            ms = self.position()
        self.show_subs()
        if not self.timeline.dragging:
            self.timeline.position = ms
        self.timeline.update()
        self.time.setText(fmt(self.timeline.position, (self.scrub_step or self.knob_ms()) < 1000))
        if self.clip.isVisible():
            self.strip.update()
        if self.recording:
            self.rec.setText("Стоп " + fmt(ms - self.timeline.a)[2:])
        if self.previewing and self.timeline.b is not None and ms >= self.timeline.b:
            self.previewing = False
            self.media.pause()

    def on_timeline(self, ms, released):
        self.previewing = False
        self.timeline.position = ms
        self.pending_seek = ms
        if released:
            self.seek_wait = None
            self.flush_seek()
        elif not self.seek_timer.isActive():
            self.seek_timer.start()
        self.on_position(self.media.position())

    def position(self):
        """Место с учётом перемотки, которую плеер ещё не выполнил."""
        for ms in (self.pending_seek, self.scrub_at):
            if ms is not None:
                return ms
        if self.bridging():  # сам плеер в это время сообщает место следующего опорного кадра
            return int(self.bridge_from + self.bridge_wait.elapsed() * self.media.playbackRate())
        return self.media.position()

    def seek_idle(self):
        return self.seek_wait is None or self.seek_wait.elapsed() > 1200

    def flush_seek(self):
        if self.pending_seek is None:
            return
        if not self.seek_idle():
            return self.seek_timer.start()  # новая перемотка сбросила бы кадр, который почти готов
        ms, self.pending_seek = self.pending_seek, None
        knob = self.knob_target
        self.go(ms)
        self.knob_target = knob if knob == ms else None

    def go(self, ms):
        self.knob_target = self.pending_seek = None
        if self.path:
            self.seek(ms)

    def seek(self, ms):
        self.scrub_timer.stop()
        self.settle_timer.stop()
        there = ms == self.scrub_help and self.own_frame is None  # плеер уже перемотан именно сюда
        self.scrub_at = self.scrub_help = None
        self.show_subs(ms)
        if not there:
            self.seek_wait = QElapsedTimer()
            self.seek_wait.start()
            self.media.setPosition(int(max(0, min(ms, self.media.duration() - 1))))
            if self.loose():
                self.bridge_from = ms
                self.bridge_wait.start()
                self.bridge_timer.start()
        if self.scrub_play:
            self.scrub_play = False
            self.media.play()
        elif not self.media.isPlaying():
            self.ready_timer.start()

    # ---------- плавное листание ----------
    def loose(self):
        return self.path.lower().endswith(LOOSE)

    def off_place(self, frame):
        late = self.position() - frame.startTime() / 1000
        if self.loose() and not self.media.isPlaying():
            return not -1 <= late <= 1200 / self.fps
        return abs(late) > 2000 / self.fps + (300 if self.media.isPlaying() else 50)

    def bridging(self):
        return self.bridge_timer.isActive() and self.media.isPlaying()

    def bridge_tick(self):
        """В .ts плеер после перемотки показывает картинку только со следующего опорного кадра. До него — кадры из памяти."""
        if self.scrub_at is not None or self.bridge_wait.elapsed() > 30_000:
            return self.stop_bridge()
        if self.bridge_wait.elapsed() < 120 and self.own_frame is None:
            return
        step, self.scrub_step = self.scrub_step, 1000 / self.fps
        ready = self.can_scrub()
        self.scrub_step = step
        if not ready:
            return
        at = self.position()
        if self.media.isPlaying():
            self.on_position(at)
            self.bridge_paused = at
            self.free_timer.start()
            frame = self.scrub.play(at)
        else:
            self.scrub.want(at, self.scrub_dir, self.media.duration())
            frame = self.scrub.find(at)
        if frame is None:
            return
        if self.own_frame != frame[0]:
            picture = self.scrub.picture(frame)
            if picture:
                self.own_frame, self.own_picture = frame[0], picture
                self.push_own()
        if not self.media.isPlaying():
            self.stop_bridge()
            self.seek_wait = None  # на часть перемоток в .ts плеер вообще не отвечает кадром
            self.ready_timer.start()
            waiting, self.on_exact = self.on_exact, []
            for slot in waiting:
                slot()

    def stop_bridge(self):
        self.bridge_paused = None
        self.bridge_timer.stop()
        self.scrub.stop_stream()

    def can_scrub(self):
        """Готовит память для листания. Большие шаги идут обычной перемоткой."""
        frame, step = self.video.videoSink().videoFrame(), self.scrub_step or self.knob_ms()
        if not self.path or not self.codec or not frame.isValid() or self.media.duration() <= 0:
            return False
        if self.own_frame is not None:
            frame = self.last_real
        width = round(self.video.width() * self.video.devicePixelRatioF())
        return self.scrub.setup(self.path, frame, self.fps, step, width, self.hdr)

    def prepare_scrub(self):
        if not self.seek_idle() or self.bridge_timer.isActive():
            return self.ready_timer.start()  # не мешаем плееру показать кадр
        if self.state["knob_seek"] and self.scrub_at is None and not self.media.isPlaying() and self.can_scrub():
            self.scrub.want(self.position(), self.scrub_dir, self.media.duration())
            if any(not c.done for c in self.scrub.chunks.values()):
                self.ready_timer.start()
            else:  # потом запас в обратную сторону
                self.scrub.want(self.position(), -self.scrub_dir, self.media.duration())

    def scrub_to(self, ms, direction):
        if self.scrub_at is None:
            self.scrub_shown = float(self.position())
        self.pending_seek = None
        self.scrub_at, self.scrub_dir = ms, direction
        if self.media.isPlaying():
            self.scrub_play = (self.scrub_step or self.knob_ms()) >= 1000
            self.media.pause()
        self.free_timer.stop()
        self.ready_timer.stop()
        self.on_position(ms)
        self.settle_timer.start(400 if self.scrub_play else 250)
        self.scrub_timer.start()
        self.scrub_tick()

    def scrub_tick(self):
        if self.scrub_at is None:
            return self.scrub_timer.stop()
        self.scrub.want(self.scrub_at, self.scrub_dir, self.media.duration())
        left = self.scrub_at - self.scrub_shown
        near = self.scrub.grab or abs(left) <= 1.6 * max(1000 / self.fps, self.scrub.key[3])
        at = self.scrub_at if near else self.scrub_shown + left * 0.3
        frame = self.scrub.find(at)
        if frame is None and not near:  # кадров на пути ещё нет, но нужный уже может быть готов
            at = self.scrub_at
            frame = self.scrub.find(at)
        if frame is None:
            length = 1000 / self.fps * (1 if self.scrub_dir > 0 else 0)
            frame = self.scrub.nearest(self.scrub_shown + length, self.scrub_at, at)
            if frame is None:
                if self.own_frame is None and self.scrub_help != self.scrub_at and self.seek_idle():
                    self.scrub_help = self.scrub_at
                    self.seek_wait = QElapsedTimer()
                    self.seek_wait.start()
                    self.media.setPosition(self.scrub_at)
                return
            at = frame[0] + 0.5
        if self.scrub.grab:
            seen = self.video.videoSink().videoFrame().startTime() / 1000
            if (frame[0] - seen) * self.scrub_dir <= 0:
                return  # опорный кадр позади уже показанного: картинка прыгнула бы в обратную сторону
        self.scrub_shown = at
        if self.own_frame != frame[0]:
            picture = self.scrub.picture(frame)
            if picture:
                self.own_frame, self.own_picture = frame[0], picture
                self.push_own()

    def push_own(self):
        self.pushing = True
        self.video.videoSink().setVideoFrame(self.own_picture)
        self.pushing = False

    def settle_soon(self):
        if self.seek_idle():
            self.settle()
        else:
            self.settle_timer.start(30)  # новая перемотка сбросила бы ту, что уже идёт

    def settle(self):
        """Роллер остановился: плеер сам встаёт на это место и показывает кадр в полном качестве."""
        if self.scrub_at is not None:
            self.seek(self.scrub_at)

    def on_frame(self, frame):
        if self.pushing or not frame.isValid():
            return
        if self.scrub_at is not None and self.own_frame is not None:
            self.seek_wait = None
            return self.push_own()  # запоздавший кадр плеера не должен мелькать
        if self.own_frame is not None and (not self.media.isPlaying() or self.bridge_timer.isActive()) and self.off_place(frame):
            self.push_own()  # в .ts плеер попадает мимо нужного места, а кадр из памяти верный
        else:
            self.last_real, self.own_frame = frame, None
            if not self.off_place(frame):
                self.stop_bridge()
        self.seek_wait = None
        waiting, self.on_exact = self.on_exact, []
        for slot in waiting:
            slot()

    def when_exact(self, slot):
        """Выполняет slot, когда на экране настоящий кадр видео, а не уменьшенная копия."""
        self.settle()
        if self.pending_seek is None and (self.own_frame is None or self.seek_wait is None or (
                self.loose() and abs(self.own_frame - self.position()) < 2000 / self.fps)):
            return slot()
        self.on_exact.append(slot)
        path = self.path

        def late():
            if slot in self.on_exact and path == self.path:
                self.on_exact.remove(slot)
                self.toast("Кадр ещё не готов, попробуй ещё раз")
        QTimer.singleShot(5000, late)

    def toggle(self):
        if not self.path:
            return self.open_dialog()
        self.previewing = False
        if self.scrub_play:
            self.scrub_play = False
            self.settle()
            self.on_state(self.media.playbackState())
        elif self.media.isPlaying():
            self.media.pause()
        else:
            self.settle()
            self.media.play()

    def skip(self, seconds):
        self.previewing = False
        if self.path:
            self.seek_soon(self.position() + seconds * 1000)

    def seek_soon(self, ms):
        self.settle()
        self.pending_seek = int(max(0, min(ms, self.media.duration() - 1)))
        self.on_position(self.pending_seek)
        if not self.seek_timer.isActive():
            self.flush_seek()

    def step(self, direction):
        if self.path:
            self.scrub_play = False
            self.media.pause()
            self.scrub_step = 1000 / self.fps
            self.turn(direction, 1, "frame")

    # ---------- роллер ----------
    def update_knob(self):
        """Забирает роллер себе, только пока окно плеера активно."""
        want = not self.closing and self.isActiveWindow() and self.isVisible() and not self.isMinimized() and self.state["knob_seek"]
        if want and self.knob_hwnd is None:
            hwnd = int(self.winId())
            taken = {n: user32.RegisterHotKey(hwnd, n, mod if KNOB_KEYS[key] else MOD_NOREPEAT, key)
                     for n, (key, mod) in KNOB_HOTKEYS.items()}
            # без сочетаний с Shift и Ctrl обойтись можно, без самого роллера нет
            if all(taken[key] for key in KNOB_KEYS):
                self.knob_hwnd = hwnd
            else:
                for n in KNOB_HOTKEYS:
                    user32.UnregisterHotKey(hwnd, n)
                self.toast("Роллер занят другой программой")
        elif not want and self.knob_hwnd is not None:
            for n in KNOB_HOTKEYS:
                user32.UnregisterHotKey(self.knob_hwnd, n)
            self.knob_hwnd = None

    def set_knob(self, on):
        self.state["knob_seek"] = on
        self.update_knob()
        self.save_state()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.Type.ActivationChange, QEvent.Type.WindowStateChange):
            # при сворачивании Qt обновляет состояние окна чуть позже события
            self.update_knob()
            QTimer.singleShot(100, self.update_knob)

    def nativeEvent(self, kind, message):
        if self.knob_hwnd is not None and kind == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in KNOB_HOTKEYS:
                key, mod = KNOB_HOTKEYS[msg.wParam]
                direction = KNOB_KEYS[key]
                if mod == MOD_CTRL | MOD_SHIFT:
                    QTimer.singleShot(0, lambda: self.next_mark(direction))
                elif direction:
                    self.nudge(direction, KNOB_MODS.get(mod, "knob_step"))
                else:
                    QTimer.singleShot(0, self.toggle)
                return True, 0
        return False, 0

    def knob_step(self, which="knob_step"):
        """Шаг роллера: (число, единица). Испорченная настройка — снова 1 секунда."""
        try:
            value, unit = self.state[which]
            if unit in KNOB_UNITS and 1 <= int(value) <= 999:
                return int(value), unit
        except (KeyError, TypeError, ValueError):
            pass
        return KNOB_DEFAULTS[which]

    def knob_ms(self, which="knob_step"):
        value, unit = self.knob_step(which)
        return value * {"ms": 1, "frame": 1000 / self.fps, "s": 1000, "min": 60_000}[unit]

    def set_knob_step(self, value, unit, which="knob_step"):
        self.state[which] = [value, unit]
        self.knob_target = self.scrub_step = None
        self.save_state()
        self.on_position(self.position())
        self.ready_timer.start()

    def nudge(self, direction, which="knob_step"):
        """Перемотка, при которой быстрые щелчки складываются, а не теряются."""
        if not self.path:
            return
        self.previewing = False
        value, unit = self.knob_step(which)
        self.scrub_step = self.knob_ms(which)
        if self.scrub_step < 1000:
            self.scrub_play = False
            self.media.pause()
        self.turn(direction, value, unit)

    def turn(self, direction, value, unit):
        base = self.position()
        if unit == "frame":
            # целимся в середину кадра, чтобы ошибки округления не копились
            length = 1000 / self.fps
            shown = self.video.videoSink().videoFrame()
            if self.pending_seek is None and base != self.knob_target and shown.isValid() \
                    and abs(shown.startTime() / 1000 - base) < 2 * length + 50:
                base = shown.startTime() / 1000 + length / 2  # первый щелчок считаем от видимого кадра
            target = (int(base / length + 0.02) + direction * value + 0.5) * length
        else:
            target = base + direction * self.scrub_step
        target = int(max(0, min(target, self.media.duration() - 1)))
        if self.can_scrub():
            self.scrub_to(target, direction)
        else:
            self.seek_soon(target)
        self.knob_target = target

    def next_mark(self, direction):
        return self.marks.next(direction)

    def next_scene(self, direction):
        self.scenes.next(direction)

    def jump_dialog(self):
        if not self.path:
            return
        text, ok = QInputDialog.getText(self, "Перейти ко времени", "Время, например 7:45:30 или 1ч 20м:")
        if ok:
            ms = parse_time(text)
            if ms is None:
                self.toast("Не понял время. Пример: 7:45:30")
            else:
                self.go(ms)

    def set_volume(self, value):
        self.state["volume"] = value
        self.audio.setVolume((value / 100) ** 2)

    def toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.toast("Звук выключен" if self.audio.isMuted() else "Звук включён", 1500)

    # ---------- сохранение ----------
    def folder(self):
        base = self.state["folder"] or os.path.join(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation), "LongPlayer")
        os.makedirs(base, exist_ok=True)
        return os.path.normpath(base)

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder()))

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Куда сохранять", self.folder())
        if path:
            self.state["folder"] = path
            self.save_state()

    def target(self, ms, ext):
        stem = os.path.splitext(os.path.basename(self.path))[0][:80].rstrip(" .")
        base = os.path.join(self.folder(), f"{stem}_{fmt(ms, True).replace(':', '-').replace('.', '-')}")
        path, n = base + ext, 2
        while os.path.exists(path):
            path, n = f"{base}_{n}{ext}", n + 1
        return path

    def saved(self, path):
        kind = {".png": "Скриншот сохранён", ".gif": "GIF сохранён"}.get(os.path.splitext(path)[1].lower(), "Видео сохранено")
        actions = [("Открыть", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(path))),
                   ("Показать в папке", lambda: QProcess.startDetached("explorer.exe", ["/select,", os.path.normpath(path)]))]
        if self.server.running:
            self.server.add(path)
            kind += " и уже на телефоне"
        else:
            actions.append(("На телефон", lambda: self.send_to_phone(path)))
        self.toast("✓  " + kind, 10_000, actions, "#30d158")

    def show_in_folder(self, path):
        QProcess.startDetached("explorer.exe", ["/select,", os.path.normpath(path)])

    def downloaded(self, item):
        """Загрузка по ссылке закончилась."""
        if self.server.running:
            for f in item.files:
                self.server.add(f)
        if not self.downloads.isVisible():
            title = self.fontMetrics().elidedText(item.title, Qt.TextElideMode.ElideRight, 300)
            self.toast("✓  Скачано: " + title, 10_000, [("Смотреть", lambda: self.downloads.play(item)),
                                                       ("Показать в папке", lambda: self.show_in_folder(item.files[0]))], "#30d158")

    def send_to_phone(self, path):
        self.open_phone()
        if self.server.running:
            self.server.add(path)

    def current_frame(self):
        frame = self.video.videoSink().videoFrame()
        image = QImage()
        if self.own_frame is not None and not self.hdr:
            image = self.full_frame(self.own_frame)
        if image.isNull() and self.path and frame.isValid():
            image = frame.toImage()
        if image.isNull():
            self.toast("Нет кадра для скриншота")
            return None, 0
        return image, max(0, frame.startTime() // 1000)

    def full_frame(self, ms):
        """Кадр в полном размере прямо из файла, когда сам плеер не смог на него встать."""
        pre = min(self.scrub.pre, max(0, ms - 2))  # в .ts начинаем раньше, иначе ffmpeg проскочит нужный кадр
        try:
            out = subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-ss", f"{(max(0, ms - 2) - pre) / 1000:.4f}", "-i", self.path,
                                  "-map", "0:v:0", "-vf", f"trim=start={pre / 1000:.4f}", "-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"],
                                 capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        except (OSError, subprocess.SubprocessError):
            out = b""
        return QImage.fromData(out)

    def screenshot(self):
        self.when_exact(self.save_frame)

    def save_frame(self):
        image, ms = self.current_frame()
        if image is not None:
            self.save_picture(image, ms)

    def save_picture(self, image, ms):
        try:
            path = self.target(ms, ".png")
        except OSError as e:
            return self.show_error(f"Папка для сохранения недоступна:\n{e}")
        job = SaveImage(image, path)
        job.setAutoDelete(False)
        self.savers.add(job)

        def finished(p, ok):
            self.savers.discard(job)
            self.saved(p) if ok else self.show_error(f"Не удалось сохранить:\n{p}")

        job.signals.done.connect(finished, Qt.ConnectionType.QueuedConnection)
        self.toast("Сохраняю кадр…")
        QThreadPool.globalInstance().start(job)

    def copy_frame(self):
        self.when_exact(self.copy_exact)

    def copy_exact(self):
        image, _ = self.current_frame()
        if image is not None:
            QApplication.clipboard().setImage(image)
            self.toast("Кадр скопирован")

    def shown_ms(self, end=False):
        """Граница по показанному кадру, чтобы он точно вошёл во фрагмент."""
        pos, length = self.position(), 1000 / self.fps
        frame = self.video.videoSink().videoFrame()
        start = frame.startTime() / 1000 if frame.isValid() else -1
        if start < 0 or abs(start - pos) > 2 * length + 50:
            return pos  # кадр ещё от старого места, идёт перемотка
        return int(start + length) if end else max(0, int(start) - 1)

    def mark(self, which):
        if not self.path:
            return
        if self.recording:
            return self.toast("Сначала закончи запись")
        ms = self.shown_ms(end=which == "b")
        t, end = self.timeline, self.media.duration()
        if which == "a":
            t.a = max(0, min(ms, end - 200))
            if t.b is None or t.b <= t.a:
                t.b = min(end, t.a + 10_000)
        else:
            t.b = min(end, max(ms, 200))
            if t.a is None or t.a >= t.b:
                t.a = max(0, t.b - 10_000)
        self.set_clip(True)

    # ---------- вырезание ----------
    def toggle_clip(self):
        if not self.path or self.media.duration() <= 0:
            return
        if self.clip.isVisible():
            return self.set_clip(False)
        if self.recording:
            return self.toast("Сначала закончи запись")
        t, pos = self.timeline, self.position()
        if t.a is None or t.b is None or not t.a - 60_000 <= pos <= t.b + 60_000:
            t.a = t.b = None
            return self.mark("a")
        self.set_clip(True)

    def set_clip(self, on):
        if on:
            self.leave_mini()
        self.clip.setVisible(on)
        self.timeline.show_marks = on or self.recording
        self.timeline.update()
        highlight(self.clip_btn, "blue" if on else "")
        if on:
            self.update_clip()
            self.show_bar()
        self.previewing = self.previewing and on
        self.place_bar()

    def update_clip(self):
        t = self.timeline
        self.clip_info.setText(f"Длина {(t.b - t.a) / 1000:.1f} с. Потяни жёлтые края, чтобы изменить.")
        self.strip.refit()

    def on_clip(self, part, ms, released):
        t = self.timeline
        self.previewing = False
        if part == "a":
            t.a = ms = max(0, min(ms, t.b - 200))
        elif part == "b":
            t.b = ms = min(self.media.duration(), max(ms, t.a + 200))
        self.scrub_play = False
        self.media.pause()
        self.update_clip()
        self.on_timeline(ms, released)

    def preview(self):
        self.go(self.timeline.a)
        self.media.play()
        self.previewing = True

    def update_rec(self):
        self.rec.setText("Стоп" if self.recording else "Записать")
        self.rec.setIcon(icon("stop", "#ffffff") if self.recording else icon("record", RED))
        highlight(self.rec, "red" if self.recording else "")
        self.timeline.show_marks = self.recording or self.clip.isVisible()
        self.timeline.update()

    def record(self):
        if not self.path:
            return
        if self.recording:
            return self.finish_recording(self.shown_ms(end=True))
        if self.export:
            return self.toast("Подожди: ещё сохраняется предыдущий файл")
        self.timeline.a, self.timeline.b = self.shown_ms(), None
        self.set_clip(False)
        self.recording = True
        self.update_rec()
        self.settle()
        self.media.play()

    def finish_recording(self, ms):
        self.recording = False
        self.update_rec()
        if ms - self.timeline.a < 100:
            self.timeline.a = None
            self.timeline.update()
            return self.toast("Конец раньше начала: запись отменена")
        self.timeline.b = ms
        self.timeline.update()
        self.save_clip(plain=True)

    def segment(self):
        t = self.timeline
        if self.export:
            self.toast("Подожди: ещё сохраняется предыдущий файл")
        elif not self.path or t.a is None or t.b is None:
            self.toast("Сначала нажми «Вырезать» и выбери фрагмент")
        else:
            return t.a, t.b - t.a
        return None

    def run_export(self, make_steps, ext, speed=1):
        seg = self.segment()
        if not seg:
            return
        a, length = seg
        try:
            final = self.target(a, ext)
        except OSError as e:
            return self.show_error(f"Папка для сохранения недоступна:\n{e}")
        part = final[:-len(ext)] + ".part" + ext
        self.start_export(make_steps(source(self.path, a, length), part), part, final, length / speed)

    def start_export(self, steps, part, final, length, temps=()):
        self.export = Export(steps, part, final, length, self, temps)
        self.export.progress.connect(self.progress.setValue)
        self.export.done.connect(self.export_done)
        self.progress.setValue(0)
        self.show_export(True)
        self.show_bar()
        self.export.start()

    def export_done(self, path, error):
        self.export.deleteLater()
        self.export = None
        self.show_export(False)
        if self.batch_done(path, error):
            return
        if path:
            self.saved(path)
        elif error == "Отменено":
            self.toast("Сохранение отменено")
        else:
            self.toast("Фрагмент не сохранён")
            self.show_error("Не удалось сохранить фрагмент:\n" + error[-600:])

    def maps(self):
        return ["-map", "0:v:0", "-map", f"0:a:{max(0, self.media.activeAudioTrack())}?", "-sn", "-dn"]

    def save_clip(self, plain=False):
        crop, speed = (None, 1) if plain else (self.crop, self.slow)
        self.run_export(lambda src, out: clip_steps(src, out, self.maps(), clip_filters(crop, speed), self.ten_bit), ".mp4", speed)

    def save_copy(self):
        ext = ".mp4" if self.path.lower().endswith((".mp4", ".m4v", ".mov")) else ".mkv"
        self.run_export(lambda src, out: [[src + self.maps() + ["-c", "copy", "-avoid_negative_ts", "make_zero", out]]], ext)

    def save_gif(self, width, fps):
        seg = self.segment()
        if not seg:
            return
        long = int(seg[1] / self.slow)
        if long > 30_000 and QMessageBox.question(
                self, "GIF", f"GIF будет длиться {long // 1000} с. GIF получится очень большим.\nВсё равно сохранить?"
        ) != QMessageBox.StandardButton.Yes:
            return

        def steps(src, out):
            palette = out + ".png"
            matrix = ":in_color_matrix=bt709" if self.untagged_hd else ""
            first, second = [], []
            before = "".join(f + "," for f in picture_filters(self.crop, self.slow))
            for tone in ([HDR_TO_SDR, ""] if self.hdr else [""]):
                vf = f"{before}fps={fps},scale='min({width},iw)':-2:flags=lanczos{matrix},{tone}"
                first.append(src + ["-map", "0:v:0", "-vf", vf + "palettegen=stats_mode=diff", "-update", "1", palette])
                second.append(src + ["-i", palette, "-lavfi",
                                     f"[0:v:0]{vf}null[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle",
                                     "-loop", "0", out])
            return [first, second]
        self.run_export(steps, ".gif", self.slow)

    # ---------- телефон ----------
    def open_from_phone(self, path):
        if self.recording:
            return self.toast("С телефона просят открыть видео, но идёт запись")
        self.reveal(path)
        self.toast(f"Открыто с телефона: {os.path.basename(path)}")

    def tell_phone(self):
        """Кладёт серверу снимок состояния: сам сервер окно не трогает."""
        if self.server.running:
            self.server.now = {
                "path": self.path, "position": int(self.position()), "duration": self.media.duration(),
                "playing": self.media.isPlaying() or self.scrub_play, "volume": self.volume.value(),
                "muted": self.audio.isMuted(), "fullscreen": self.isFullScreen()}

    def remote(self, name, value, path):
        if self.closing or not self.path or path != self.path:
            return  # пока команда шла, на ПК открыли другое видео
        if name == "toggle":
            self.toggle()
        elif name == "pause":
            if self.media.isPlaying() or self.scrub_play:
                self.toggle()
        elif name == "skip":
            self.skip(value)
        elif name == "step" and value:
            self.step(value)
        elif name in ("seek", "resume"):
            self.previewing = False
            self.go(value)
            if name == "resume":
                self.media.play()
        elif name == "volume":
            self.volume.setValue(value)
        elif name == "mute":
            self.toggle_mute()
        elif name == "full":
            self.fullscreen()
        elif name == "shot":
            self.screenshot()
        self.tell_phone()

    def open_phone(self):
        self.leave_fullscreen()
        self.leave_mini()
        try:
            self.phone.open()
        except OSError as e:
            return self.show_error(f"Не удалось включить отправку:\n{e}")
        self.update_phone_button()

    def update_phone_button(self):
        highlight(self.phone_btn, "blue" if self.server.running else "")
        self.phone_btn.setToolTip("Телефон подключён (P)" if self.server.running else "Смотреть и скачивать на телефоне (P)")

    # ---------- окно ----------
    def fullscreen(self):
        if self.isFullScreen():
            return self.leave_fullscreen()
        if not self.path:
            return
        self.leave_mini()
        self.was_maximized = self.isMaximized()
        # панель поверх видео: картинка не меняет размер, когда панель появляется
        self.bar.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.bar.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.top.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.top.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.root_box.removeWidget(self.top)
        self.root_box.removeWidget(self.bar)
        self.marks.fullscreen(True)
        self.showFullScreen()
        self.full_btn.setIcon(icon("window"))
        self.show_bar()
        self.idle.restart()
        self.idle_timer.start()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self.was_maximized else self.showNormal()
            self.idle_timer.stop()
            self.root_box.insertWidget(0, self.top)
            self.root_box.addWidget(self.bar)
            self.marks.fullscreen(False)
            self.full_btn.setIcon(icon("full"))
            self.bar.show()
            self.unsetCursor()

    def escape(self):
        if self.isFullScreen():
            self.leave_fullscreen()
        elif self.mini:
            self.leave_mini()
        elif self.clip.isVisible():
            self.set_clip(False)
        elif self.stage.zoom > 1:
            self.reset_zoom()

    def show_bar(self):
        if self.mini or self.pages.currentWidget() is self.start:
            return
        self.bar.show()
        self.place_bar()

    def eventFilter(self, thing, e):
        if thing is self.bar and e.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent):
            self.top.setVisible(e.type() == QEvent.Type.ShowToParent)
        return super().eventFilter(thing, e)

    def place_bar(self):
        if self.isFullScreen():
            self.bar.layout().activate()
            area, h = self.centralWidget().rect(), self.bar.sizeHint().height()
            self.bar.setGeometry(0, area.height() - h, area.width(), h)
            self.bar.raise_()
            self.top.setGeometry(0, 0, area.width(), self.top.height())
            self.top.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.place_bar()

    def check_idle(self):
        pos = QCursor.pos()
        busy = self.timeline.dragging or self.strip.drag or self.clip.isVisible() or QApplication.activePopupWidget()
        if pos != self.cursor_pos or busy:
            self.cursor_pos = pos
            self.idle.restart()
            if not self.bar.isVisible():
                self.show_bar()
            self.unsetCursor()
        elif self.idle.elapsed() > 2500 and self.media.isPlaying() and self.bar.isVisible():
            self.bar.hide()
            self.setCursor(Qt.CursorShape.BlankCursor)

    def on_picture(self, e):
        return self.pages.currentWidget() is self.stage and self.pages.geometry().contains(e.position().toPoint())

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.on_picture(e):
            self.click_timer.stop()
            self.leave_mini() if self.mini else self.fullscreen()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or find_links(e.mimeData().text()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        path = urls[0].toLocalFile() if urls else ""
        if not path:  # ссылку перетащили из браузера
            links = find_links(urls[0].toString() if urls else e.mimeData().text())
            if links:
                self.downloads.edit.setText(" ".join(links))
                self.downloads.open()
                self.downloads.submit()
            return
        if self.path and path.lower().endswith(SUB_TYPES):
            self.load_subs(path)
        elif os.path.isfile(path):
            self.open(path)

    def save_state(self):
        if self.path and self.resume_at is None and self.position() > 0 \
                and self.media.mediaStatus() != QMediaPlayer.MediaStatus.EndOfMedia:
            positions = self.state["positions"]
            positions.pop(self.path, None)
            positions[self.path] = self.position()
            while len(positions) > 300:
                positions.pop(next(iter(positions)))
        if not self.closing:
            self.state["phone"] = self.phone_state()
        try:
            with open(STATE_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            os.replace(STATE_FILE + ".tmp", STATE_FILE)
        except OSError:
            pass

    def closeEvent(self, e):
        if self.keep_phone():
            e.ignore()
            return self.go_background()
        if self.export:
            if QMessageBox.question(self, "LongPlayer", "Фрагмент ещё сохраняется. Прервать и выйти?") \
                    != QMessageBox.StandardButton.Yes:
                return e.ignore()
            if self.export:
                proc = self.export.proc
                self.export.cancel()
                proc.waitForFinished(3000)
        if self.downloads.busy and not ask_to_quit(self):
            return e.ignore()
        QThreadPool.globalInstance().waitForDone(15000)
        self.save_state()
        self.closing = True
        self.downloads.shutdown()
        for t in (self.scrub_timer, self.settle_timer, self.ready_timer, self.seek_timer, self.bridge_timer):
            t.stop()
        self.scrub.clear()
        self.scenes.close()
        self.marks.close()
        self.hover.close()
        self.glass.close()
        self.update_knob()
        self.server.stop()
        self.media.stop()
        if self.tray:
            self.tray.hide()
        e.accept()
        self.closed.emit()


def main():
    # своя иконка на панели задач, а не иконка Python
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LongPlayer")
    app = QApplication(sys.argv)
    args = sys.argv[1:]
    if background.call_running(os.path.abspath(args[0]) if args and os.path.isfile(args[0]) else (args or [""])[0]):
        return
    app.setWindowIcon(QIcon(os.path.join(APP_DIR, "LongPlayer.ico")))
    dress(app)
    player = Player()
    if background.run(app, player, args):
        sys.exit(app.exec())


if __name__ == "__main__":
    main()
