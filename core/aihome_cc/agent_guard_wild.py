"""Коли шаблон із зірочкою в команді агента — звичайна робота, а не дорога до ключів Mozok (AH-304).

Правило запобіжника (agent_guard.py) для шаблонів суворе: усе, під що міг би підпасти файл із ключами, — відмова. Тут лише
винятки з нього, і кожен потребує доведеного, а не припущеного:
  • команда лише показує назви: `ls *`, `echo *`, `git add *`;
  • команда не виходить із робочої теки, і в усій цій теці (з підтеками) ключів немає.
Усе, чого звідси не видно (змінна, «..», повний шлях, інша тека, завелика тека), винятком не стає.
Запобіжник дивиться на адреси в тексті виклику. Програма, яка сама складає шлях, йому не видна ні із зірочкою, ні без неї.
"""
from __future__ import annotations
import os
import re
import time

LOOK = 1.2                                 # секунд на огляд тек за один виклик хука: не встиг хук — CLI вважає це згодою
WHOLE = 2.5                                # секунд на весь виклик: далі — відмова
_QUOTES = re.compile("[\"'`^“”‘’\\\\]")
_STRANGE = re.compile(r"[$%`]|::|:\(|(?<![\w])~|\b[a-z]:", re.I)         # змінні, підстановки, диски, корінь git, домашня тека
_ROOTED = re.compile(r"(?<![\w.*?\]\-/\\])[/\\]|(?:^|\s)-\w*[/\\]")         # скісна на початку шляху, зокрема відразу після прапорця
_NULL = re.compile(r"/dev/null\b|(?<=>)\s*nul\b", re.I)
_MOVES = re.compile(r"\b(?:cd|chdir|pushd|popd|sl|(?:set|push|pop)-location)\b", re.I)
_DOWN = re.compile(r"(?:^|(?<=[;&\n]))\s*cd\s+(?![-.]*\s*(?:$|[;&\n]))\w[\w./-]*\s*(?=&&|;|\n|$)", re.I)      # «cd підтека»
_START = re.compile(r"""^\s*cd\s+(?:"([^"$`%*?]+)"|'([^'$`%*?]+)'|([^\s"'$`%*?;&|<>()\\]+))\s*&&""", re.I)
_NAMES = re.compile(r"^\s*(?:ls|dir|echo|git\s+(?:add|status))(?=\s|$)", re.I)
_WILD = re.compile(r"[*?\[]")


def starts_in(command: str) -> tuple[str, str]:
    """«cd тека && решта» → (тека, решта). «&&» означає: не перейшли — решта не виконається. Інакше ("", команда)."""
    m = _START.match(command)
    folder = next((x for x in m.groups() if x), "") if m else ""
    return (folder, command[m.end():]) if folder and ".." not in folder and folder != "-" and not re.search(r"(?<!\w)~|~(?!\d)", folder) else ("", command)


def stays(command: str) -> bool:
    """Чи видно з тексту, що команда не виходить із робочої теки."""
    text = _NULL.sub(" ", command)
    if ".." in _QUOTES.sub("", text) or _STRANGE.search(text) or _ROOTED.search(text):
        return False
    return not _MOVES.search(_QUOTES.sub("", _DOWN.sub(" ", text)))


def names_only(command: str) -> bool:
    """Чи кожна частина команди з шаблоном лише друкує назви (і їх нікому не передають)."""
    if re.search(r"[|`$(){}<%\\^]", command):
        return False
    parts = [p for p in re.split(r"&&|[;&\n\r]", command) if _WILD.search(p)]
    return all(_NAMES.match(p) and not any("/" in w for w in p.split() if _WILD.search(w)) for p in parts)


class Look:
    """Огляд тек за один виклик хука: спільний час і пам'ять про вже переглянуте."""

    def __init__(self, state: str, names: tuple):
        self.names, self.left, self.done = names, LOOK, {}
        self.until = time.monotonic() + WHOLE
        self.state = self._real(state) if state else ""

    @staticmethod
    def _real(path: str) -> str:
        return os.path.normcase(os.path.realpath(path))

    def clean(self, folder: str) -> bool:
        """Чи доведено, що в теці й під нею немає ні ключів, ні теки стану. Не доведено — ні."""
        if not folder or not os.path.isabs(folder):
            return False
        if folder not in self.done:
            began = time.monotonic()
            try:
                self.done[folder] = self._walk(self._real(folder), began + self.left)
            except (OSError, ValueError, RecursionError):
                self.done[folder] = False
            self.left -= time.monotonic() - began
        return self.done[folder]

    def _touches(self, folder: str) -> bool:
        """Тека стану, щось у ній або тека над нею."""
        a, b = folder.rstrip("\\/") + os.sep, self.state.rstrip("\\/") + os.sep
        return bool(self.state) and (a.startswith(b) or b.startswith(a))

    def _walk(self, top: str, until: float) -> bool:
        if not os.path.isdir(top) or self._touches(top):
            return False
        queue, seen = [top], {top}
        while queue:
            with os.scandir(queue.pop()) as it:          # тека не читається — OSError: не доведено
                for e in it:
                    if time.monotonic() > until or e.name.lower() in self.names:
                        return False
                    if e.is_symlink() or e.is_junction():
                        real = self._real(e.path)
                        if os.path.basename(real).lower() in self.names or self._touches(real):
                            return False
                        if os.path.isdir(real) and real not in seen:
                            seen.add(real)
                            queue.append(real)
                    elif e.is_dir():
                        queue.append(e.path)
        return True
