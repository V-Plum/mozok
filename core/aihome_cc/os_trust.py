"""Чи не може хтось інший підмінити код, який запускає ядро (AH-321, Linux).

Агенти живуть під власним користувачем, і межа тримається, доки ядро не виконує нічого з місць, куди вони можуть писати:
скриптів дому, плагінів, команд завдань. Теку чи файл може змінити той, хто володіє ним або будь-якою текою над ним, і
той, кому це дозволяють права. Свої тут — root і користувач ядра.
"""
from __future__ import annotations
import os
import pathlib
import stat

MAX_FILES = 50_000


def _loose(st: os.stat_result, parent: bool) -> bool:
    if st.st_uid not in (0, os.getuid()):
        return True
    if st.st_mode & stat.S_IWOTH and not (parent and st.st_mode & stat.S_ISVTX):      # /tmp: чуже там не перейменувати
        return True
    return bool(st.st_mode & stat.S_IWGRP) and st.st_gid not in (0, os.getgid())


def problem(path: pathlib.Path | str) -> str:
    """Перше місце, яке може змінити хтось інший, у файлі чи в теці з усім умістом; порожньо — все гаразд.
    Прочитати не вдалося — теж проблема: чого не перевірено, тому не віримо."""
    top = pathlib.Path(path).absolute()
    try:
        for start in {top, top.resolve(strict=True)}:                 # посилання може вести в чужу теку
            for p in start.parents:
                if _loose(p.stat(), True):
                    return str(p)
        seen, queue = 0, [top.resolve()]
        while queue:
            p = queue.pop()
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                target = p.resolve(strict=False)
                if target.is_relative_to(top.resolve()) or not target.exists():
                    continue                                          # сама ціль тут-таки, її буде перевірено
                why = _chain(target)
                if why:
                    return why
                continue
            if _loose(st, False):
                return str(p)
            seen += 1
            if seen > MAX_FILES:
                return str(top)
            if stat.S_ISDIR(st.st_mode):
                queue += [pathlib.Path(e.path) for e in os.scandir(p)]
    except (OSError, RuntimeError) as e:
        return f"{getattr(e, 'filename', None) or top}"
    return ""


def _chain(target: pathlib.Path) -> str:
    """Ціль посилання назовні: вона сама й теки над нею."""
    if _loose(target.stat(), False):
        return str(target)
    return next((str(p) for p in target.parents if _loose(p.stat(), True)), "")


def programs(defs: list[dict]) -> list[str]:
    """Файли й теки, названі в командах завдань повним шляхом."""
    out = []
    for d in defs:
        for part in (d, d.get("native") if isinstance(d.get("native"), dict) else {}):
            cmd = part.get("command")
            words = cmd if isinstance(cmd, list) else [cmd]
            out += [w for w in [*words, part.get("cwd")] if isinstance(w, str) and w.startswith("/")]
    return list(dict.fromkeys(out))


def refusal(places, commands=()) -> str:
    """Чому агентів не можна пускати поруч із таким кодом; порожньо — можна."""
    for path in [p for p in places if p and os.path.exists(p)]:
        bad = problem(path)
        if bad:
            return f"Mozok запускає код із теки, яку може змінити інший користувач ({bad}). Виправте її права: власник — root або mozok, запис лише йому."
    for path in commands:
        try:
            bad = _chain(pathlib.Path(path).resolve(strict=True))
        except (OSError, RuntimeError):
            continue                                                  # такої програми немає — і запускати нічого
        if bad:
            return f"Mozok запускає код із теки, яку може змінити інший користувач ({bad}). Виправте її права: власник — root або mozok, запис лише йому."
    return ""
