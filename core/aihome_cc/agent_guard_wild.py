"""Коли шаблон із зірочкою в команді агента — звичайна робота, а не дорога до ключів Mozok (AH-304).

Правило запобіжника (agent_guard.py) для шаблонів суворе: усе, під що міг би підпасти файл із ключами, — відмова. Тут лише
винятки з нього, і кожен потребує доведеного, а не припущеного:
  • команда лише показує назви: `ls *`, `echo *`, `git add *`;
  • команда не виходить із робочої теки, і в усій цій теці (з підтеками) ключів немає.
Небезпечного тут не перелічують: оболонка вміє написати «..» десятком способів. Навпаки — розуміємо лише просту команду:
відома програма, прості слова, лапки навколо цілого слова, «&&», «|», «;». Решта (змінні, підстановки, дужки, екранування,
перенаправлення, кілька рядків) винятком не стає. Програма, яка сама складає шлях, запобіжникові не видна ні із зірочкою, ні без неї.
"""
from __future__ import annotations
import os
import re
import time

LOOK = 2.0                                 # секунд на огляд тек за один виклик хука: не встиг хук — CLI вважає це згодою
READ = 1.5                                 # і стільки ж — на розбір самого виклику
LONG = 4000                                # довшу команду не розбираємо
_WILD = re.compile(r"[*?\[]")
_QUIET = re.compile(r"\s2>\s?/dev/null(?=\s|$)|\s2>&1(?=\s|$)")
_WORD = re.compile(r"""[ \t]*(?:(?P<sep>&&|\||;)|(?P<opt>--?[\w-]+=)?(?:"(?P<dq>[^"$`\r\n]*)"|'(?P<sq>[^'\r\n]*)')|(?P<raw>\{\}|\+|[\w.,:=+/*?-]+))(?=[ \t]|$|[;|&])""")
_ROOTED = re.compile(r"(?<![\w.*?\]\-/\\])[/\\]|^-\w*[/\\]")              # скісна на початку шляху, зокрема відразу після прапорця
_AWAY = re.compile(r"\.\.|[$%`~]|::|^:|\b[a-z]:(?=[\w/\\.*?]|$)|\benv:|(?:^|[/\\])\.[^/\\]*[*?\[]", re.I)      # угору, змінні, диски, корінь git, «.*»
_READERS = frozenset("""ls dir echo cat more less head tail wc sort uniq grep egrep fgrep rg findstr find sed awk diff type gc get-content select-string
                     get-childitem gci cp mv rm mkdir touch git python python3 py node bun npm npx cargo pytest ruff black""".split())
_START = re.compile(r"""^\s*cd[ \t]+(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([\w./:~-]+))[ \t]*&&(?!&)""", re.I)
_FOLDER = re.compile(r"^(?:[a-z]:[\\/]|/)?(?:[\w-][\w .~+-]*[\\/])*[\w-][\w .~+-]*[\\/]?$", re.I)


def _parse(command: str) -> tuple[list[list[str]], set[str]] | None:
    """Команда простими словами: (частини, роздільники). None — є щось, чого ми не розуміємо."""
    if len(command) > LONG:
        return None
    text, at, parts, seps = _QUIET.sub(" ", command).strip(" \t"), 0, [[]], set()
    while at < len(text):
        m = _WORD.match(text, at)
        if not m:
            return None
        at = m.end()
        if m["sep"]:
            seps.add(m["sep"])
            parts.append([])
        else:
            body = next(x for x in (m["dq"], m["sq"], m["raw"]) if x is not None)
            parts[-1].append((m["opt"] or "") + body)
    return (parts, seps) if all(parts) else None


def starts_in(command: str) -> tuple[str, str]:
    """«cd тека && решта» → (тека, решта). Далі дозволено лише «&&» і «|»: після «;» оболонка могла б лишитись у старій теці."""
    m = _START.match(command)
    folder = next((x for x in m.groups() if x), "") if m else ""
    if not folder or not _FOLDER.match(folder) or re.search(r"[ .](?:[\\/]|$)|(?<!\w)~|~(?!\d)", folder):
        return "", command
    rest = _parse(command[m.end():])
    return (folder, command[m.end():]) if rest and rest[1] <= {"&&", "|"} else ("", command)


def stays(command: str) -> bool:
    """Чи доведено з тексту, що команда не виходить із робочої теки."""
    got = _parse(command)
    return bool(got) and all(p[0].lower() in _READERS and not any(away(w) for w in p) for p in got[0])


def away(word: str) -> bool:
    """Чи може це слово вести за межі теки."""
    return bool(_AWAY.search(word) or _ROOTED.search(word))


def _names(words: list[str]) -> bool:
    if any("/" in w or "\\" in w for w in words if _WILD.search(w)):
        return False
    if words[0].lower() == "git":                  # лише без прапорців, що показують вміст (add -p, status -v)
        return len(words) > 1 and words[1] in ("add", "status") and all(not w.startswith("-") or w in ("-A", "-s", "--short", "--") for w in words[2:])
    return words[0].lower() in ("ls", "dir", "echo")


def names_only(command: str) -> bool:
    """Чи вся команда лише друкує назви й нікому їх не передає."""
    got = _parse(command)
    return bool(got) and "|" not in got[1] and all(_names(p) for p in got[0])


class Look:
    """Огляд тек за один виклик хука: спільний час і пам'ять про вже переглянуте."""

    def __init__(self, state: str, names: tuple):
        self.names, self.left, self.done = names, LOOK, {}
        self.until = time.monotonic() + READ
        self.state = self._real(state) if state else ""

    @staticmethod
    def _real(path: str) -> str:
        return os.path.normcase(os.path.realpath(path))

    def late(self) -> bool:
        """Розбір виклику затягнувся: далі не думаємо, а відмовляємо."""
        return time.monotonic() > self.until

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
