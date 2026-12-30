"""Поиск сцен: где картинка резко меняется. Видео просматривает ffmpeg в маленьком размере."""
import bisect
import re

from PyQt6.QtCore import QElapsedTimer, QObject, QProcess, QTimer

from ui import fmt

LINE = re.compile(rb"pts_time:(-?[\d.]+)|scene_score=([\d.]+)")
LIMIT_MS = 20 * 60_000  # столько видео просматриваем за один раз
LIMIT_WAIT = 40_000  # и не дольше
CUT = 0.2


class Scenes(QObject):
    def __init__(self, player, ffmpeg):
        super().__init__(player)
        self.player, self.ffmpeg = player, ffmpeg
        self.proc = None
        self.gpu = True
        self.clock = QElapsedTimer()
        self.timer = QTimer(self, interval=300)
        self.timer.timeout.connect(self.tick)
        self.reset()

    def reset(self):
        """Другое видео: всё найденное больше не годится."""
        self.stop()
        self.cuts = []  # начала сцен, мс
        self.seen = []  # просмотренные участки [(от, до)], по порядку
        self.gpu = True

    def close(self):
        self.stop()

    def stop(self):
        self.timer.stop()
        self.direction = 0
        proc, self.proc = self.proc, None
        if proc:
            proc.finished.disconnect()
            proc.readyReadStandardOutput.disconnect()
            proc.errorOccurred.disconnect()
            proc.kill()
            proc.waitForFinished(1000)
            proc.deleteLater()

    # ---------- запрос ----------
    def next(self, direction):
        p = self.player
        if not p.path or p.media.duration() <= 0:
            return
        if self.direction == direction:
            return  # уже ищем
        self.stop()
        self.direction, self.path = direction, p.path
        self.length = 1000 / p.fps
        pos = p.position()
        if direction > 0:
            self.origin = pos
        else:  # начало кадра, на котором стоим, не считается
            self.origin = pos - max(self.length * 1.05, 1500 if p.media.isPlaying() else 0)
        self.start_pos, self.playing = pos, p.media.isPlaying()
        self.edge = max(0, min(self.origin, p.media.duration()))  # докуда уже просмотрено
        self.stretch = 20_000
        self.begin()

    def begin(self):
        self.scanned = 0  # уже просмотренное раньше в предел не входит
        self.clock.start()
        self.shown = False
        self.advance()

    def advance(self):
        """Смотрит в память, потом запускает поиск по следующему участку."""
        end = self.player.media.duration()
        hit, self.edge = self.known(self.origin, self.edge)
        if hit is not None:
            return self.found(hit)
        if self.direction > 0 and self.edge >= end - 1 or self.direction < 0 and self.edge <= 0:
            self.finish("Дальше сцены не меняются" if self.direction > 0 else "Раньше сцены не меняются")
        elif self.scanned >= LIMIT_MS - 1 or self.clock.elapsed() > LIMIT_WAIT:
            self.finish(f"До {fmt(self.edge)} смены сцены нет", True)
        else:
            left = LIMIT_MS - self.scanned
            if self.direction > 0:
                a, b = self.edge, min(end, self.edge + left)
                later = [s[0] for s in self.seen if s[0] > a]
                b = min([b] + later)
            else:
                b, a = self.edge, max(0, self.edge - min(left, self.stretch))
                a = max([a] + [s[1] for s in self.seen if s[1] < b])
                self.stretch = min(120_000, self.stretch * 2)
            self.scan(a, b)

    def known(self, origin, edge):
        """Ближайшая найденная сцена и край просмотренного без пробелов участка."""
        d = self.direction
        for a, b in (self.seen if d > 0 else reversed(self.seen)):
            if a <= edge + 1 and b >= edge - 1:
                if d > 0:
                    i = bisect.bisect_right(self.cuts, origin)
                    if i < len(self.cuts) and self.cuts[i] <= b:
                        return self.cuts[i], edge
                    edge = max(edge, b)
                else:
                    i = bisect.bisect_left(self.cuts, origin) - 1
                    if i >= 0 and self.cuts[i] >= a:
                        return self.cuts[i], edge
                    edge = min(edge, a)
        return None, edge

    # ---------- просмотр ----------
    def scan(self, a, b):
        self.a, self.b = a, b
        self.base = max(0, a - 2.5 * self.length)  # нужен и предыдущий кадр, чтобы сравнить
        self.at, self.last, self.calm, self.fresh, self.buf = None, a, [], [], b""
        if self.gpu:
            decode, scale = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"], "scale_cuda=192:108:format=nv12,hwdownload,format=nv12,"
        else:
            decode, scale = ["-skip_loop_filter", "all"], "scale=192:108:flags=fast_bilinear,"
        proc = self.proc = QProcess(self)
        proc.setStandardErrorFile(QProcess.nullDevice())
        proc.readyReadStandardOutput.connect(self.read)
        proc.finished.connect(self.done)
        proc.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and self.finish("Поиск сцен не запустился"))
        proc.start(self.ffmpeg, ["-v", "error", "-nostdin", *decode, "-ss", f"{self.base / 1000:.4f}",
                                 "-t", f"{(b - self.base + 2 * self.length) / 1000:.4f}", "-i", self.path, "-map", "0:v:0",
                                 "-vf", scale + "format=yuv420p,select='gte(scene,0)',metadata=print:key=lavfi.scene_score:file=-:direct=1",
                                 "-fps_mode", "passthrough", "-f", "null", "-"])
        self.timer.start()

    def read(self):
        if not self.proc:
            return
        *lines, self.buf = (self.buf + bytes(self.proc.readAllStandardOutput())).split(b"\n")
        for line in lines:
            m = LINE.search(line)
            if not m:
                continue
            if m[1]:
                self.at = self.base + float(m[1]) * 1000
                continue
            if self.at is None:
                continue
            score, usual = float(m[2]), sum(self.calm) / max(1, len(self.calm))
            # явная склейка или заметный скачок посреди спокойной картинки
            cut = score >= CUT or score >= 0.1 and len(self.calm) >= 6 and score > 8 * usual
            self.calm = (self.calm + [score])[-12:]
            self.last = self.at
            if cut and self.a <= self.at <= self.b + self.length and (not self.fresh or self.at - self.fresh[-1] > 3.5 * self.length):
                self.fresh.append(self.at)
                if self.direction > 0 and self.at > self.origin:
                    self.kill()
                    self.keep(self.a, self.at)
                    return self.found(self.at)

    def kill(self):
        direction = self.direction
        self.stop()
        self.direction = direction

    def keep(self, a, b):
        """Запоминает просмотренный участок и сцены в нём."""
        for x in self.fresh:
            i = bisect.bisect(self.cuts, x)
            if not any(abs(x - y) < self.length / 2 for y in self.cuts[max(0, i - 1):i + 1]):
                self.cuts.insert(i, x)
        merged = []
        for s in sorted(self.seen + [(a, b)]):
            if merged and s[0] <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], s[1]))
            else:
                merged.append(s)
        self.seen = merged

    def done(self, code, status):
        self.read()
        if not self.proc:
            return
        nothing = self.at is None
        self.kill()
        if code or status != QProcess.ExitStatus.NormalExit or nothing:
            if self.gpu:
                self.gpu = False  # видеокарта не умеет этот формат
                return self.scan(self.a, self.b)
            if code or status != QProcess.ExitStatus.NormalExit or self.b < self.player.media.duration() - 1000:
                return self.finish("Не удалось просмотреть видео")
        self.scanned += self.b - self.a
        self.keep(self.a, self.b)
        self.advance()

    # ---------- результат ----------
    def tick(self):
        p = self.player
        if self.direction > 0 and self.clock.elapsed() > LIMIT_WAIT and self.last > self.a:
            self.kill()
            self.keep(self.a, self.last)
            return self.advance()
        if self.clock.elapsed() < 500:
            return
        text = f"Ищу {'следующую' if self.direction > 0 else 'предыдущую'} сцену… {fmt(self.last if self.direction > 0 else self.b)}"
        if not self.shown:  # кнопку не пересоздаём, иначе по ней не попасть
            self.shown = True
            p.toast_timer.stop()
            p.notice(text, [("Отмена", self.cancel)])
            p.show_bar()
        elif p.message.text().startswith("Ищу "):
            p.message.setText(text)

    def cancel(self):
        self.stop()
        self.player.toast("Поиск остановлен", 1500)

    def finish(self, text, more=False):
        direction, edge, origin, path = self.direction, self.edge, self.origin, self.path
        self.stop()

        def go_on():
            if path == self.player.path:
                self.stop()
                self.direction, self.edge, self.origin = direction, edge, origin
                self.start_pos, self.playing = self.player.position(), self.player.media.isPlaying()
                self.begin()
        self.player.toast(text, 10_000 if more else 3000, [("Искать дальше", go_on)] if more else [])

    def found(self, ms):
        p = self.player
        target = int(ms + self.length / 2)
        moved = not self.playing and abs(p.position() - self.start_pos) > 2 * self.length
        self.stop()

        def jump():
            p.previewing = False
            p.seek_soon(target)
        if moved:  # пока искали, видео перемотали: сами не прыгаем
            return p.toast(f"Сцена найдена: {fmt(ms)}", 8000, [("Перейти", jump)])
        jump()
        p.toast(f"Сцена · {fmt(ms)}", 1500)
