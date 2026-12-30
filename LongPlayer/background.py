"""Работа без окна: доступ телефона после закрытия плеера, значок у часов, запуск вместе с Windows."""
import ctypes
import glob
import hashlib
import os
import winreg

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RUN_KEY, RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "LongPlayer"
PIPE = "LongPlayer-" + hashlib.sha256(os.path.normcase(APP_DIR).encode()).hexdigest()[:12]


def code_stamp():
    return max(os.path.getmtime(f) for f in glob.glob(os.path.join(APP_DIR, "*.py")))


STAMP = code_stamp()  # по нему видно, что программу обновили, пока она работала
HIDDEN = "--tray"  # запуск без окна, только для телефона


def autostart():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, RUN_NAME)[0])
    except OSError:
        return False


def set_autostart(on):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, f'"{os.path.join(APP_DIR, "LongPlayer.exe")}" {HIDDEN}')
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


def call_running(path):
    """Если плеер уже работает, просит его показать окно (и открыть видео)."""
    s = QLocalSocket()
    s.connectToServer(PIPE)
    if not s.waitForConnected(500):
        return False
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # иначе окно мигнёт на панели, но не выйдет вперёд
    s.write((path + "\n").encode("utf-8", "surrogatepass"))
    s.waitForBytesWritten(2000)
    if s.waitForReadyRead(5000) and bytes(s.readAll()) == b"new":
        s.waitForDisconnected(15000)  # старая версия уступает место: ждём, пока она освободит адрес для телефона
        return False
    return True


class Instance(QObject):
    """Один плеер на всех: второй запуск передаёт файл первому."""
    asked = pyqtSignal(str)

    def __init__(self, parent, player):
        super().__init__(parent)
        self.player = player
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self.accept)
        self.server.listen(PIPE)

    def accept(self):
        while s := self.server.nextPendingConnection():
            s.readyRead.connect(lambda s=s: self.read(s))
            s.disconnected.connect(s.deleteLater)
            if s.canReadLine():
                self.read(s)

    def read(self, s):
        if s.canReadLine():
            path = bytes(s.readLine()).decode("utf-8", "surrogatepass").rstrip("\n")
            if self.player.outdated():
                self.server.close()
                s.write(b"new")
                s.flush()
                return QTimer.singleShot(0, self.player.quit)
            s.write(b"ok")
            s.flush()
            self.asked.emit(path)


class BackgroundMixin:
    """Часть окна Player: закрытие окна не отключает телефон."""
    quitting = False
    tray = None

    def keep_phone(self):
        return self.server.running and self.state.get("phone_keep", True) and not self.quitting

    def outdated(self):
        """Файлы программы обновились, и сейчас её можно закрыть без потерь."""
        return code_stamp() != STAMP and not (self.path or self.export or self.downloads.busy or self.downloads.updater or self.downloads.login)

    def phone_state(self):
        s = self.server
        return {"on": s.running, "token": s.token, "port": s.port, "files": s.files[-300:]} if s.running else {"on": False}

    def restore_phone(self):
        """Возвращает доступ после перезапуска: тот же адрес, те же файлы."""
        saved = self.state.get("phone")
        if not isinstance(saved, dict) or not saved.get("on"):
            return False
        try:
            self.server.restore(saved)
            self.server.start()
        except OSError:
            return False
        self.update_phone_button()
        return True

    def make_tray(self):
        if not self.tray:
            self.tray = QSystemTrayIcon(QIcon(os.path.join(APP_DIR, "LongPlayer.ico")), self)
            self.tray.setToolTip("LongPlayer: телефон видит файлы")
            self.tray_menu = QMenu()
            self.tray_menu.addAction("Открыть плеер", self.reveal)
            self.tray_menu.addAction("Подключить телефон (код)", lambda: (self.reveal(), self.open_phone()))
            self.tray_menu.addAction("Папка с сохранённым", self.open_folder)
            self.tray_menu.addSeparator()
            self.tray_menu.addAction("Отключить телефон и выйти", self.stop_and_quit)
            self.tray_menu.addAction("Выйти", self.quit)
            self.tray.setContextMenu(self.tray_menu)
            self.tray.activated.connect(lambda why: why in (QSystemTrayIcon.ActivationReason.Trigger,
                                                            QSystemTrayIcon.ActivationReason.DoubleClick) and self.reveal())
            self.tray.messageClicked.connect(self.reveal)
        self.tray.show()

    def go_background(self):
        """Окно закрыто, но сервер для телефона, загрузки и сохранение фрагмента продолжаются."""
        self.save_state()
        if self.recording:  # запись не теряется: сохраняем то, что успели отметить
            self.finish_recording(self.position())
        self.leave_fullscreen()
        self.leave_mini()
        for w in (self.phone, self.downloads):
            w.close()
        self.make_tray()
        self.hide()
        self.unload()
        QTimer.singleShot(3000, self.give_memory)
        if not self.state.get("tray_told"):
            self.state["tray_told"] = True
            self.tray.showMessage("LongPlayer работает для телефона",
                                  "Окно закрыто, но телефон по-прежнему видит файлы. Чтобы выключить совсем, нажми на значок правой кнопкой.",
                                  QSystemTrayIcon.MessageIcon.Information, 8000)
        self.save_state()

    def give_memory(self):
        if not self.isVisible():  # -1, -1: Windows забирает память, которая сейчас не нужна
            k = ctypes.WinDLL("kernel32")
            k.SetProcessWorkingSetSize(ctypes.c_void_p(-1), ctypes.c_size_t(-1), ctypes.c_size_t(-1))

    def unload(self):
        """Отпускает видео: файл и память больше не заняты."""
        self.recording = self.previewing = False
        self.update_rec()
        self.set_clip(False)
        self.reset_cut()
        self.media.stop()
        self.path = ""
        self.pending_seek = self.scrub_at = self.own_frame = self.seek_wait = self.resume_at = None
        self.scrub_play = False
        self.on_exact = []
        for t in (self.scrub_timer, self.settle_timer, self.ready_timer, self.seek_timer, self.bridge_timer, self.click_timer):
            t.stop()
        self.scrub.clear()
        self.hover.close()
        self.scenes.reset()
        self.marks.show(False)
        self.marks.load()
        self.media.setSource(QUrl())
        self.ready_timer.stop()
        self.timeline.duration = self.timeline.position = 0
        self.setWindowTitle("LongPlayer")
        self.phone.video.setEnabled(False)
        self.show_start()
        self.tell_phone()

    def reveal(self, path=""):
        if self.tray:
            self.tray.hide()
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()
        if path and os.path.isfile(path):
            if self.recording:
                return self.toast("Сначала закончи запись, потом открой другое видео")
            self.open(path)

    def quit(self):
        self.quitting = True
        if not self.close():
            self.quitting = False

    def stop_and_quit(self):
        self.phone.stop()
        self.quit()

    def session_ends(self, _manager=None):
        """Windows выключается: сохранить всё и не мешать."""
        self.quitting = True
        self.save_state()


def run(app, player, args):
    app.setQuitOnLastWindowClosed(False)
    player.closed.connect(app.quit)
    app.commitDataRequest.connect(player.session_ends)
    app.instance_server = Instance(app, player)
    app.instance_server.asked.connect(lambda path: path != HIDDEN and player.reveal(path))
    shared = player.restore_phone()
    if HIDDEN in args:
        if not shared:
            return False
        player.make_tray()
        return True
    player.show()
    if args and os.path.isfile(args[0]):
        player.open(args[0])
    QTimer.singleShot(0, player.activateWindow)
    return True
