"""Вікно тиші: свідомий перезапуск, під час якого вартовий мовчить (self — цей комп'ютер, ha — Home Assistant).

Дім може мати власне вікно (extensions.quiet), про яке знають і його скрипти; без нього — файл у теці стану.
"""
from __future__ import annotations
import json
import time

from . import generic_watch
from .extensions import ext


def start(which: str, minutes: float) -> None:
    """Виняток — вікно не ввімкнулось, і перезапуск починати не можна."""
    if ext.quiet is not None:
        ext.quiet.set(which, minutes)
    else:
        generic_watch.set_quiet(which, time.time() + minutes * 60)


def left(which: str) -> float:
    """Скільки секунд іще триває вікно (0 — його немає)."""
    if ext.quiet is not None:
        try:
            return max(0.0, float(ext.quiet.left(which) or 0))
        except Exception:                    # noqa: BLE001 — не прочитали: вважаємо, що тиші немає
            return 0.0
    try:
        return max(0.0, float(json.loads(generic_watch.QUIET_FILE.read_text(encoding="utf-8")).get(which + "_until") or 0) - time.time())
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0
