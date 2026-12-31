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
from typing import NamedTuple

LOOK = 2.0                                 # секунд на огляд тек за один виклик хука: не встиг хук — CLI вважає це згодою
READ = 1.5                                 # і стільки ж — на розбір самого виклику
LONG = 4000                                # довшу команду не розбираємо
_WILD = re.compile(r"[*?\[]")
_QUIET = re.compile(r"[ \t]2>[ \t]?/dev/null(?=[ \t]|$)|[ \t]2>&1(?=[ \t]|$)")
_ODD = re.compile("[\r\n\u2018-\u201f]")                   # кілька рядків; «друкарські» лапки PowerShell читає як звичайні
# Слово в лапках: у подвійних «\"» не закриває їх у bash, тож зворотна скісна перед лапкою чи ще однією скісною — не наша мова.
_WORD = re.compile(r"""[ \t]*(?:(?P<sep>&&|\||;)|(?P<opt>--?[\w-]+=)?(?:"(?P<dq>(?:[^"$`\\]|\\(?!["\\]))*)"|'(?P<sq>[^']*)')|(?P<raw>\{\}|\+|\\;(?=[ \t]*$)|[\w.,:=+/*?-]+))(?=[ \t]|$|[;|&])""")
_CMD = re.compile(r"[&<>]|\^\"|\|(?=.*[\s,;=])|[\s,;=].*\|")    # для cmd одинарні лапки — не лапки: усередині могла б початись команда
_ROOTED = re.compile(r"(?<![\w.*?\]\-/\\])[/\\]|^-\w*[/\\]")              # скісна на початку шляху, зокрема відразу після прапорця
_AWAY = re.compile(r"\.\.|[$%`~]|::|^:|\b[a-z]:(?=[\w/\\.*?]|$)|\benv:|(?:^|[/\\])\.[^/\\]*[*?\[]", re.I)      # угору, змінні, диски, корінь git, «.*»
# Програми, що не виконують команд, переданих текстом (тому без sed, awk, less, npm, npx, bun, xargs). python і node складають шлях самі — див. вище.
_READERS = frozenset("""ls dir echo cat more head tail wc sort uniq cut tr jq du stat file tree sha256sum grep egrep fgrep rg findstr find diff type gc
                     get-content select-string get-childitem gci sort-object measure-object copy-item remove-item cp mv rm mkdir touch
                     git gh python python3 py node pytest ruff black""".split())
_GIT = frozenset("add status diff log show grep commit ls-files rm mv push".split())       # без «-c» і псевдонімів: вони виконують команди
_PUSH = frozenset("-u --set-upstream --tags --force-with-lease -q --quiet".split())   # push уміє запускати програму, і git приймає скорочені прапорці
_EXEC = frozenset("cat grep wc head tail ls".split())                                 # що може запускати find
_RUNS = {"rg": re.compile(r"--(?:pre|hostname)"), "sort": re.compile(r"--co"), "git": re.compile(r"-\w*O|--op|--ex|--rec|--textconv")}   # прапорці, що запускають програму
_SEARCH = {"grep": "rnRiIEFGPwxlLcoshHvqa", "egrep": "rnRiIwxlLcoshHvqa", "fgrep": "rnRiIwxlLcoshHvqa", "rg": "niIFPwxlcoNHvqsS"}    # прапорці без значення
_TEXT = re.compile(r"""(?<=[ \t])(-m|--message|--body)[ \t]"\$\(cat <<'(\w+)'\n([^\r]*?)\n\2\n[ \t]*\)"(?=[ \t]|$|[;&|])""")
_START = re.compile(r"""^[ \t]*cd[ \t]+(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([\w./:~-]+))[ \t]*&&(?!&)""", re.I)
_FOLDER = re.compile(r"^(?:[a-z]:[\\/]|/|\./)?(?:[\w-][\w .~+-]*[\\/])*[\w-][\w .~+-]*[\\/]?$", re.I)


class Word(NamedTuple):
    text: str
    quoted: bool


def _parse(command: str) -> tuple[list[list[Word]], set[str]] | None:
    """Команда простими словами: (частини, роздільники). None — є щось, чого ми не розуміємо."""
    if len(command) > LONG or _ODD.search(command):
        return None
    text, at, parts, seps = _QUIET.sub(" ", command).strip(" \t"), 0, [[]], set()
    text = re.sub(r"(?<![\\;]);$", "", text)
    while at < len(text):
        m = _WORD.match(text, at)
        if not m or m["sq"] and (_CMD.search(m["sq"]) or m["sq"].count('"') % 2):
            return None
        at = m.end()
        if m["sep"]:
            seps.add(m["sep"])
            parts.append([])
        else:
            body = next(x for x in (m["dq"], m["sq"], m["raw"]) if x is not None)
            parts[-1].append(Word((m["opt"] or "") + body.replace("\\;", ";") if m["raw"] else (m["opt"] or "") + body, m["raw"] is None and not m["opt"]))
    return (parts, seps) if all(parts) else None


def _plain(command: str) -> str:
    """Повідомлення коміту чи PR у дослівному вигляді (`-m "$(cat <<'EOF' … EOF)"`) — текст, а не шлях: замінити його словом.
    Лише якщо вся решта команди — git і gh."""
    if "<<'" not in command or len(command) > 60000 or command.count("<<") > 4:
        return command
    out = command
    while m := _TEXT.search(out):
        # Усе перед текстом має читатись само: інакше ми всередині чужих лапок, і «текст» — насправді команди.
        # Рядок-кінцівка всередині закінчив би його раніше.
        if not _parse(out[:m.start()]) or m[2] in m[3].split("\n"):
            return command
        out = f"{out[:m.start()]}{m[1]} text{out[m.end():]}"
    got = _parse(out)
    return out if got and all(p[0].text in ("git", "gh") for p in got[0]) else command


def starts_in(command: str) -> tuple[str, str]:
    """«cd тека && решта» → (тека, решта). Далі дозволено лише «&&» і «|»: після «;» оболонка могла б лишитись у старій теці."""
    m = _START.match(command)
    folder = next((x for x in m.groups() if x), "") if m else ""
    if not folder or not _FOLDER.match(folder) or re.search(r"[ .](?:[\\/]|$)|(?<!\w)~|~(?!\d)", folder.removeprefix("./")):
        return "", _plain(command)
    left = _plain(command[m.end():])
    rest = _parse(left)
    return (folder, left) if rest and rest[1] <= {"&&", "|"} else ("", command)


def _pattern(words: list[Word]) -> int:
    """Номер слова, яке для grep і rg — зразок тексту, а не шлях (0 — не певні)."""
    flags = _SEARCH.get(words[0].text.lower())
    if not flags:
        return 0
    simple = re.compile(rf"-[{flags}]+|--(?:include|exclude|exclude-dir)=.*")
    first = next((i for i, w in enumerate(words) if i and (w.quoted or not w.text.startswith("-"))), 0)
    known = all(simple.fullmatch(w.text) for w in words[1:] if w.text.startswith("-"))      # «-e», «-f», «--files» міняють роль слова
    return first if first and known and words[first].quoted and not words[first].text.startswith("-") and '"' not in words[first].text else 0      # PowerShell 5.1 ділить слово за внутрішніми лапками


def _safe(words: list[Word]) -> bool:
    """Відома програма, яка не виходить із теки й не запускає нічого стороннього."""
    prog, rest = words[0].text.lower(), [w.text for w in words[1:]]
    if prog not in _READERS or prog in _RUNS and any(_RUNS[prog].match(w) for w in rest):
        return False
    if prog == "git" and (not rest or rest[0] not in _GIT):
        return False
    if prog == "git" and rest[0] == "push" and any(w.startswith("-") and w not in _PUSH for w in rest):
        return False
    if prog == "gh" and (rest[:1] not in (["pr"], ["issue"]) or rest[1:2] not in (["create"], ["comment"], ["edit"])):
        return False
    if prog == "find" and any(w in ("-exec", "-execdir", "-ok", "-okdir") and (rest[i + 1:i + 2] or [""])[0] not in _EXEC for i, w in enumerate(rest)):
        return False
    skip = _pattern(words)
    return not any(away(w.text) for i, w in enumerate(words) if not skip or i != skip)


def stays(command: str) -> bool:
    """Чи доведено з тексту, що команда не виходить із робочої теки."""
    got = _parse(command)
    return bool(got) and all(_safe(p) for p in got[0])


def away(word: str) -> bool:
    """Чи може це слово вести за межі теки. Дивимось і без лапок та скісних: програма могла б зняти їх сама."""
    return bool(_AWAY.search(word) or _ROOTED.search(word) or _AWAY.search(re.sub(r"[\"'\\]", "", word)))


def _names(words: list[Word]) -> bool:
    texts = [w.text for w in words]
    if any("/" in w or "\\" in w for w in texts if _WILD.search(w)):
        return False
    if texts[0].lower() == "git":                  # лише без прапорців, що показують вміст (add -p, status -v)
        return len(texts) > 1 and texts[1] in ("add", "status") and all(not w.startswith("-") or w in ("-A", "-s", "--short", "--") for w in texts[2:])
    return texts[0].lower() in ("ls", "dir", "echo")


def names_only(command: str) -> bool:
    """Чи вся команда лише друкує назви й нікому їх не передає."""
    got = _parse(command)
    return bool(got) and "|" not in got[1] and all(_names(p) for p in got[0])


def text_only(command: str, rest: str) -> bool:
    """Коміт чи PR, де зірочка була лише в тексті повідомлення: rest — команда, у якій _plain той текст замінив."""
    return not command.endswith(rest) and not re.search(r"[*?\[{]", rest) and stays(rest)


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
            self.until += time.monotonic() - began             # огляд теки часу на розбір не забирає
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
