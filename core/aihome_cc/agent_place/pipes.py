"""Канали процесу агента на боці ядра (AH-321): читання й запис, які не можуть зависнути.

Інший кінець каналу тримає чужий користувач: він може мовчати, не читати й не закривати його, хоч процес уже «зупинено».
Тому ядро ніколи не чекає в системному виклику: кожне очікування — poll разом із прапорцем кінця, який ставить саме ядро.
"""
from __future__ import annotations
import os
import select
import threading
import time

MAX_LINE = 100 * 2 ** 20             # байтів в одному рядку: повідомлення з десятьма знімками має пройти
WRITE = 30.0                         # с, за які агент має забрати рядок
LEFT = 2 ** 20                       # байтів, що могли лишитись у каналі після кінця процесу
CHUNK = 4096                         # стільки канал, готовий до запису, приймає без очікування (PIPE_BUF)


class End:
    """Прапорець «процесу кінець» для всіх каналів одразу. dropped — нас уже не цікавить і те, що лишилось у каналах."""

    def __init__(self):
        self.fd = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
        self.over = self.dropped = False

    def set(self, dropped: bool = False) -> None:
        self.over, self.dropped = True, self.dropped or dropped
        os.eventfd_write(self.fd, 1)

    def __del__(self):
        os.close(self.fd)


class _End:
    def __init__(self, fd: int, end: End):
        os.set_blocking(fd, False)
        self._fd, self._end, self._lock = fd, end, threading.Lock()

    def _shut(self) -> None:
        fd, self._fd = self._fd, -1
        if fd >= 0:
            os.close(fd)

    def __del__(self):
        self._shut()

    def _ready(self, event: int, timeout: float | None) -> bool:
        """Чи можна діяти. False — процесу кінець або час вийшов."""
        p = select.poll()
        p.register(self._fd, event)
        if not self._end.over:
            p.register(self._end.fd, select.POLLIN)
        return any(fd == self._fd for fd, _ in p.poll(None if timeout is None else max(0.0, timeout) * 1000))


class Reader(_End):
    """Вивід процесу: рядками (iter) або весь (read)."""

    def __init__(self, fd: int, end: End, too_long):
        super().__init__(fd, end)
        self._buf, self._left, self._too_long = bytearray(), LEFT, too_long

    def _shut(self) -> None:
        super()._shut()
        self._too_long = None                 # воно тримає процес, а процес — нас: без цього канали чекали б на збирач сміття

    def _endless(self) -> None:
        if self._too_long is not None:
            self._too_long()
        self._buf.clear()
        self._shut()

    def _more(self) -> bool:
        """Дочитати, що є. False — кінець."""
        while self._fd >= 0 and not self._end.dropped:
            over = self._end.over
            if not self._ready(select.POLLIN, 1.0 if over else None):
                if over:
                    break                     # процесу немає, і канал порожній, хоч хтось його й тримає
                continue
            try:
                data = os.read(self._fd, 65536)
            except BlockingIOError:
                continue
            except OSError:
                break
            if over:
                self._left -= len(data)
            if not data or self._left < 0:
                break
            self._buf += data
            return True
        self._shut()
        return False

    @staticmethod
    def _text(raw) -> str:
        return raw.decode("utf-8", "replace").replace("\r\n", "\n")

    def __iter__(self):
        return self

    def __next__(self) -> str:
        with self._lock:
            seen = 0
            while (at := self._buf.find(b"\n", seen)) < 0:
                seen = len(self._buf)
                if seen >= MAX_LINE:
                    self._endless()
                    raise StopIteration
                if not self._more():
                    if not self._buf:
                        raise StopIteration
                    at = len(self._buf) - 1
                    break
            if at > MAX_LINE:
                self._endless()
                raise StopIteration
            line = self._text(self._buf[:at + 1])
            del self._buf[:at + 1]
            return line

    def read(self, limit: int) -> str:
        """До кінця, але не більше limit байтів; довше — процес зупинено."""
        with self._lock:
            while len(self._buf) <= limit and self._more():
                pass
            out = self._text(self._buf[:limit])
            if len(self._buf) > limit:
                self._endless()
            return out


class Writer(_End):
    """Ввід процесу. Не забрав рядок вчасно — процес зупинено: до недописаного рядка приклеївся б наступний."""

    def __init__(self, fd: int, end: End, stuck):
        super().__init__(fd, end)
        self._stuck = stuck

    def _shut(self) -> None:
        super()._shut()
        self._stuck = None

    def write(self, text: str, timeout: float | None = None) -> None:
        raw, end = memoryview(text.encode("utf-8", "replace")), time.monotonic() + (WRITE if timeout is None else timeout)
        with self._lock:
            while raw:
                if self._fd < 0 or self._end.over or not self._ready(select.POLLOUT, end - time.monotonic()) or self._end.over:
                    if self._stuck is not None:
                        self._stuck()
                    self._shut()
                    raise BrokenPipeError("Агент не забирає повідомлення.")
                try:
                    raw = raw[os.write(self._fd, raw[:CHUNK]):]
                except BlockingIOError:
                    continue

    def flush(self) -> None:
        pass

    def close(self) -> None:
        with self._lock:
            self._shut()
