"""Шляхи Linux у запобіжнику агентів (AH-316): інші імена того самого місця й теки, названі без урахування регістру.

Запобіжник порівнює шляхи малими літерами. У Linux теки «Proj» і «proj» різні, тож прочитати теку за таким шляхом можна
лише знайшовши її справжню назву (або кілька). Модуль не має залежностей: хук запускає запобіжник файлом.
"""
from __future__ import annotations
import functools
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


@functools.lru_cache(maxsize=4096)
def _names(folder: str) -> tuple[str, ...] | None:
    try:
        return tuple(os.listdir(folder))
    except OSError:
        return None


def forget() -> None:
    """Перед кожним викликом теки читаємо наново: між викликами агент міг їх створити."""
    _names.cache_clear()
    folders.cache_clear()


@functools.lru_cache(maxsize=4096)
def folders(where: str) -> tuple[str, ...]:
    """Справжні теки за шляхом, у якому регістр загублено: жодної, одна або кілька («Proj» і «proj»)."""
    if where in ("", "/"):
        return ("/",)
    parent, name = os.path.split(where.rstrip("/"))
    found = []
    for up in folders(parent):
        names = _names(up)
        if names is None:                  # перелік закритий, але ввійти в теку за точною назвою ще можна
            names = (name,)
        found += [os.path.join(up, n) for n in names if n.lower() == name.lower()]
    return tuple(f for f in found if os.path.isdir(f))
