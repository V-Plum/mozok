"""Один писар на сховище (AH-316): іменований замок, який тримає рівно один процес, доки живий.

Windows — іменований м'ютекс: той самий, що й у старої задачі колектора. Linux — flock на файлі;
система знімає його сама, щойно процес скінчився, тож після збою прибирати нічого.
"""
from __future__ import annotations
import os
import re

from . import paths


def take(name: str, store=None):
    """Замок (тримайте його, доки пишете) або None — його вже тримає інший. Сам замок не вдався — теж замок, порожній:
    збій засобу не привід зупиняти запис історії. store — тека, яку бережемо: у Linux замок лежить у ній самій."""
    try:
        return _windows(name) if os.name == "nt" else _posix(name, store or paths.STATE)
    except Exception:      # noqa: BLE001
        return object()


def release(lock) -> None:
    """Віддати замок, узятий take(): для роботи, що триває хвилини, а не все життя процесу."""
    if hasattr(lock, "close"):
        lock.close()
    elif isinstance(lock, int):
        import ctypes
        ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(lock))


def _windows(name: str):
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype, k.CreateMutexW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    h = k.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:       # ERROR_ALREADY_EXISTS
        k.CloseHandle(ctypes.c_void_p(h))    # інакше ми самі тримали б його живим і після того, як писар скінчився
        return None
    return h or object()


def _posix(name: str, folder):
    import fcntl
    os.makedirs(folder, exist_ok=True)
    f = open(os.path.join(folder, re.sub(r"[^\w\-]+", "_", name) + ".lock"), "a", encoding="ascii")      # файл не видаляємо: інакше замків стало б два
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    except OSError:
        f.close()
        raise
    return f
