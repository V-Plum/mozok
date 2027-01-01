"""Процес, який міг пережити ядро (AH-270): упізнати його після перезапуску й дочекатися коду виходу.

Номер процесу система згодом віддає іншому, тому разом із ним пам'ятаємо мить народження: збіглося обоє — це той самий.
"""
from __future__ import annotations
import os
import pathlib
import signal
import time

_QUERY, _TERMINATE, _SYNC, _ALIVE = 0x1000, 0x0001, 0x00100000, 0x102      # 0x102 — WAIT_TIMEOUT: ще працює


def _k32():
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype, k.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.c_void_p] * 4
    k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_ulong]
    k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.GetTickCount64.restype = ctypes.c_ulonglong
    return k


def _born_handle(k, h) -> int | None:
    import ctypes
    t = [ctypes.c_ulonglong() for _ in range(4)]
    return t[0].value if k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)) else None


def _born_posix(pid: int) -> int | None:
    try:
        rest = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()
        return None if rest[0] in ("Z", "X") else int(rest[19])
    except (OSError, IndexError, ValueError):
        return None


def mark(pid: int | None = None) -> dict:
    """Прикмети живого процесу (типово — свого): їх кладуть у файл стану."""
    pid = os.getpid() if pid is None else pid
    if os.name != "nt":
        return {"pid": pid, "born": _born_posix(pid)}
    k = _k32()
    h = k.OpenProcess(_QUERY, False, pid)
    if not h:
        return {"pid": pid, "born": None}
    try:
        return {"pid": pid, "born": _born_handle(k, h)}
    finally:
        k.CloseHandle(h)


class Child:
    """Живий процес, запущений минулим ядром."""

    def __init__(self, pid: int, born: int, handle=None):
        self.pid, self.born, self._h = pid, born, handle

    def wait(self, timeout: float) -> tuple[bool, int | None]:
        """(чи скінчився, код). Код чужого процесу знає лише Windows; у Linux він лишається невідомим."""
        end = time.monotonic() + max(0.0, timeout)
        if self._h is None:
            while _born_posix(self.pid) == self.born:
                if time.monotonic() >= end:
                    return False, None
                time.sleep(0.5)
            return True, None
        import ctypes
        k = _k32()
        while True:                                  # частинами: межа WaitForSingleObject — 49 діб у мілісекундах
            left = end - time.monotonic()
            if k.WaitForSingleObject(self._h, int(min(max(left, 0), 3600) * 1000)) != _ALIVE:
                code = ctypes.c_ulong()
                return True, code.value if k.GetExitCodeProcess(self._h, ctypes.byref(code)) else None
            if left <= 0:
                return False, None

    def kill(self) -> None:
        if self._h is not None:
            _k32().TerminateProcess(self._h, 1)
        elif _born_posix(self.pid) == self.born:
            try:
                os.kill(self.pid, signal.SIGKILL)
            except OSError:
                pass

    def close(self) -> None:
        if self._h is not None:
            _k32().CloseHandle(self._h)
            self._h = None


def find(m) -> Child | None:
    """Процес із цими прикметами, якщо він досі працює. Тримайте його, доки потрібен код виходу."""
    pid, born = (m.get("pid"), m.get("born")) if isinstance(m, dict) else (None, None)
    if any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 for x in (pid, born)):
        return None
    if os.name != "nt":
        return Child(pid, born) if _born_posix(pid) == born else None
    k = _k32()
    try:
        h = k.OpenProcess(_QUERY | _SYNC | _TERMINATE, False, pid)
    except Exception:                                # noqa: BLE001 — число з файла не лягає в номер процесу
        return None
    if not h:
        return None
    if _born_handle(k, h) == born and k.WaitForSingleObject(h, 0) == _ALIVE:
        return Child(pid, born, h)
    k.CloseHandle(h)
    return None


def here(m) -> bool | None:
    """Чи працює досі процес із цими прикметами. None — процес із таким номером є, але придивитись до нього не дають
    (запущений з вищими правами)."""
    pid, born = (m.get("pid"), m.get("born")) if isinstance(m, dict) else (None, None)
    if os.name != "nt" or any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 for x in (pid, born)) or pid >= 2 ** 32:
        return find(m) is not None
    import ctypes
    k = _k32()
    h = k.OpenProcess(_QUERY | _SYNC, False, pid)            # лише подивитись: право зупиняти тут ні до чого
    wait = bool(h)
    if not h and ctypes.get_last_error() == 5:               # чужий або з вищими правами: мить народження буває видно й так
        h = k.OpenProcess(_QUERY, False, pid)
        if not h:
            return None if ctypes.get_last_error() == 5 else False
    if not h:
        return False
    try:
        if _born_handle(k, h) != born:
            return False
        code = ctypes.c_ulong()
        return k.WaitForSingleObject(h, 0) == _ALIVE if wait else bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
    finally:
        k.CloseHandle(h)


def booted() -> float | None:
    """Коли запустився комп'ютер."""
    try:
        up = _k32().GetTickCount64() / 1000 if os.name == "nt" else float(pathlib.Path("/proc/uptime").read_text().split()[0])
        return time.time() - up
    except (OSError, ValueError, IndexError):
        return None
