"""Псевдотермінал для сесій агентів (AH-316): ConPTY у Windows (pywinpty), pty у Linux (ptyprocess).

Обидва пакети мають той самий вигляд: read, write, setwinsize, isalive, terminate, pid, exitstatus.
"""
from __future__ import annotations
import os
import queue
import threading


def spawn(argv: list[str], cwd: str | None, env: dict, rows: int, cols: int):
    if os.name == "nt":
        from winpty import PtyProcess
        return PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols))
    return _posix().spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols))


def _posix():
    from ptyprocess import PtyProcessUnicode

    class Pty(PtyProcessUnicode):
        def __init__(self, pid, fd):
            super().__init__(pid, fd, codec_errors="replace")      # байт не в UTF-8 — ще не кінець сесії
            self._typed: queue.Queue = queue.Queue()
            threading.Thread(target=self._type, daemon=True, name="pty-write").start()

        def _type(self):
            """Програма, що не читає ввід, зупиняє запис: чекає цей потік, а не цикл подій з усіма сесіями."""
            while (text := self._typed.get()) is not None:
                try:
                    super().write(text.encode("utf-8", "replace").decode())      # половина емоджі — не привід оглухнути
                except (OSError, ValueError):       # сесія скінчилась
                    return

        def write(self, s):
            self._typed.put(s)

        def close(self, force=True):
            self._typed.put(None)
            super().close(force)

        def read(self, size=1024):
            while True:                     # розрізаний посередині символ дає порожній рядок: чекаємо решту
                text = super().read(size)
                if text:
                    return text
    return Pty


def done(proc) -> None:
    """Сесія скінчилась: віддати канал і потік запису. У Windows це робить сам winpty."""
    if os.name != "nt":
        proc.close()


def exit_code(proc) -> int | None:
    """Код виходу; процес, зупинений сигналом, — від'ємний номер сигналу, як у subprocess."""
    signal = getattr(proc, "signalstatus", None)
    return proc.exitstatus if proc.exitstatus is not None or not signal else -signal
