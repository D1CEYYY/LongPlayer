"""Вход в Instagram и X для загрузок.

Пароль плеер не видит: человек входит на самом сайте в отдельном окне браузера с пустым профилем.
Плеер забирает оттуда только метку входа этого сайта, шифрует её средствами Windows и удаляет профиль.
"""
import base64
import ctypes
import glob
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
import winreg
from ctypes import wintypes

from PyQt6.QtCore import QObject, QProcess, QTimer, QUrl, pyqtSignal
from PyQt6.QtWebSockets import QWebSocket

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "accounts.json")
PROFILE_PREFIX = "longplayer-login-"
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # мимо прокси, браузер на этом же компьютере
# сайт -> название, страница входа, домены, по каким меткам видно, что вход выполнен
SITES = {
    "instagram": ("Instagram", "https://www.instagram.com/accounts/login/", ("instagram.com",), ("sessionid", "ds_user_id", "csrftoken")),
    "x": ("X (Twitter)", "https://x.com/i/flow/login", ("x.com", "twitter.com"), ("auth_token", "ct0")),
}


# ---------- хранение ----------
class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def crypt(data, lock):
    """Шифрование Windows: прочитать может только этот пользователь на этом компьютере."""
    source, result = Blob(len(data), ctypes.create_string_buffer(data, len(data))), Blob()
    call = ctypes.windll.crypt32.CryptProtectData if lock else ctypes.windll.crypt32.CryptUnprotectData
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Windows не смогла зашифровать или прочитать вход")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(result.data, ctypes.c_void_p))


def read_all():
    try:
        with open(FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_all(data):
    with open(FILE + ".new", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(FILE + ".new", FILE)


def save(site, cookies):
    text = json.dumps(cookies).encode()
    write_all({**read_all(), site: base64.b64encode(crypt(text, True)).decode()})


def forget(site):
    write_all({k: v for k, v in read_all().items() if k != site})


def cookies_of(site):
    """Метки входа или пустой список, если входа нет, он истёк или папку перенесли с другого компьютера."""
    try:
        found = json.loads(crypt(base64.b64decode(read_all()[site]), False))
        now, names = time.time(), {c["name"] for c in found if c["expires"] <= 0 or c["expires"] > time.time()}
        return [c for c in found if c["expires"] <= 0 or c["expires"] > now] if names.issuperset(SITES[site][3]) else []
    except (KeyError, ValueError, TypeError, OSError):
        return []


def signed(site):
    return bool(site in SITES and cookies_of(site))


def cookie_file(site, path):
    """Файл для yt-dlp; живёт только во время загрузки."""
    clean = lambda text: "".join(ch for ch in str(text) if ch >= " ")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("# Netscape HTTP Cookie File\n")
        for c in cookies_of(site):
            f.write("\t".join((clean(c["domain"]), "TRUE" if c["domain"].startswith(".") else "FALSE", clean(c["path"]),
                               "TRUE" if c["secure"] else "FALSE", str(int(max(0, c["expires"]))), clean(c["name"]), clean(c["value"]))) + "\n")


# ---------- окно входа ----------
def find_browser():
    for exe in ("chrome.exe", "msedge.exe"):
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                path = winreg.QueryValue(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe).strip('"')
            except OSError:
                continue
            if os.path.isfile(path):
                return path
    return ""


def sweep(age=3600):
    """Профили, которые остались после сбоя: в них может быть вход в аккаунт."""
    for path in glob.glob(os.path.join(tempfile.gettempdir(), PROFILE_PREFIX + "*")):
        try:
            if time.time() - os.path.getmtime(path) > age:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


class Login(QObject):
    done = pyqtSignal(bool, str)  # получилось, что сказать

    def __init__(self, site, parent):
        super().__init__(parent)
        self.site, self.over, self.asked = site, False, 0
        self.name, self.page, self.domains, self.need = SITES[site]
        self.profile, self.socket = None, None
        self.proc = QProcess(self)
        self.proc.finished.connect(lambda *_: self.finish(False, "Окно входа закрыто, вход не выполнен."))
        self.proc.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and self.finish(False, "Не получилось открыть браузер."))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

    def start(self):
        browser = find_browser()
        if not browser:
            return self.finish(False, "Для входа нужен Chrome или Edge, а их на компьютере нет.")
        self.profile = tempfile.mkdtemp(prefix=PROFILE_PREFIX)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.started = time.time()
        self.proc.start(browser, [f"--user-data-dir={self.profile}", f"--remote-debugging-port={self.port}", "--no-first-run",
                                  "--no-default-browser-check", "--disable-sync", "--disable-background-mode",
                                  "--window-size=980,860", "--new-window", self.page])
        self.timer.start(700)

    def tick(self):
        if self.socket is None:
            try:
                with LOCAL.open(f"http://127.0.0.1:{self.port}/json/version", timeout=0.3) as f:
                    address = json.load(f)["webSocketDebuggerUrl"]
            except (OSError, ValueError, KeyError):
                if time.time() - self.started > 40:
                    self.finish(False, "Браузер не дал плееру увидеть вход. Попробуй ещё раз.")
                return
            self.socket = QWebSocket("", parent=self)
            self.socket.textMessageReceived.connect(self.answer)
            self.socket.open(QUrl(address))
        elif self.socket.isValid():
            self.asked += 1
            self.socket.sendTextMessage(json.dumps({"id": self.asked, "method": "Storage.getCookies"}))
        elif time.time() - self.started > 40 and not self.asked:
            self.finish(False, "Браузер не дал плееру увидеть вход. Попробуй ещё раз.")

    def answer(self, text):
        if self.over:
            return
        try:
            found = json.loads(text)["result"]["cookies"]
        except (ValueError, KeyError, TypeError):
            return
        ours = [{k: c.get(k) for k in ("name", "value", "domain", "path", "secure", "expires")} for c in found
                if any(c["domain"].lstrip(".") == d or c["domain"].endswith("." + d) for d in self.domains)]
        if {c["name"] for c in ours if c["value"]}.issuperset(self.need):
            try:
                save(self.site, ours)
            except OSError as e:
                return self.finish(False, f"Не получилось сохранить вход: {e}")
            self.finish(True, f"Вход в {self.name} выполнен.")

    def finish(self, ok, text):
        if self.over:
            return
        self.over = True
        self.timer.stop()
        if self.socket:
            self.socket.abort()
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            subprocess.run(["taskkill", "/PID", str(self.proc.processId()), "/T", "/F"], creationflags=subprocess.CREATE_NO_WINDOW,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.proc.waitForFinished(3000)
        for _ in range(10):  # браузер отпускает файлы не сразу
            if not self.profile or not os.path.isdir(self.profile):
                break
            shutil.rmtree(self.profile, ignore_errors=True)
            time.sleep(0.1)
        self.done.emit(ok, text)
