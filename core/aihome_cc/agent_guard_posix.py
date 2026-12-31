"""Написання шляхів у Linux для запобіжника агентів (AH-316): інші імена того самого місця й слова так, як їх читає sh.

Модуль не має залежностей: хук запускає запобіжник файлом.
"""
from __future__ import annotations
import os
import re

_PROC = re.compile(r"^/proc/[^/]+/(?:task/[^/]+/)?root(?=/|$)", re.I)
_PROC_CWD = re.compile(r"^/proc/(?:self|thread-self)/cwd(?=/|$)", re.I)


def _home() -> str:
    return os.path.expanduser("~").rstrip("/")


def command(text: str) -> str:
    """Команда так, як її прочитає sh: без скісних екранування й лапок («"$HOME"/x», «a"b"»), з домашньою текою замість «~» і $HOME."""
    text = re.sub(r"\\\r?\n", "", text)
    text = re.sub(r"\\(.)", r"\1", text)
    text = re.sub(r"\$(?:HOME\b|\{HOME\})", lambda _: _home(), text)
    text = re.sub(r"[\"']", "", text)
    return re.sub(r"(?<![^\s`;|&()<>=,:])~(?=/|$|[\s;|&)])", lambda _: _home(), text)


def path(text: str, cwd: str = "") -> str:
    """Один запис для «//x», «/./x», «/proc/self/root/x», «/proc/self/cwd/x» і «~/x»."""
    t = _home() + text[1:] if text == "~" or text.startswith("~/") else text
    if not t.startswith("/"):
        return t
    while True:
        # Спершу посилання /proc, і лише тоді «..»: «/proc/self/cwd/..» — тека над робочою, а не /proc/self.
        t = re.sub(r"/(?:\.?/)+", "/", t)
        short = os.path.normpath("/" + _PROC_CWD.sub(lambda _: cwd or "/proc/self/cwd", _PROC.sub("", t)).lstrip("/"))
        if short == t:
            return t
        t = short
