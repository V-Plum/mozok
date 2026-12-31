"""Написання шляхів у Linux для запобіжника агентів (AH-316): інші імена того самого місця й слова так, як їх читає sh.

Модуль не має залежностей: хук запускає запобіжник файлом. Тут жодних циклів «доки не зміниться»: хук, що не встиг
відповісти, CLI вважає згодою.
"""
from __future__ import annotations
import os
import posixpath
import re

_PROC = re.compile(r"^(?:/proc/[^/]+/(?:task/[^/]+/)?root(?=/|$))+", re.I)
_PROC_CWD = re.compile(r"^/proc/(?:self|thread-self)/cwd(?=/|$)", re.I)
_GLUED = re.compile(r"^$|^-\w+$|[@:\[\-]$|^\w+://$")      # початок слова, «-f/x», «@/x», «x:/y», «file:///x»
_ENDS = r"\s`;|&()<>=,"


def _home() -> str:
    return os.path.realpath(os.path.expanduser("~")).rstrip("/")


def command(text: str) -> str:
    """Команда так, як її прочитає sh: без скісних екранування й лапок («"$HOME"/x», «a"b"»), з домашньою текою замість «~», $HOME і голого «cd»."""
    home = _home()
    text = re.sub(r"\\\r?\n", "", text)
    text = re.sub(r"\\(.)", r"\1", text)
    text = re.sub(r"\$(?:HOME\b|\{HOME\})", lambda _: home, text)
    text = re.sub(r"\$\{PWD\}", "$PWD", text)
    text = re.sub(r"[\"']", "", text)
    text = re.sub(r"((?:^|[;&|\n(])[ \t]*cd)(?:[ \t]+-[\w-]+)*[ \t]*(?=[;&|\n)]|$)", lambda m: f"{m[1]} {home} ", text)
    return re.sub(rf"(?<![^{_ENDS}:])~(?=/|$|[\s;|&)])", lambda _: home, text)


def as_is(text: str) -> str:
    """Той самий текст, де «\\» лишається межею тек, крім екранованого шаблона: «\\*.json» — не «/*.json»."""
    return re.sub(r"\\(?=[*?\[{])", "", text)


def _tilde(text: str) -> str:
    if text == "~" or text.startswith("~/"):
        return _home() + text[1:]
    return posixpath.expanduser(text) if text.startswith("~") else text


def path(text: str, cwd: str = "") -> str:
    """Повний шлях одним записом: «//x», «/./x», «/proc/self/root/x», «/proc/self/cwd/x», «~/x», «$PWD/x», «x» — від cwd."""
    t = re.sub(r"^\$pwd(?=/|$)", lambda _: cwd or "$pwd", _tilde(text), flags=re.I)
    if not t.startswith("/"):
        if not cwd:
            return t
        t = cwd.rstrip("/") + "/" + t
    # Спершу посилання /proc, і лише тоді «..»: «/proc/self/cwd/..» — тека над робочою, а не /proc/self.
    t = _PROC.sub("", re.sub(r"/(?:\.?/)+", "/", t))
    at = _PROC_CWD.match(t)
    if at and cwd:
        t = cwd + t[at.end():]
    t = posixpath.normpath("/" + t.lstrip("/"))
    return posixpath.normpath("/" + _PROC.sub("", t).lstrip("/"))


def written(command_text: str, folder: str) -> list[str]:
    """Усі місця, де теку названо дослівно, — зокрема з пробілом у назві чи приклеєну до іншого слова («-f/x», «@/x», «file:///x»)."""
    if not folder or folder == "/":
        return []
    low, out = command_text.lower(), []
    for m in re.finditer(re.escape(folder) + rf"(?:/[^{_ENDS}:\]}}]*)?(?=[{_ENDS}:\]}}]|$)", low):
        before = re.search(rf"[^{_ENDS}]*$", low[max(0, m.start() - 200):m.start()])[0]
        if _GLUED.search(before):          # інакше це середина довшого шляху: «проєкт/data/state»
            out.append(m.group())
    return out
