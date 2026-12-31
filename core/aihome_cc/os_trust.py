"""Чи не може хтось інший підмінити код, який запускає ядро (AH-321, Linux).

Агенти живуть під власним користувачем, і межа тримається, доки ядро не виконує нічого з місць, куди вони можуть писати:
скриптів дому, плагінів, команд завдань. Місце може змінити той, хто володіє ним, будь-якою текою чи посиланням на шляху
до нього, і той, кому це дозволяють права. Свої тут — root і користувач ядра.
"""
from __future__ import annotations
import functools
import os
import pathlib
import re
import stat

MAX_FILES = 200_000
FIX = "Виправте її права: власник — root або mozok, запис лише йому."


class Doubt(Exception):
    """Чому цьому коду не можна вірити; текст — для людини."""


def _others_write(path) -> Doubt:
    return Doubt(f"Mozok запускає код із теки, яку може змінити інший користувач ({path}). {FIX}")


@functools.lru_cache(maxsize=64)
def _private_group(gid: int) -> bool:
    """У групі лише root і користувач ядра."""
    import grp
    import pwd
    me = {0, os.getuid()}
    known = {u.pw_name: u.pw_uid for u in pwd.getpwall()}
    try:
        members = {known.get(n, -1) for n in grp.getgrgid(gid).gr_mem}      # невідоме ім'я — чужий
    except KeyError:                          # групи з таким номером немає: чия вона буде, невідомо
        return gid == os.getgid()
    return members <= me and all(u.pw_uid in me for u in pwd.getpwall() if u.pw_gid == gid)


def _check(path: str, st: os.stat_result, parent: bool = False) -> None:
    mode = st.st_mode
    if st.st_uid not in (0, os.getuid()):
        raise _others_write(path)
    if stat.S_ISCHR(mode):                    # /dev/null: писати туди може кожен, а коду там немає
        return
    if stat.S_ISLNK(mode):                    # права посилання нічого не значать, лише його власник і тека, де воно лежить
        return
    if mode & stat.S_IWOTH and not (parent and mode & stat.S_ISVTX):      # /tmp над текою: чужого там не перейменувати
        raise _others_write(path)
    if mode & stat.S_IWGRP:                   # за цим самим бітом ховаються й окремі дозволи ACL
        acl = "system.posix_acl_access" in os.listxattr(path, follow_symlinks=False)
        if acl or not _private_group(st.st_gid):
            raise _others_write(path)


def _walk(path: str) -> str | None:
    """Пройти шлях по одному кроку, посилання за посиланням. Справжнє місце; None — такого немає (і створити його може
    лише свій: теку, де воно мало б бути, перевірено)."""
    todo, at, hops = [p for p in path.split("/") if p][::-1], "/", 0
    _check("/", os.lstat("/"), True)
    while todo:
        name = todo.pop()
        if name == ".":
            continue
        if name == "..":
            at = os.path.dirname(at)
            continue
        step = os.path.join(at, name)
        try:
            st = os.lstat(step)
        except (FileNotFoundError, NotADirectoryError):
            _check(at, os.lstat(at))          # уже не «тека над»: у спільній (/dev/shm) файл із такою назвою створить будь-хто
            return None
        _check(step, st, bool(todo))
        if stat.S_ISLNK(st.st_mode):
            hops += 1
            if hops > 40:
                return None
            target = os.readlink(step)
            at = "/" if target.startswith("/") else at
            todo += [p for p in target.split("/") if p][::-1]
        else:
            at = step
    return at


def _count(seen: set[str], path) -> None:
    if len(seen) > MAX_FILES:
        raise Doubt(f"Mozok не може перевірити, хто змінює код, який він запускає: у теці забагато файлів ({path}).")


def check(path: pathlib.Path | str, seen: set[str] | None = None) -> None:
    """Шлях, а якщо це тека — весь її вміст із тим, куди ведуть посилання. Doubt — вірити не можна."""
    seen = set() if seen is None else seen
    queue = [os.path.abspath(path)]
    try:
        while queue:
            real = _walk(queue.pop())
            if real is None or real in seen:
                continue
            seen.add(real)
            _count(seen, path)
            if not os.path.isdir(real):
                continue
            with os.scandir(real) as rows:
                for e in rows:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except FileNotFoundError:            # зник, поки читали
                        continue
                    if stat.S_ISREG(st.st_mode):         # найчастіше: шлях над ним уже перевірено
                        _check(e.path, st)
                        seen.add(e.path)
                        _count(seen, path)
                    else:
                        queue.append(e.path)
    except (OSError, RecursionError) as e:
        raise Doubt(f"Mozok не може перевірити, хто змінює код, який він запускає: не читається {getattr(e, 'filename', None) or path}.") from e


CODE = (".py", ".pyz", ".sh", ".js", ".mjs", ".cjs", ".ts", ".pl", ".rb")
RUNS = re.compile(r"(ba|da|z|k)?sh|python[\d.]*|node|perl|ruby|deno|bun")      # перше, що не параметр, для них — сценарій
TAKES = ("-X", "-W", "-O", "+O", "-o", "-r", "-I", "--require", "--import")     # за цими параметрами йде ще слово


def _is_script(path: str) -> bool:
    if path.endswith(CODE):                   # навіть якщо файла ще немає або його не видно: хто його там створить?
        return True
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:                           # не видно, що там: нехай скаже перевірка
        return True
    return stat.S_ISREG(st.st_mode) and bool(st.st_mode & 0o111)


def _named(words: list[str]) -> set[int]:
    """Які слова — сценарії інтерпретатора, хоч би як вони звались: `bash /srv/job`, `env python3 -X utf8 /srv/job`."""
    out, waits = set(), False
    for k, w in enumerate(words):
        if RUNS.fullmatch(os.path.basename(w)):
            waits = True
            if k:                             # саме слово теж могло бути сценарієм із такою назвою
                out.add(k)
        elif not waits:
            continue
        elif words[k - 1] in TAKES:
            out.add(k)                        # node -r /srv/x: і це код, а сценарій ще попереду
        elif w in ("-c", "-m", "-e"):         # код — у самому рядку або модуль за назвою
            waits = False
        elif not w.startswith(("-", "+")):
            out.add(k)
            waits = False
    return out


def programs(defs: list[dict]) -> list[str]:
    """Що перевірити для завдань: самі програми, а для сценаріїв і робочих тек — теки цілком (сусідні модулі теж код).
    Решта слів команди — дані (куди писати копію, який журнал читати), і бути чужими їм можна."""
    out = []
    for d in defs:
        for part in (d, d.get("native") if isinstance(d.get("native"), dict) else {}):
            cmd = part.get("command")
            words = [w for w in (cmd if isinstance(cmd, list) else [cmd]) if isinstance(w, str)]
            cwd = part.get("cwd") if isinstance(part.get("cwd"), str) and part["cwd"].startswith("/") else ""
            if cwd.strip("/"):
                out.append(cwd)
            named = _named(words)
            for k, w in enumerate(words):
                full = w if w.startswith("/") else os.path.join(cwd, w) if cwd and "/" in w else ""
                if full and k == 0:
                    out.append(full)
                elif full and (k in named or _is_script(full)):
                    out.append(os.path.dirname(full) if os.path.dirname(full) != "/" else full)
    return list(dict.fromkeys(out))


def refusal(places, defs=()) -> str:
    """Чому агентів не можна пускати поруч із таким кодом; порожньо — можна."""
    seen: set[str] = set()
    try:
        for path in [*(p for p in places if p), *programs(list(defs))]:
            check(path, seen)
    except Doubt as e:
        return str(e)
    return ""
