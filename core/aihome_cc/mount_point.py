"""Під яким сховищем лежить тека (AH-319): у Linux непід'єднаний диск — звичайна порожня тека на системному диску.

Копія, записана туди, лежала б поруч з оригіналом, а Mozok казав би, що все гаразд. Тож копія запам'ятовує, під чим
лежала її тека, і вдруге на інше місце не пише. У Windows диска чи мережевої теки без з'єднання просто немає.
"""
from __future__ import annotations
import os


def of(path) -> str:
    """Точка під'єднання над текою; у Windows — порожньо."""
    if os.name == "nt":
        return ""
    at = os.path.realpath(path)
    while not os.path.ismount(at) and at != os.path.dirname(at):
        at = os.path.dirname(at)
    return at


def lost(path, before) -> bool:
    """Чи лежала тека під іншим сховищем, ніж тепер. Раніше не записано — невідомо, отже ні."""
    return bool(before) and before != "/" and before != of(path)
