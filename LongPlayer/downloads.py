"""Загрузка видео по ссылке (YouTube, Instagram, X и другие сайты) через yt-dlp из папки downloader."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from PyQt6.QtCore import QObject, QPoint, QProcess, QProcessEnvironment, Qt, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QLineEdit, QMessageBox, QProgressBar,
                             QScrollArea, QVBoxLayout, QWidget)

import accounts
from share import QUALITIES, find_links, human_size, known_site, link_problem
from ui import Menu, MUTED, RED, fmt, label, push

APP_DIR = os.path.dirname(os.path.abspath(__file__))
TOOL_DIR = os.path.join(APP_DIR, "downloader")
PYTHON = os.path.join(os.path.dirname(sys.executable), "python.exe")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TEMP_PREFIX = ".longplayer-"
AT_ONCE = 2  # сколько загрузок идёт одновременно
GREEN = "#30d158"

PROGRESS = "download:LP|P|%(progress.downloaded_bytes)s|%(progress.total_bytes,progress.total_bytes_estimate)s|%(progress.speed)s|%(info.format_id)s"
INFO = "before_dl:LP|I|%(.{title,duration,width,height,filesize_approx,playlist_index,n_entries})j"

ERRORS = (  # что написал yt-dlp -> что показать; порядок важен
    (r"no space left|not enough space", "На диске не хватает места."),
    (r"sign in to confirm you.re not a bot|http error 429|rate.?limit", "Сайт решил, что это робот. Подожди немного и попробуй ещё раз."),
    (r"confirm your age|age.restricted", "Видео с ограничением по возрасту: без входа в аккаунт его не скачать."),
    (r"private video|this video is private|is private", "Это закрытое видео: без входа в аккаунт его не скачать."),
    (r"members.only|join this channel", "Видео только для спонсоров канала."),
    (r"empty media response|login required|log in|logged.in|requires authentication|not granting access|cookies",
     "Сайт показывает это видео только после входа в аккаунт."),
    (r"no video could be found in this tweet|no video in this post", "В этой публикации нет видео, только фото."),
    (r"not available in your country|geo.?restrict", "Автор закрыл видео для твоей страны."),
    (r"video unavailable|has been removed|http error 404|does not exist|not available", "Видео удалено или недоступно."),
    (r"drm", "Видео защищено от копирования."),
    (r"unsupported url|no suitable extractor", "По этой ссылке видео не найдено."),
    (r"getaddrinfo|timed out|unable to connect|connection|resolve|network is unreachable", "Нет связи с сайтом. Проверь интернет."),
)

# когда стоит попробовать с входом в аккаунт: X про скрытое видео пишет просто «не найдено»
WANTS_LOGIN = {
    "instagram": r"empty media response|login|log in|logged.in|registered users|authenticat|not granting access|rate.?limit|http error (401|403|429)|unreachable|failed to parse json",
    "x": r"no video could be found|login|log in|logged.in|authenticat|not authorized|protected|nsfw|age.restricted|guest token|rate.?limit|http error (401|403|429)",
}


def explain(text):
    for pattern, answer in ERRORS:
        if re.search(pattern, text, re.I):
            return answer
    return "Не получилось скачать. Нажми «Обновить загрузчик» и попробуй ещё раз."


def tool_env():
    env = QProcessEnvironment.systemEnvironment()
    env.insert("PYTHONPATH", TOOL_DIR)
    env.insert("PYTHONUTF8", "1")
    env.insert("PYTHONIOENCODING", "utf-8:replace")
    return env


def kill_tree(proc):
    """yt-dlp сам запускает ffmpeg, поэтому закрываем вместе с ним и его."""
    if proc and proc.state() != QProcess.ProcessState.NotRunning:
        subprocess.run(["taskkill", "/PID", str(proc.processId()), "/T", "/F"], creationflags=NO_WINDOW,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Download(QObject):
    changed = pyqtSignal()
    ended = pyqtSignal()

    def __init__(self, url, quality, folder, ffmpeg, parent):
        super().__init__(parent)
        self.url, self.quality, self.folder, self.ffmpeg = url, quality, folder, ffmpeg
        self.title, self.info = url, {}
        self.state = "wait"  # wait, run, done, error, cancel
        self.error = self.log = ""
        self.percent, self.speed = 0, 0
        self.parts, self.files = {}, []
        self.proc = self.temp = self.secret = None
        self.site = known_site(url)
        self.signed = self.need_login = False  # качаем с входом в аккаунт; без входа не вышло
        self.buffer = b""

    @property
    def active(self):
        return self.state in ("wait", "run")

    def arguments(self):
        name = "%(title).80s [%(id)s]" + {"best": "", "audio": " звук"}.get(self.quality, f" {self.quality}p") + ".%(ext)s"
        args = ["-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs", "--no-playlist", "--playlist-items", "1:20",
                "--js-runtimes", "node", "--ffmpeg-location", self.ffmpeg, "--windows-filenames", "--no-mtime",
                "--no-simulate", "--newline", "--progress", "--color", "never", "--retries", "5", "--socket-timeout", "20",
                "--concurrent-fragments", "4", "--match-filters", "!is_live & live_status!=?is_upcoming",
                "--progress-template", PROGRESS, "--print", INFO, "--print", "after_move:LP|F|%(filepath)j",
                "-P", "home:" + self.folder, "-P", "temp:" + self.temp, "-o", name]
        if known_site(self.url) and "/share/" not in self.url:
            args += ["--use-extractors", "youtube.*,instagram.*,twitter.*"]
        if self.secret:
            args += ["--cookies", os.path.join(self.secret, "cookies.txt")]
        # сначала размер кадра, потом формат, который открывается везде; выше 1080p на YouTube есть только VP9 и AV1
        limit = f":{self.quality}" if self.quality.isdigit() else ""
        args += ["-S", f"res{limit},fps,hdr:SDR,vcodec:h264,acodec:m4a,proto"]
        if self.quality == "audio":
            args += ["-f", "ba[ext=m4a]/ba/b", "-x", "--audio-format", "m4a"]
        else:
            args += ["-f", "bv+ba/b/bv*", "--merge-output-format", "mp4", "--remux-video", "mp4"]
        return args + ["--", self.url]

    def start(self):
        self.state = "run"
        self.log, self.buffer = "", b""
        if "/stories/" in self.url and accounts.signed(self.site):  # истории без входа не открываются никогда
            self.signed = True
        try:
            if self.signed:
                self.secret = tempfile.mkdtemp(prefix="longplayer-")
                accounts.cookie_file(self.site, os.path.join(self.secret, "cookies.txt"))
            os.makedirs(self.folder, exist_ok=True)
            self.temp = tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=self.folder)
        except OSError as e:
            return self.finish("error", f"Не удалось записать в папку загрузок: {e}")
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(tool_env())
        self.proc.setWorkingDirectory(TOOL_DIR)
        self.proc.readyReadStandardOutput.connect(self.read)
        self.proc.readyReadStandardError.connect(self.read_error)
        self.proc.finished.connect(self.on_finished)
        self.proc.errorOccurred.connect(self.on_failed)
        self.proc.start(PYTHON, self.arguments())
        self.changed.emit()

    def read(self):
        self.buffer += bytes(self.proc.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            kind, _, rest = line.decode("utf-8", "replace").strip().removeprefix("LP|").partition("|")
            if not line.startswith(b"LP|"):
                continue
            try:
                self.take(kind, rest)
            except (ValueError, TypeError, KeyError):
                pass
        if lines:
            self.changed.emit()

    def take(self, kind, rest):
        number = lambda x: float(x) if re.fullmatch(r"[0-9.]+(e[+-]?\d+)?", x) else 0
        if kind == "I":
            self.info = json.loads(rest)
            self.title = " ".join((self.info.get("title") or self.url).split())
            self.parts, self.percent = {}, 0
        elif kind == "F":
            path = json.loads(rest)
            if path not in self.files:
                self.files.append(path)
        elif kind == "P":
            got, total, speed, part = rest.split("|", 3)
            self.parts[part] = number(got), number(total)
            size = max(self.info.get("filesize_approx") or 0, sum(t for _, t in self.parts.values()))
            if size:
                self.percent = max(self.percent, min(100, int(100 * sum(g for g, _ in self.parts.values()) / size)))
            self.speed = number(speed)

    def read_error(self):
        self.log = (self.log + bytes(self.proc.readAllStandardError()).decode("utf-8", "replace"))[-4000:]

    def on_failed(self, error):
        if error == QProcess.ProcessError.FailedToStart and self.state == "run":
            self.finish("error", "Не найден Python, без него загрузка не работает.")

    def on_finished(self, code, _status):
        if self.state != "run":
            return self.clean()
        self.read()
        self.read_error()
        self.files = [f for f in self.files if os.path.isfile(f)]
        if self.files:  # из нескольких видео в публикации могла скачаться часть, это тоже результат
            return self.finish("done")
        if re.search(WANTS_LOGIN.get(self.site, "$^"), self.log, re.I):
            return self.ask_login()
        self.finish("error", explain(self.log) if code or "ERROR" in self.log else
                    "Скачивать нечего: это прямой эфир или трансляция ещё не началась.")

    def ask_login(self):
        """Сначала всегда качаем без аккаунта, и только если сайт отказал, берём вход."""
        name = accounts.SITES[self.site][0]
        if not self.signed and accounts.signed(self.site):
            self.clean()
            self.proc.deleteLater()
            self.signed = True
            return self.start()
        if self.signed and not re.search(r"no longer valid|could not authenticate|http error 401|failed to parse json", self.log, re.I):
            if self.site == "x" and "no video could be found" in self.log.lower():
                return self.finish("error", "В этом посте нет видео.")
            return self.finish("error", f"Не открылось даже с входом в {name}. Проверь, видно ли это видео в твоём аккаунте.")
        self.need_login = True
        self.finish("error", f"Вход в {name} устарел. Войди ещё раз." if self.signed else
                    "В этом посте нет видео, или X показывает его только после входа."
                    if self.site == "x" and "no video could be found" in self.log.lower() else
                    f"{name} показывает это видео только после входа в аккаунт.")

    def cancel(self):
        if self.active:
            running = self.proc
            self.state = "cancel"
            kill_tree(running)
            self.finish("cancel", "Отменено")

    def clean(self):
        if self.temp and os.path.basename(self.temp).startswith(TEMP_PREFIX):
            shutil.rmtree(self.temp, ignore_errors=True)
        if self.secret:
            shutil.rmtree(self.secret, ignore_errors=True)
            self.secret = None

    def finish(self, state, error=""):
        self.state, self.error = state, error
        self.clean()
        self.changed.emit()
        self.ended.emit()

    def status(self):
        i = self.info
        size = f"{min(i['width'], i['height'])}p" if i.get("width") and i.get("height") and self.quality != "audio" else ""
        about = [fmt(i["duration"] * 1000) if i.get("duration") else "", "звук" if self.quality == "audio" else size]
        if self.state == "wait":
            about = ["В очереди"]
        elif self.state == "run":
            if not i:
                about = ["Ищу видео…"]
            else:
                if (i.get("n_entries") or 1) > 1:
                    about.append(f"видео {i['playlist_index']} из {i['n_entries']}")
                about.append("Собираю файл…" if self.percent >= 100 else f"{self.percent}%")
                if self.speed and self.percent < 100:
                    about.append(human_size(self.speed) + "/с")
        elif self.state == "done":
            about.append(human_size(sum(os.path.getsize(f) for f in self.files if os.path.isfile(f))))
            about.append(f"Скачано файлов: {len(self.files)}" if len(self.files) > 1 else "Скачано")
        else:
            return self.error
        return "  ·  ".join(filter(None, about))


class Row(QFrame):
    def __init__(self, item, box):
        super().__init__()
        self.item = item
        self.setObjectName("card")
        self.name, self.about = label("", "title"), label("", "muted", True)
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.line = QProgressBar()
        self.line.setTextVisible(False)
        self.play = push("Смотреть", lambda: box.play(item), "primary")
        self.show_file = push("Показать в папке", lambda: box.player.show_in_folder(item.files[0]))
        self.phone = push("На телефон", lambda: box.to_phone(item))
        self.again = push("Повторить", lambda: box.retry(item))
        self.stop = push("Отмена", item.cancel)
        self.login = push("Войти", lambda: box.sign_in(item.site), "primary")
        words = QVBoxLayout()
        words.setSpacing(6)
        for w in (self.name, self.about, self.line):
            words.addWidget(w)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 14, 12)
        row.addLayout(words, 1)
        for b in (self.play, self.show_file, self.phone, self.login, self.again, self.stop):
            b.setAutoDefault(False)
            row.addWidget(b)
        item.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        item = self.item
        self.name.setText(self.name.fontMetrics().elidedText(item.title, Qt.TextElideMode.ElideRight, 330))
        self.name.setToolTip(item.title)
        self.about.setText(item.status())
        self.about.setStyleSheet(f"color:{ {'done': GREEN, 'error': RED}.get(item.state, MUTED) }")
        self.line.setVisible(item.active)
        self.line.setRange(0, 0 if item.state == "run" and not item.info else 100)
        self.line.setValue(item.percent)
        for b in (self.play, self.show_file, self.phone):
            b.setVisible(item.state == "done")
        self.again.setVisible(item.state in ("error", "cancel"))
        self.stop.setVisible(item.active)
        self.login.setVisible(item.state == "error" and item.need_login)


class Downloads(QDialog):
    def __init__(self, player, ffmpeg):
        super().__init__(player)
        self.player, self.ffmpeg = player, ffmpeg
        self.items, self.rows = [], {}
        self.updater = self.login = None
        accounts.sweep()
        self.setWindowTitle("Скачать по ссылке")
        self.resize(780, 540)
        self.setMinimumSize(700, 420)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Вставь ссылку на видео с YouTube, Instagram или X")
        self.edit.setClearButtonEnabled(True)
        self.edit.setMinimumHeight(38)
        self.edit.returnPressed.connect(self.submit)
        self.quality = QComboBox()
        for key, text in QUALITIES.items():
            self.quality.addItem(text, key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(player.state.get("dl_quality", "best"))))
        self.quality.currentIndexChanged.connect(lambda: player.state.update(dl_quality=self.quality.currentData()))
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.edit, 1)
        top.addWidget(self.quality)
        self.go = push("Скачать", self.submit, "primary")
        top.addWidget(self.go)
        self.note = label("", "muted", True)
        self.list = QVBoxLayout()
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setSpacing(10)
        self.empty = label("Здесь появятся загрузки. Можно вставить сразу несколько ссылок.", "muted", True)
        self.list.addWidget(self.empty)
        self.list.addStretch(1)
        inner = QWidget()
        inner.setLayout(self.list)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        area.setWidget(inner)
        self.renew = push("Обновить загрузчик", self.update_tool, tip="Нужно, если видео перестали скачиваться")
        end = QHBoxLayout()
        end.addWidget(push("Папка загрузок", self.open_folder))
        end.addWidget(self.renew)
        self.logins = push("Аккаунты", self.account_menu, tip="Вход в Instagram и X для видео, которые без него не открываются")
        end.addWidget(self.logins)
        end.addStretch(1)
        end.addWidget(push("Закрыть", self.close))
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 22, 24, 22)
        box.setSpacing(12)
        box.addLayout(top)
        box.addWidget(self.note)
        box.addWidget(area, 1)
        box.addWidget(label("Скачивай свои видео или те, на которые есть разрешение автора.", "muted", True))
        box.addLayout(end)
        for b in self.findChildren(type(self.go)):
            b.setAutoDefault(False)
        self.say("")

    # ---------- окно ----------
    def say(self, text, color=MUTED):
        self.note.setText(text)
        self.note.setStyleSheet(f"color:{color}")
        self.note.setVisible(bool(text))

    def folder(self):
        return os.path.join(self.player.folder(), "Загрузки")

    def open_folder(self):
        os.makedirs(self.folder(), exist_ok=True)
        os.startfile(self.folder())

    def open(self):
        """Показывает окно; ссылка из буфера уже подставлена, остаётся нажать «Скачать»."""
        self.player.leave_fullscreen()
        self.player.leave_mini()
        links = find_links(QApplication.clipboard().text())
        if links and not self.edit.text() and not any(i.url in links for i in self.items):
            self.edit.setText(" ".join(links))
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()
        self.edit.selectAll()

    def paste(self):
        """Ctrl+V в плеере: сразу начинает загрузку."""
        links = find_links(QApplication.clipboard().text())
        if not links:
            return self.player.toast("В буфере нет ссылки на видео")
        self.edit.setText(" ".join(links))
        self.open()
        self.submit()

    def submit(self):
        links = find_links(self.edit.text())
        if not links:
            return self.say("Это не похоже на ссылку. Скопируй её целиком, она начинается с https://", RED)
        bad = [(link, link_problem(link)) for link in links]
        bad = [(link, why) for link, why in bad if why]
        self.say("\n".join(why for _, why in bad), RED)
        self.edit.setText(" ".join(link for link, _ in bad))
        for link in links:
            if link not in [b for b, _ in bad]:
                self.add(link, self.quality.currentData())

    # ---------- вход в аккаунты ----------
    def account_menu(self):
        menu = Menu(self)
        for site, (name, *_) in accounts.SITES.items():
            if accounts.signed(site):
                menu.addAction(f"Выйти из {name}", lambda s=site: self.sign_out(s))
            else:
                menu.addAction(f"Войти в {name}…", lambda s=site: self.sign_in(s))
        menu.exec(self.logins.mapToGlobal(QPoint(0, -menu.sizeHint().height())))

    def sign_in(self, site):
        if self.login:
            return self.say("Окно входа уже открыто. Заверши вход там или закрой его.")
        name = accounts.SITES[site][0]
        box = QMessageBox(QMessageBox.Icon.Information, f"Вход в {name}",
                          f"Откроется отдельное окно браузера с сайтом {name}. Войди там как обычно, и окно закроется само.", parent=self)
        box.setInformativeText("Пароль плеер не видит. На этом компьютере в зашифрованном виде сохранится только сам вход, убрать его можно кнопкой «Аккаунты».\n\n"
                               f"{name} может ограничить аккаунт за частые скачивания, поэтому лучше взять запасной аккаунт. "
                               "Плеер использует вход, только если видео не открылось без него.")
        go = box.addButton("Открыть окно входа", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is go and not self.login and not self.player.closing:
            self.open_login(site)

    def open_login(self, site):
        self.login = accounts.Login(site, self)
        self.login.done.connect(lambda ok, text: self.signed_in(site, ok, text))
        self.say("Жду, пока ты войдёшь в открывшемся окне браузера…")
        self.login.start()

    def signed_in(self, site, ok, text):
        self.login.deleteLater()
        self.login = None
        if self.player.closing:
            return
        self.say(text, GREEN if ok else RED)
        if ok:
            for item in [i for i in self.items if i.need_login and i.site == site]:
                self.retry(item)
            self.activateWindow()

    def sign_out(self, site):
        accounts.forget(site)
        self.say(f"Плеер больше не использует вход в {accounts.SITES[site][0]}.")

    # ---------- очередь ----------
    def add(self, url, quality):
        if self.player.closing or link_problem(url) or quality not in QUALITIES:
            return
        if any(i.url == url and i.quality == quality and i.active for i in self.items):
            return self.say("Эта ссылка уже скачивается.")
        item = Download(url, quality, self.folder(), self.ffmpeg, self)
        item.changed.connect(self.tell_phone)
        item.ended.connect(lambda: self.on_end(item))
        self.items.insert(0, item)
        self.rows[item] = row = Row(item, self)
        self.list.insertWidget(0, row)
        self.empty.hide()
        for old in [i for i in self.items if not i.active][30:]:
            self.drop(old)
        self.next()
        self.tell_phone()

    def drop(self, item):
        self.items.remove(item)
        row = self.rows.pop(item)
        row.hide()
        row.deleteLater()
        item.deleteLater()

    def retry(self, item):
        url, quality = item.url, item.quality
        self.drop(item)
        self.add(url, quality)

    def next(self):
        if self.updater or self.player.closing:
            return
        waiting = [i for i in reversed(self.items) if i.state == "wait"]
        for item in waiting[:max(0, AT_ONCE - sum(i.state == "run" for i in self.items))]:
            item.start()

    def on_end(self, item):
        if self.player.closing:
            return
        if item.state == "done":
            self.player.downloaded(item)
        elif item.state == "error" and not self.isVisible():
            self.player.toast("Не скачалось: " + item.error, 8000, [("Загрузки", self.open)])
        self.next()

    def play(self, item):
        if os.path.isfile(item.files[0]):
            self.close()
            self.player.open(item.files[0])
        else:
            self.say("Файл уже удалён или перенесён.", RED)

    def to_phone(self, item):
        self.close()
        for f in item.files:
            self.player.send_to_phone(f)

    def tell_phone(self):
        self.player.server.downloads = [
            {"title": i.title, "status": i.status(), "percent": i.percent if i.active else 0, "state": i.state}
            for i in self.items[:8]]

    @property
    def busy(self):
        return any(i.active for i in self.items)

    def shutdown(self):
        """Плеер закрывается: останавливает всё и убирает недокачанное."""
        if self.updater:
            kill_tree(self.updater)
        if self.login:
            self.login.finish(False, "")
        for item in self.items:
            if item.active:
                proc = item.proc
                item.cancel()
                if proc:
                    proc.waitForFinished(3000)
                    item.clean()

    # ---------- обновление yt-dlp ----------
    def version(self):
        found = glob.glob(os.path.join(TOOL_DIR, "yt_dlp-*.dist-info"))
        return os.path.basename(found[0])[7:-10] if found else "нет"

    def update_tool(self):
        if self.busy:
            return self.say("Сначала дождись конца загрузок.")
        self.renew.setEnabled(False)
        self.say("Обновляю загрузчик…")
        self.updater = proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.finished.connect(lambda code, _: self.updated(code == 0, bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")))
        proc.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and self.updated(False, ""))
        proc.start(PYTHON, [os.path.join(APP_DIR, "downloads_update.py"), TOOL_DIR])

    def updated(self, ok, text):
        self.updater = None
        self.renew.setEnabled(True)
        if not self.player.closing:
            self.say(f"Загрузчик обновлён, версия {self.version()}." if ok and "NEW" in text else
                     f"Уже стоит последняя версия: {self.version()}." if ok else
                     "Не получилось обновить. Проверь интернет. Старая версия на месте.", MUTED if ok else RED)
            self.next()


def ask_to_quit(parent):
    return QMessageBox.question(parent, "LongPlayer", "Видео ещё скачивается. Прервать загрузку и выйти?") \
        == QMessageBox.StandardButton.Yes
