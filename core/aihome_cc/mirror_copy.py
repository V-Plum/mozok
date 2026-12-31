"""Дзеркало теки без robocopy (AH-316): порівняти, скопіювати нове, прибрати зайве — для Linux.

Ті самі правила, що й у robocopy /MIR /XJ з виключеннями Mozok: посилання не копіюються; виключене в копію не йде,
а те, що вже лежить у копії під виключеною назвою, не чіпається. Щось не прочиталось — нічого не видаляється: теку, якої
не видно, не відрізнити від теки, яку стерли.
"""
from __future__ import annotations
import os
import shutil
import stat

SAME_SEC = 2.0          # мережеві сховища зберігають час зміни з точністю до двох секунд
_PART = ".mozok-part"


class Plan:
    def __init__(self):
        self.dirs: list[str] = []                              # відносні шляхи, батьківські — раніше
        self.files: dict[str, os.stat_result] = {}
        self.unread: list[str] = []
        self.bytes = 0                                         # скільки треба скопіювати


def plan(source: str, target: str, ex) -> Plan:
    out, stack = Plan(), [""]
    while stack:
        rel = stack.pop()
        try:
            entries = sorted(os.scandir(os.path.join(source, rel)), key=lambda e: e.name)
        except OSError:
            out.unread.append(rel or ".")
            continue
        for e in entries:
            at = os.path.join(rel, e.name)
            try:
                if ex.hit(e.path, e.name) or e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    out.dirs.append(at)
                    stack.append(at)
                elif e.is_file(follow_symlinks=False):         # канали, сокети й пристрої — не дані
                    st = e.stat(follow_symlinks=False)
                    out.files[at] = st
                    if not _same(os.path.join(target, at), st):
                        out.bytes += st.st_size
            except OSError:
                out.unread.append(at)
    return out


def _same(path: str, st: os.stat_result) -> bool:
    try:
        have = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(have.st_mode) and have.st_size == st.st_size and abs(have.st_mtime - st.st_mtime) <= SAME_SEC


def apply(source: str, target: str, ex, p: Plan) -> list[str]:
    """Привести копію до плану. Повертає, що не вдалося."""
    bad = [f"не прочитано: {x}" for x in p.unread]
    os.makedirs(target, exist_ok=True)
    if not p.unread:
        bad += _prune(source, target, ex, p)
    for rel in p.dirs:
        try:
            _clear(os.path.join(target, rel), want_dir=True)
            os.makedirs(os.path.join(target, rel), exist_ok=True)
        except OSError as e:
            bad.append(f"{rel}: {e.strerror or e}")
    for rel, st in p.files.items():
        dst = os.path.join(target, rel)
        if _same(dst, st):                                     # питаємо знову: на сховищі без різниці між «A» і «a» прибирання могло зачепити й потрібне
            continue
        try:
            _clear(dst, want_dir=False)
            try:
                shutil.copy2(os.path.join(source, rel), dst + _PART)
                os.replace(dst + _PART, dst)                   # обірване копіювання не псує попереднього файла
            finally:
                if os.path.lexists(dst + _PART):
                    os.unlink(dst + _PART)
        except OSError as e:
            bad.append(f"{rel}: {e.strerror or e}")
    return bad


def _clear(path: str, want_dir: bool) -> None:
    """Прибрати з дороги те, що змінило вид: файл на місці теки, тека на місці файла, посилання."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISDIR(mode) and not want_dir:
        shutil.rmtree(path)
    elif not stat.S_ISDIR(mode) and (want_dir or not stat.S_ISREG(mode)):
        os.unlink(path)


def _prune(source: str, target: str, ex, p: Plan) -> list[str]:
    """Видалити з копії те, чого в джерелі вже немає."""
    bad, dirs, stack = [], set(p.dirs), [""]
    while stack:
        rel = stack.pop()
        try:
            entries = list(os.scandir(os.path.join(target, rel)))
        except OSError as e:
            bad.append(f"{rel or '.'}: {e.strerror or e}")
            continue
        for e in entries:
            at = os.path.join(rel, e.name)
            if ex.hit(os.path.join(source, at), e.name):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if at in dirs:
                        stack.append(at)
                    else:
                        shutil.rmtree(e.path)
                elif at not in p.files:
                    os.unlink(e.path)
            except OSError as err:
                bad.append(f"{at}: {err.strerror or err}")
    return bad


class _Nothing:
    """Без виключень: відновлюємо все, що є в копії."""
    @staticmethod
    def hit(_path: str, _name: str) -> bool:
        return False


def back(source: str, target: str) -> list[str]:
    """Відновити з копії файл або теку в нове місце. Повертає, що не вдалося."""
    if os.path.isfile(source):
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(source, target)
            return []
        except OSError as e:
            return [str(e.strerror or e)]
    return apply(source, target, _Nothing, plan(source, target, _Nothing))
