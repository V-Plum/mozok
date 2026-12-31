"""Навантаження комп'ютера, на якому працює ядро: процесор, пам'ять, диск — Windows і Linux (AH-316)."""
from __future__ import annotations
import ctypes
import os
import shutil

from . import paths


class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]


class _MEM(ctypes.Structure):
    _fields_ = [("len", ctypes.c_uint32), ("load", ctypes.c_uint32), ("total", ctypes.c_uint64), ("avail", ctypes.c_uint64),
                ("a", ctypes.c_uint64), ("b", ctypes.c_uint64), ("c", ctypes.c_uint64), ("d", ctypes.c_uint64), ("e", ctypes.c_uint64)]


def _cpu_windows():
    """(простій, усього) — лічильники від запуску системи."""
    idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
        return None
    n = lambda f: (f.hi << 32) | f.lo    # noqa: E731
    return n(idle), n(kern) + n(user)


def _mem_windows():
    """(зайнято у відсотках, усього байтів)"""
    m = _MEM()
    m.len = ctypes.sizeof(_MEM)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return float(m.load), int(m.total)
    return None


def cpu_of(stat: str):
    """Рядок «cpu» з /proc/stat: user nice system idle iowait irq softirq steal; guest уже враховано в user."""
    n = [int(x) for x in stat.split("\n", 1)[0].split()[1:9]]
    return n[3] + (n[4] if len(n) > 4 else 0), sum(n)


def mem_of(meminfo: str):
    """MemAvailable — оцінка самого ядра Linux: кеш файлів, який можна віддати, зайнятою пам'яттю не є."""
    rows = {k: int(v.split()[0]) * 1024 for k, _, v in (x.partition(":") for x in meminfo.splitlines()) if v.split()}
    total = rows["MemTotal"]
    return round(100 * (1 - rows["MemAvailable"] / total), 1), total


def _read(path: str) -> str:
    with open(path, encoding="ascii", errors="replace") as f:
        return f.read()


def _disk() -> str:
    """Який диск показувати: у Windows — системний, на сервері — той, де лежать дані Mozok."""
    return os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else str(paths.DATA)


def machine_sample(prev=None):
    """(зразок, лічильники) — частка процесора між двома викликами, пам'ять і диск зараз."""
    out = {"cpu": None, "mem": None, "mem_total": None, "disk": None, "disk_free": None, "disk_total": None}
    cur = None
    nt = os.name == "nt"
    try:
        cur = _cpu_windows() if nt else cpu_of(_read("/proc/stat"))
        if cur and prev and cur[1] > prev[1]:
            busy = 100 * (1 - (cur[0] - prev[0]) / (cur[1] - prev[1]))
            out["cpu"] = round(busy if nt else min(100.0, max(0.0, busy)), 1)      # iowait у Linux може й зменшитись
        mem = _mem_windows() if nt else mem_of(_read("/proc/meminfo"))
        if mem:
            out["mem"], out["mem_total"] = mem
    except (AttributeError, OSError, ValueError, IndexError, KeyError, ZeroDivisionError):
        pass
    try:
        du = shutil.disk_usage(_disk())
        out["disk"], out["disk_free"], out["disk_total"] = round(100 * du.used / du.total, 1), du.free, du.total
    except (OSError, ZeroDivisionError):
        pass
    return out, cur
