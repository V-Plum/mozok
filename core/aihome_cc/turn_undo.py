"""Скасування правок ходу агента (AH-225).

Запобіжник сесій (agent_guard.py) для розмов працює двома хуками:

  • PreToolUse — перед кожною правкою файла інструментами Write / Edit / MultiEdit / NotebookEdit кладе копію файла
    в теку розмови й рядок в index.jsonl: яким файл був (вміст, «не було» або «копії немає»);
  • PostToolUse — після правки, яка справді відбулась, дописує рядок із відбитком того, що агент лишив.

Хуки діють у всіх режимах дозволів і для підагентів. Із цих рядків модуль повертає файли до стану на початок
обраного ходу, і лише там, де це чесно:

  • правки, якій відмовили (рядка «після» немає), для скасування не існує;
  • файл, який після агента змінив хтось іще (власник, інша розмова, команда оболонки), не чіпаємо й кажемо чому:
    теперішній вміст не той, що лишив агент;
  • файли в теці стану Mozok, посилання й файли з кількома іменами (hard link) звідси не змінюються.

plan(тека, відколи) каже, що буде зроблено, і дає відбиток плану; apply виконує лише план із тим самим відбитком —
те, що власник бачив у підтвердженні. Теперішні версії спершу лягають у теку «до скасування» (вона переживає й
закриття розмови), тож скасування можна скасувати руками.

Чого тут немає й не може бути: команди оболонки (файл, який записав python чи перенаправлення, хуки не бачать),
дії Mozok і Home Assistant, усе, що агент зробив поза файлами. Рядки index.jsonl — дані з диска: шлях мусить бути
повним, назва копії — нашого вигляду.
"""
from __future__ import annotations
import hashlib
import itertools
import json
import os
import pathlib
import re
import shutil
import time

from . import agent_guard

INDEX = agent_guard.UNDO_INDEX
KEEP_UNDONE = 10              # скільки тек «до скасування» тримаємо разом на всі розмови
_COPY = re.compile(r"^[0-9a-f]{1,40}\.bak$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
WHY = {
    "big": "файл завеликий, копії перед правкою немає",
    "full": "сховище копій цієї розмови повне, копії перед правкою немає",
    "unknown": "файл не вдалося прочитати перед правкою, копії немає",
    "lost": "копію перед правкою втрачено",
    "keys": "файли в теці стану Mozok звідси не змінюються",
    "busy": "файл не вдалося замінити (зайнятий або немає прав)",
    "changed": "після агента файл змінив хтось іще (ви, інша розмова чи команда): теперішній вміст не чіпаємо",
    "between": "між правками агента файл, схоже, змінив хтось іще (ви, інша розмова, команда чи форматувальник): повернення могло б стерти й ту зміну",
    "name": "в імені файла є знаки не з UTF-8, звідси такий не змінюється",
    "link": "це посилання або файл із кількома іменами: такі звідси не змінюються",
}


class Drift(Exception):
    """План змінився між показом і підтвердженням."""


def rows(directory: pathlib.Path) -> list[dict]:
    """Рядки індексу, яким можна вірити за формою (усі, від найдавнішого); решту пропускаємо.
    «До правки»: {t, path, was, copy}; «після правки»: {t, path, post} — відбиток вмісту або "absent"."""
    out = []
    try:
        f = (directory / INDEX).open(encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for ln in f:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(r, dict) or isinstance(r.get("t"), bool) or not isinstance(r.get("t"), (int, float)):
                continue
            path = r.get("path")
            if not isinstance(path, str) or not os.path.isabs(path) or "\x00" in path:
                continue
            base = {"t": float(r["t"]), "path": _plain(os.path.normpath(path))}
            if "post" in r:
                post = r["post"]
                if isinstance(post, str) and (post in ("absent", "unknown") or _SHA.match(post)):
                    out.append({**base, "post": post})
                continue
            was, copy = r.get("was"), r.get("copy")
            if was not in ("file", "absent", "big", "full", "unknown"):
                continue
            if was == "file" and not (isinstance(copy, str) and _COPY.match(copy)):
                continue
            out.append({**base, "was": was, "copy": copy if was == "file" else None})
    return out


def _plain(path: str) -> str:
    r"""Шлях без префіксів \\?\ та \\.\: той самий файл під звичайним іменем."""
    up = path.upper()
    if up.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if up.startswith(("\\\\?\\", "\\\\.\\")) and path[5:6] == ":":
        return path[4:]
    return path


def _drop(folder) -> None:
    """Прибрати теку разом із файлами «лише для читання» (копія зберігає цю позначку)."""
    def loose(fn, target, _exc):
        try:
            os.chmod(target, 0o600)
            fn(target)
        except OSError:
            pass
    shutil.rmtree(folder, onerror=loose)


def _sha(path) -> str | None:
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def _key(path: str) -> str:
    """Один файл — один ключ, яким би шляхом його не назвали (\\\\?\\, інший регістр, коротке ім'я)."""
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return os.path.normcase(path)


def _inside(path: str, root: str) -> bool:
    if not root:
        return False
    try:
        r, k = os.path.normcase(os.path.realpath(root)), _key(path)
    except (OSError, ValueError):
        return True                                        # не розібрати — вважаємо, що всередині: не чіпаємо
    if os.path.splitdrive(k)[0] != os.path.splitdrive(r)[0]:
        return False                                       # інший диск чи мережева тека: точно не тека стану
    try:
        return os.path.commonpath([k, r]) == r
    except ValueError:
        return True


def _linked(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    import stat as _stat
    return _stat.S_ISLNK(st.st_mode) or getattr(st, "st_nlink", 1) > 1 or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _plain_name(path: str) -> bool:
    try:
        return bool(path.encode("utf-8"))
    except UnicodeEncodeError:
        return False


def _state(row: dict) -> str | None:
    """Яким був файл на копії «до», тією ж мовою, що й відбиток «після»; None — невідомо."""
    return "absent" if row["was"] == "absent" else row["copy"][:-4] if row["was"] == "file" else None


def plan(directory: pathlib.Path, since: float, state_dir: str = "") -> list[dict]:
    """Що зробить скасування правок, зроблених від моменту since: по рядку на файл, у порядку першої правки.
    do: restore (повернути вміст) | delete (файла до ходу не було) | none (не чіпаємо); why — чому none."""
    first: dict[str, dict] = {}
    line: dict[str, list[dict]] = {}
    mixed: set[str] = set()
    last_post: dict[str, str] = {}
    for r in rows(directory):
        if r["t"] < since:
            continue
        k = _key(r["path"])
        line.setdefault(k, []).append(r)
    for k, seen in line.items():
        lead = list(itertools.takewhile(lambda x: "post" not in x, seen))
        posts = list(itertools.takewhile(lambda x: "post" in x, seen[len(lead):]))
        if lead and posts:
            # Копій до першої правки може бути кілька: до відмовлених (потім файл могла змінити людина) або від паралельних
            # викликів. Відбулись усі — «до» найперша; відбулась одна — остання, яка ще не містить зробленої правки; відбулась
            # частина з кількох — котрі саме, не дізнатись, тож не чіпаємо.
            looks = [x for n, x in enumerate(lead) if not n or _state(x) != _state(lead[n - 1])]
            clean = [x for x in looks if _state(x) != posts[0]["post"]]
            first[k] = looks[0] if len(posts) >= len(lead) else (clean or looks)[-1]
            if len(looks) > 1 and 1 < len(posts) < len(lead):
                mixed.add(k)
        post = None
        for x in seen:                                     # копія «до» не та, що агент лишив минулого разу, — між правками хтось був
            if "post" in x:
                post = last_post[k] = x["post"]
            elif post not in (None, "unknown") and _state(x) not in (None, post):
                mixed.add(k)
    out = []
    for k, r in first.items():
        left = last_post.get(k)
        if left is None:
            continue                                       # правка не відбулась (відмовили чи впала): скасовувати нічого
        path, item = r["path"], {"path": r["path"], "do": "none"}
        now_sha = _sha(path) if os.path.isfile(path) else None
        gone = not os.path.lexists(path)
        if not _plain_name(path):
            item["why"] = WHY["name"]
        elif _inside(path, state_dir) or agent_guard.blocked({"file_path": path}, state_dir, "", "Write"):
            item["why"] = WHY["keys"]
        elif _linked(path):
            item["why"] = WHY["link"]
        elif not ((left == "absent" and gone) or (left not in ("absent", "unknown") and now_sha == left)):
            item["why"] = WHY["changed"]                   # теперішній вміст — не той, що лишив агент
        elif k in mixed:
            item["why"] = WHY["between"]
        elif r["was"] == "absent":
            if gone:
                continue                                   # файла не було й немає
            item["do"] = "delete"
        elif r["was"] == "file":
            copy = directory / r["copy"]
            if not copy.is_file():
                item["why"] = WHY["lost"]
            elif now_sha is not None and now_sha == _sha(copy):
                continue                                   # вміст той самий: скасовувати нічого
            else:
                item.update(do="restore", copy=r["copy"], gone=gone)
        else:
            item["why"] = WHY[r["was"]]
        out.append(item)
    return out


def token(items: list[dict]) -> str:
    """Відбиток плану: що саме буде повернуто й прибрано. Підтвердження діє лише для цього переліку."""
    acts = sorted((os.path.normcase(i["path"]), i["do"], i.get("copy") or "") for i in items if i["do"] != "none")
    return hashlib.sha256(json.dumps(acts, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]


def apply(directory: pathlib.Path, since: float, state_dir: str = "", now=time.time, confirm: str | None = None, keep_root: pathlib.Path | None = None, tag: str = "") -> dict:
    """Виконати план. confirm — відбиток плану, який бачив власник: інший план не виконується (Drift).
    Повертає {restored: [шляхи], deleted: [шляхи], skipped: [{path, why}], kept: тека з версіями до скасування | None}."""
    todo = plan(directory, since, state_dir)
    if confirm is not None and confirm != token(todo):
        raise Drift()
    done = {"restored": [], "deleted": [], "skipped": [{"path": i["path"], "why": i["why"]} for i in todo if i["do"] == "none"], "kept": None}
    work = [i for i in todo if i["do"] != "none"]
    if not work:
        return done
    root = keep_root or directory
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now()))
    keep, n = root / f"undone-{stamp}{'-' + tag if tag else ''}", 1
    while keep.exists():
        n += 1
        keep = root / f"undone-{stamp}{'-' + tag if tag else ''}-{n}"
    keep.mkdir(parents=True)
    # Спершу теперішні версії й опис, де чиє, — убік; лише потім чіпаємо файли. Збій посередині лишає зрозумілу теку.
    manifest, ready = [], []
    for k, item in enumerate(work):
        path = item["path"]
        try:
            if os.path.isfile(path):
                shutil.copy2(path, keep / f"{k}.now")
                manifest.append({"path": path, "file": f"{k}.now", "then": item["do"]})
            ready.append(item)
        except OSError:
            done["skipped"].append({"path": path, "why": WHY["busy"]})
    try:
        (keep / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    for item in ready:
        path = item["path"]
        try:
            if item["do"] == "delete":
                os.unlink(path)
                done["deleted"].append(path)
            else:
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                tmp = f"{path}.mozok-undo.tmp"
                if os.name != "nt" and os.path.exists(path) and not os.access(path, os.W_OK):      # Linux замінив би й файл «лише для читання»
                    raise PermissionError(path)
                shutil.copyfile(directory / item["copy"], tmp)
                if os.name != "nt" and os.path.exists(path):
                    shutil.copymode(path, tmp)             # сценарій має лишитись виконуваним, а закритий файл — закритим
                os.replace(tmp, path)
                done["restored"].append(path)
        except OSError:
            done["skipped"].append({"path": path, "why": WHY["busy"]})
            try:
                os.unlink(f"{path}.mozok-undo.tmp")
            except OSError:
                pass
    done["kept"] = str(keep)
    try:
        old = sorted((p for p in root.glob("undone-*") if p.is_dir()), key=lambda p: p.name)
        for p in old[:-KEEP_UNDONE]:
            _drop(p)
    except OSError:
        pass
    return done
