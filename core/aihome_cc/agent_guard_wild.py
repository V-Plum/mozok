"""Шаблони з зірочкою в запобіжнику агентів (AH-304): чи дістане такий шаблон файл із ключами Mozok.

Широкий шаблон (`*`, `*.yaml`, `***` у тексті) сам нічого не означає, тож дивимось, що справді лежить у теці. Шаблон, який
називає ключ (`secrets.loc*`), — відмова й тоді, коли файла поруч немає. Тека, якої не знаємо (`$DIR/*`, шлях без робочої
теки), — відмова за самою назвою. Шляхи сюди приходять уже розв'язаними: прямі скісні, малі літери.
"""
from __future__ import annotations
import fnmatch
import os
import re

BUDGET = 20000                             # стільки записів тек переглядаємо: хук має вкластись у свій час; не вистачило — відмова
_CARD = re.compile(r"\[[^\]]*\]|[*?\[\]{}]")
_ABSOLUTE = re.compile(r"^(?:[a-z]:)?/")
_UNKNOWN = re.compile(r"[$%`]|(?:^|/)~")      # тильда посеред назви — звичайне коротке ім'я Windows (RUNNER~1)
# Команда, що йде вглиб тек: там шаблон без скісної («-name *.yaml», «-g *.yaml», «cp -r *») дістає й файли в підтеках.
_DEEP = re.compile(r"\b(?:find|fd|rg|tree|tar|zip|7z|robocopy|xcopy|r?glob|walk|scandir)\b|(?:^|\s)-[a-z]*r[a-z]*\b|--dereference|recurs|(?:^|\s)/[se]\b|\*\*", re.I)


def _says(text: str) -> str:
    """Що шаблон каже словами: без зірочок і без закінчення назви («*.yaml» не каже нічого)."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\.[a-z0-9]*$", "", _CARD.sub("", text)))


def _known(path: str) -> bool:
    return bool(_ABSOLUTE.match(path)) and not _UNKNOWN.search(path)


def _fits(parts: list[str], target: list[str]) -> bool:
    """Збіг за теками, як в оболонці: зірочка не перетинає «/», «**» — будь-яка глибина."""
    if not parts:
        return not target
    if parts[0] == "**":
        return any(_fits(parts[1:], target[k:]) for k in range(len(target) + 1))
    return bool(target) and fnmatch.fnmatchcase(target[0], parts[0]) and _fits(parts[1:], target[1:])


def reaches(path: str, targets: list[str]) -> bool:
    """Чи підпадає під шаблон хоч один із цих шляхів. Шаблон зі словами («*api_tok*», «*/state/*») може належати й пошуку
    (find -path, rg -g), а там зірочка перетинає теки, — тож для нього збіг ширший."""
    first = _CARD.search(path)
    tail = path[first.start():] if first else path
    if not _known(path) or len(_says(tail)) >= 3:
        if any(fnmatch.fnmatchcase(t, path) for t in targets):
            return True
    return any(_fits(path.split("/"), t.split("/")) for t in targets)


def deep(command: str) -> bool:
    return bool(_DEEP.search(command))


def places(name: str, folders, below: bool) -> list[str]:
    """Де шаблон без тек («*.yaml») може шукати: у кожній із цих тек, а якщо команда йде вглиб — і нижче."""
    return [f"{f.rstrip('/')}/{mid}{name}" for f in folders for mid in (("", "**/") if below else ("",))]


def _entries(folder: str, left: list[int]) -> list[tuple[str, bool]]:
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                left[0] -= 1
                if left[0] < 0:
                    raise OverflowError
                try:
                    out.append((e.name, e.is_dir()))
                except OSError:
                    out.append((e.name, False))
    except OSError:                        # теки немає або не читається: агент — той самий користувач, він теж нічого не дістане
        if os.name != "nt":                # шлях тут малими літерами, тож поза Windows «немає» ще нічого не означає
            raise OverflowError from None
    return out


def _lies(folder: str, parts: list[str], names: tuple, left: list[int]) -> bool:
    here, rest = parts[0], parts[1:]
    if here == "**":
        if _lies(folder, rest or ["*"], names, left):
            return True
        return any(_lies(f"{folder}/{n}", parts, names, left) for n, d in _entries(folder or "/", left) if d)
    if not rest:
        return any(n.lower() in names and fnmatch.fnmatchcase(n.lower(), here) for n, _ in _entries(folder or "/", left))
    if not _CARD.search(here) and os.path.isdir(f"{folder}/{here}"):
        return _lies(f"{folder}/{here}", rest, names, left)
    return any(_lies(f"{folder}/{n}", rest, names, left) for n, d in _entries(folder or "/", left) if d and fnmatch.fnmatchcase(n.lower(), here))


def real(path: str) -> str:
    """Той самий шаблон, але тека перед першою зірочкою — справжня: коротке ім'я (STATE~1) чи посилання веде туди ж."""
    first = _CARD.search(path)
    cut = path.rfind("/", 0, first.start()) if first else -1
    if cut <= 0 or not _known(path[:cut]):
        return path
    try:
        folder = os.path.realpath(path[:cut] + "/").replace("\\", "/").rstrip("/").lower()
    except (OSError, ValueError):
        return path
    return re.sub(r"^//[?.]/", "", folder) + path[cut:]


def names_key(path: str, names: tuple) -> bool:
    """Чи веде шаблон до файла з одним із цих імен, де б він не лежав."""
    last = path.rsplit("/", 1)[-1]
    hit = [n for n in names if fnmatch.fnmatchcase(n, last)]
    if not hit:
        return False
    if len(_says(last)) >= 7 or not _known(path):      # названо сам ключ, або не знаємо, про яку теку мова
        return True
    folder, *parts = path.split("/")
    try:
        return _lies(folder, parts, tuple(hit), [BUDGET])
    except (OverflowError, RecursionError, ValueError):
        return True
