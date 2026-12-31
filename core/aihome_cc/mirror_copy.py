"""Дзеркало теки без robocopy (AH-316): порівняти, скопіювати нове, прибрати зайве — для Linux.

Ті самі правила, що й у robocopy /MIR /XJ з виключеннями Mozok: посилання не копіюються; виключене в копію не йде,
а те, що вже лежить у копії під виключеною назвою, не чіпається. Щось не прочиталось — нічого не видаляється: теку, якої
не видно, не відрізнити від теки, яку стерли.
"""
from __future__ import annotations
import os
import shutil
import stat

COARSE_SEC = 2.0        # деякі сховища округляють час зміни до секунди чи двох
FINE_SEC = 1e-6         # решта — дрібніше за мікросекунду
_PART = ".mozok-part"


class Plan:
    def __init__(self):
        self.dirs: list[str] = []                              # відносні шляхи, батьківські — раніше
        self.files: dict[str, os.stat_result] = {}
        self.unread: list[str] = []
        self.root: tuple | None = None                         # яка саме тека під цим шляхом: відпало сховище — вона вже інша
        self.bytes = 0                                         # скільки треба скопіювати


def plan(source: str, target: str, ex) -> Plan:
    out, stack = Plan(), [""]
    out.root = _which(source)
    while stack:
        rel = stack.pop()
        try:
            entries = sorted(os.scandir(os.path.join(source, rel)), key=lambda e: e.name)
        except FileNotFoundError:
            if not rel:
                out.unread.append(".")
            continue                                           # теку щойно стерли: це не збій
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
            except FileNotFoundError:
                continue
            except OSError:
                out.unread.append(at)
    if out.root is None or _which(source) != out.root:
        out.unread.append(".")
    return out


def _which(folder: str) -> tuple | None:
    try:
        st = os.stat(folder)
        return st.st_dev, st.st_ino
    except OSError:
        return None


def _same(path: str, st: os.stat_result) -> bool:
    try:
        have = os.lstat(path)
    except OSError:
        return False
    ns = have.st_mtime_ns
    near = COARSE_SEC if ns % 10**9 == 0 else 0.01 if ns % 10**7 == 0 else FINE_SEC      # соті секунди — exFAT
    return stat.S_ISREG(have.st_mode) and have.st_size == st.st_size and abs(have.st_mtime_ns - st.st_mtime_ns) <= near * 1e9


def _copy(src: str, dst: str) -> None:
    """Файл із правами й часом. Час — той, що був ДО читання: зміниться файл тим часом — наступний запуск це побачить."""
    part = os.path.join(os.path.dirname(dst), _PART)           # коротка назва: до довгої суфікс уже не влазить
    st = os.stat(src)
    try:
        os.close(os.open(part, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600))
        shutil.copyfile(src, part)
        set_mode(part, st.st_mode)
        os.utime(part, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(part, dst)                                  # обірване копіювання не псує попереднього файла
    finally:
        if os.path.lexists(part):
            os.unlink(part)


def set_mode(path: str, mode: int) -> None:
    try:
        os.chmod(path, stat.S_IMODE(mode))
    except OSError:                                            # мережева тека може прав не мати — це не привід лишитись без копії
        pass


def apply(source: str, target: str, ex, p: Plan) -> list[str]:
    """Привести копію до плану. Повертає, що не вдалося."""
    bad, gone = [f"не прочитано: {x}" for x in p.unread], False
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
            _copy(os.path.join(source, rel), dst)
        except OSError as e:
            if isinstance(e, FileNotFoundError) and not os.path.lexists(os.path.join(source, rel)):
                gone = True
                continue                                       # тимчасовий файл стерли, поки йшло копіювання
            bad.append(f"{rel}: {e.strerror or e}")
    if gone and _which(source) != p.root:
        bad.append("не прочитано: .")
    for rel in [*reversed(p.dirs), ""]:
        try:                                                   # собі запис лишаємо: інакше наступна копія в теку не ввійде
            set_mode(os.path.join(target, rel), os.stat(os.path.join(source, rel)).st_mode | stat.S_IRWXU)
        except OSError:
            pass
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
