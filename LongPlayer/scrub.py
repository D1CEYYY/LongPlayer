# Кадры вокруг текущего места, заранее раскодированные в память: роллер листает их без ожидания.
import ctypes
import re
import subprocess
import threading

from PyQt6.QtCore import QSize
from PyQt6.QtMultimedia import QVideoFrame, QVideoFrameFormat

MAX_WIDTH = 1920
CHUNK_FRAMES = 40
MAX_RUNNING = 3
KEY_STEP = 5000  # с такого шага на каждый щелчок берётся ближайший опорный кадр
LOOSE = (".ts", ".m2ts", ".mts")  # в них ffmpeg встаёт позже, чем просили: начинаем раньше и лишнее отрезаем
PTS = re.compile(rb"\bn: *(\d+) .*?pts_time:(-?[\d.]+)")


class Chunk:
    """Один отрезок видео. Кадры приходят из ffmpeg в отдельном потоке."""

    def __init__(self, command, start, size, limit=0):
        self.start, self.size, self.limit = start, size, limit  # limit: сколько кадров держать, ffmpeg подождёт
        self.frames = []  # (время в мс, данные) по порядку
        self.done = self.failed = self.stopped = False
        self.times = []
        self.news = threading.Condition()
        self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=subprocess.CREATE_NO_WINDOW, bufsize=0)
        threading.Thread(target=self.read_times, daemon=True).start()
        threading.Thread(target=self.read_frames, daemon=True).start()

    def read_times(self):
        for line in iter(self.proc.stderr.readline, b""):
            m = PTS.search(line)
            if m:
                with self.news:
                    self.times.append(self.start + float(m[2]) * 1000)
                    self.news.notify_all()
        self.proc.stderr.close()

    def read_frames(self):
        i = -1
        while not self.stopped:
            data = bytearray(self.size)
            view, got = memoryview(data), 0
            while got < self.size:
                n = self.proc.stdout.readinto(view[got:])
                if not n:
                    break
                got += n
            if got < self.size:
                break
            i += 1
            with self.news:
                if not self.news.wait_for(lambda: len(self.times) > i, 5):
                    self.failed = True
                    break
                if self.limit:
                    self.news.wait_for(lambda: self.stopped or len(self.frames) < self.limit)
                self.frames.append((self.times[i], data))
        if self.failed or self.stopped:
            self.proc.kill()
        self.proc.stdout.close()
        self.failed = self.failed or self.proc.wait() != 0
        self.done = True

    def take(self, ms):
        """Кадр для момента ms; всё, что раньше, больше не нужно."""
        with self.news:
            while len(self.frames) > 1 and self.frames[1][0] <= ms + 0.6:
                self.frames.pop(0)
            self.news.notify_all()
            return self.frames[0] if self.frames and self.frames[0][0] <= ms + 0.6 else None

    def stop(self):
        self.stopped = True
        with self.news:
            self.news.notify_all()
        if self.proc.poll() is None:
            self.proc.kill()


class Scrubber:
    def __init__(self, ffmpeg):
        self.ffmpeg = ffmpeg
        self.gpu = True
        self.key = None
        self.chunks = {}
        self.pre = 0  # запас в мс перед отрезком для LOOSE
        self.phase = 0.0  # сдвиг сетки, чтобы опорные кадры брались ровно там, куда попадут щелчки
        self.grab = False
        self.end = 0
        self.stream = None  # непрерывный поток кадров, пока плеер не показывает картинку сам

    def setup(self, path, shown, fps, step_ms, width, hdr):
        """Готовит формат кадра. shown — кадр плеера: с него берутся размер и цвета."""
        src = shown.surfaceFormat()
        size = src.viewport().size()
        if size.width() < 2 or size.height() < 2:
            return False
        w = min(size.width(), max(640, min(width, MAX_WIDTH))) // 2 * 2
        h = max(2, round(size.height() * w / size.width() / 2) * 2)
        length = 1000 / fps
        gap = step_ms / 5 if step_ms / 5 > length * 1.01 else 0  # крупному шагу все кадры не нужны
        grab = step_ms >= KEY_STEP
        if grab:
            gap = step_ms
        key = (path, w, h, round(gap, 3), length, hdr)
        if key != self.key:
            self.clear()
            if self.key is None or self.key[0] != path:
                self.gpu = True
                self.pre = 3000 if path.lower().endswith(LOOSE) else 0
            self.key = key
            self.grab, self.phase = grab, 0.0
            self.span = gap if grab else max(gap, length) * CHUNK_FRAMES
            kind = QVideoFrameFormat.PixelFormat.Format_P010 if hdr else QVideoFrameFormat.PixelFormat.Format_NV12
            self.format = f = QVideoFrameFormat(QSize(w, h), kind)
            f.setColorSpace(src.colorSpace())
            f.setColorTransfer(src.colorTransfer())
            f.setColorRange(src.colorRange())
            f.setRotation(src.rotation())
            f.setMirrored(src.isMirrored())
        return True

    def command(self, start, span=None):
        span = span or self.span
        path, w, h, gap, _, hdr = self.key
        pix = "p010le" if hdr else "nv12"
        if self.grab:
            return [self.ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-noautorotate", "-threads", "2", "-skip_frame", "nokey",
                    "-noaccurate_seek", "-ss", f"{start / 1000:.4f}", "-i", path, "-map", "0:v:0", "-frames:v", "1",
                    "-vf", f"scale={w}:{h}:flags=fast_bilinear,format={pix},showinfo=checksum=0",
                    "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
        pre = min(self.pre, start)
        cut = f"trim=start={pre / 1000:.4f}:end={(pre + span + 10) / 1000:.4f}," if pre else ""
        pick = f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{gap / 1000 - 0.002:.4f})'," if gap else ""
        if self.gpu:
            decode = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
            scale = f"scale_cuda={w}:{h}:format={pix},hwdownload,format={pix}"
        else:
            decode, scale = [], f"scale={w}:{h}:flags=fast_bilinear,format={pix}"
        return [self.ffmpeg, "-hide_banner", "-nostats", "-nostdin", *decode, "-noautorotate",
                "-ss", f"{(start - pre) / 1000:.4f}", "-t", f"{(pre + span + 10) / 1000:.4f}", "-i", path, "-map", "0:v:0",
                "-vf", f"{cut}{pick}{scale},showinfo=checksum=0", "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]

    def size(self):
        return self.format.frameWidth() * self.format.frameHeight() * 3 // 2 * (2 if self.key[5] else 1)

    def play(self, ms):
        """Кадр для воспроизведения: один ffmpeg идёт подряд, это быстрее отдельных отрезков."""
        s = self.stream
        if s:
            first = s.frames[0][0] if s.frames else None
            if s.fresh and first is not None:
                s.fresh = False
                if self.pre and self.pre < 20_000 and first > s.at + 2.5 * self.key[4]:
                    self.pre = min(20_000, self.pre * 2.6)
                    s = None
            if s and (ms < s.at - 50 or ms > s.last + 3000 or (s.done and s.failed)):
                s = None
        if s is None:
            self.stop_stream()
            s = self.stream = Chunk(self.command(ms, 60_000), ms - min(self.pre, ms), self.size(), 24)
            s.at, s.fresh = ms, True
        s.last = ms
        frame = s.take(ms)
        if frame and ms - frame[0] < 1.6 * self.key[4]:
            return frame
        return self.find(ms) or frame  # поток ещё догоняет: пока хватает заранее готовых отрезков

    def stop_stream(self):
        if self.stream:
            self.stream.stop()
            self.stream = None

    def want(self, ms, direction, end):
        """Держит в памяти отрезки вокруг ms, сначала по ходу вращения."""
        if self.key is None:
            return
        if self.gpu and any(c.failed for c in self.chunks.values()):
            self.gpu = False  # видеокарта не справилась с этим форматом, считаем на процессоре
            self.clear()
        if self.grab and min((ms - self.phase) % self.span, (self.phase - ms) % self.span) > 50:
            self.clear()
            self.phase = ms % self.span
        self.end = end
        lost = [i for i, c in self.chunks.items() if self.late(i, c)] if 0 < self.pre < 20_000 else []
        if lost:
            self.pre = min(20_000, self.pre * 2.6)  # опорные кадры реже, чем думали
            for i in lost:
                self.chunks.pop(i).stop()
        d, k = direction or 1, self.slot(ms)
        for i in [i for i in self.chunks if not -2 <= (i - k) * d <= 3]:
            self.chunks.pop(i).stop()
        running = sum(not c.done for c in self.chunks.values())
        for i in (k, k + d, k + 2 * d, k - d, *([k + 3 * d] if self.key[3] else [])):
            if i in self.chunks or i < 0 or i * self.span + self.phase >= end:
                continue
            if i != k and (running >= MAX_RUNNING or not any(c.done for c in self.chunks.values())):
                break  # сначала нужный отрезок, чтобы он был готов как можно быстрее
            start = i * self.span + self.phase if self.grab else max(0, i * self.span - 5)
            self.chunks[i] = Chunk(self.command(start), start - (0 if self.grab else min(self.pre, start)), self.size())
            running += 1

    def slot(self, ms):
        return round((ms - self.phase) / self.span) if self.grab else int(ms // self.span)

    def late(self, i, chunk):
        """Начало отрезка потерялось: ffmpeg встал на опорный кадр уже после него."""
        first = chunk.frames[0][0] if chunk.frames else None
        if first is None and chunk.done and not chunk.failed and i > 0 and not self.grab:
            return (i + 1) * self.span < self.end - 1000
        return i > 0 and not self.grab and first is not None and first > i * self.span + 2.5 * max(self.key[3], self.key[4])

    def find(self, ms):
        """Кадр, который виден в момент ms, или None, если он ещё не готов."""
        if self.key is None:
            return None
        k = self.slot(ms)
        chunk = self.chunks.get(k)
        if chunk is None:
            return None
        if self.grab:
            return chunk.frames[0] if chunk.frames else None
        if self.pre < 20_000 and self.pre and self.late(k, chunk):
            return None
        done, best = chunk.done, None
        for frame in tuple(chunk.frames):
            if frame[0] > ms + 0.6:
                if best:
                    return best
                break
            best = frame
        else:
            if not done:
                return None
        if best is None and k - 1 in self.chunks and self.chunks[k - 1].done and self.chunks[k - 1].frames:
            best = self.chunks[k - 1].frames[-1]
        return best

    def nearest(self, a, b, at):
        """Готовый кадр между a и b, ближайший к at: лучше показать его, чем стоять на месте."""
        low, high = min(a, b), max(a, b)
        ready = [f for i, c in self.chunks.items() if not self.pre or not self.late(i, c) for f in tuple(c.frames) if low < f[0] < high]
        return min(ready, key=lambda f: abs(f[0] - at), default=None)

    def picture(self, frame):
        ms, data = frame
        out = QVideoFrame(self.format)
        if not out.map(QVideoFrame.MapMode.WriteOnly):
            return None
        row, h = len(data) * 2 // 3 // self.format.frameHeight(), self.format.frameHeight()
        src = ctypes.addressof(ctypes.c_char.from_buffer(data))
        for plane, rows in ((0, h), (1, h // 2)):
            dst, stride = int(out.bits(plane)), out.bytesPerLine(plane)
            if stride == row:
                ctypes.memmove(dst, src, row * rows)
            else:
                for y in range(rows):
                    ctypes.memmove(dst + y * stride, src + y * row, row)
            src += row * rows
        out.unmap()
        out.setStartTime(int(ms * 1000))
        out.setEndTime(int((ms + self.key[4]) * 1000))
        return out

    def clear(self):
        self.stop_stream()
        for c in self.chunks.values():
            c.stop()
        self.chunks = {}
