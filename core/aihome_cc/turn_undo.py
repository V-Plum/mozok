"""Скасування правок ходу агента (AH-225).

Запобіжник сесій (agent_guard.py, хук PreToolUse) перед кожною правкою файла інструментами Write / Edit / MultiEdit /
NotebookEdit кладе копію файла в теку розмови й рядок у index.jsonl: що це за файл і яким він був (вміст, «не було»
або «копії немає» — завеликий, сховище повне). Хук спрацьовує в усіх режимах дозволів і для підагентів, тому копія є
й там, де власника ніхто не питав.

Цей модуль із тих копій повертає файли до стану на початок обраного ходу:

  • plan(тека, відколи)  — що буде зроблено: повернути вміст, прибрати створений файл, або чому файл лишиться як є;
  • apply(тека, відколи) — зробити це; теперішні версії спершу переносяться в окрему теку «undone-…» поруч, тож
    і скасування можна скасувати руками.

Чого тут немає й не може бути: команди оболонки (файл, який записав python чи перенаправлення, хук не бачить), дії
Mozok і Home Assistant, усе, що агент зробив поза файлами. Перелік такого збирає розмова — власник бачить його до
підтвердження. Рядки index.jsonl — дані з диска: шлях мусить бути повним, назва копії — нашого вигляду, а файли з
ключами Mozok звідси не перезаписуються.
"""
from __future__ import annotations
import hashlib
import json
import os
import pathlib
import re
import shutil
import time

from . import agent_guard

INDEX = agent_guard.UNDO_INDEX
KEEP_UNDONE = 3               # скільки тек «undone-…» (версій до скасування) тримаємо на розмову
_COPY = re.compile(r"^[0-9a-f]{1,32}\.bak$")
WHY = {
    "big": "файл завеликий, копії перед правкою немає",
    "full": "сховище копій цієї розмови повне, копії перед правкою немає",
    "unknown": "файл не вдалося прочитати перед правкою, копії немає",
    "lost": "копію перед правкою втрачено",
    "keys": "файл із ключами Mozok звідси не змінюється",
    "busy": "файл не вдалося замінити (зайнятий або немає прав)",
}


def rows(directory: pathlib.Path) -> list[dict]:
    """Рядки індексу, яким можна вірити за формою; решту пропускаємо."""
    try:
        lines = (directory / INDEX).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    out = []
    for ln in lines[-agent_guard.UNDO_MAX_ROWS:]:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict) or isinstance(r.get("t"), bool) or not isinstance(r.get("t"), (int, float)):
            continue
        path, was, copy = r.get("path"), r.get("was"), r.get("copy")
        if not isinstance(path, str) or not os.path.isabs(path) or "\x00" in path or was not in ("file", "absent", "big", "full", "unknown"):
            continue
        if was == "file" and not (isinstance(copy, str) and _COPY.match(copy)):
            continue
        out.append({"t": float(r["t"]), "path": os.path.normpath(path), "was": was, "copy": copy if was == "file" else None})
    return out


def _sha(path) -> str | None:
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def plan(directory: pathlib.Path, since: float, state_dir: str = "") -> list[dict]:
    """Що зробить скасування правок, зроблених від моменту since: по рядку на файл, у порядку першої правки.
    do: restore (повернути вміст) | delete (файла до ходу не було) | none (нічого не змінилось або не можемо); why — чому none."""
    first: dict[str, dict] = {}
    for r in rows(directory):
        if r["t"] >= since:
            first.setdefault(os.path.normcase(r["path"]), r)
    out = []
    for r in first.values():
        path, item = r["path"], {"path": r["path"], "do": "none"}
        if agent_guard.blocked({"file_path": path}, state_dir, "", "Write"):
            item["why"] = WHY["keys"]
        elif r["was"] == "absent":
            if os.path.isfile(path):
                item["do"] = "delete"
            elif os.path.lexists(path):
                item["why"] = WHY["unknown"]
            else:
                continue                                   # файла не було й немає: правка не відбулась
        elif r["was"] == "file":
            copy = directory / r["copy"]
            if not copy.is_file():
                item["why"] = WHY["lost"]
            elif os.path.isdir(path):
                item["why"] = WHY["unknown"]
            elif os.path.isfile(path) and _sha(path) == _sha(copy):
                continue                                   # вміст той самий: скасовувати нічого
            else:
                item.update(do="restore", copy=r["copy"], gone=not os.path.lexists(path))
        else:
            item["why"] = WHY[r["was"]]
        out.append(item)
    return out


def apply(directory: pathlib.Path, since: float, state_dir: str = "", now=time.time) -> dict:
    """Виконати план. Повертає {restored: [шляхи], deleted: [шляхи], skipped: [{path, why}], kept: тека з версіями до скасування | None}."""
    todo = plan(directory, since, state_dir)
    done = {"restored": [], "deleted": [], "skipped": [{"path": i["path"], "why": i["why"]} for i in todo if i["do"] == "none"], "kept": None}
    work = [i for i in todo if i["do"] != "none"]
    if not work:
        return done
    keep = directory / f"undone-{int(now())}"
    n = 1
    while keep.exists():
        n += 1
        keep = directory / f"undone-{int(now())}-{n}"
    keep.mkdir(parents=True)
    manifest = []
    for k, item in enumerate(work):
        path = item["path"]
        try:
            if os.path.isfile(path):                       # теперішня версія — убік: скасування теж можна скасувати
                shutil.copy2(path, keep / f"{k}.now")
                manifest.append({"path": path, "file": f"{k}.now"})
            if item["do"] == "delete":
                os.unlink(path)
                done["deleted"].append(path)
            else:
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                tmp = f"{path}.mozok-undo.tmp"
                shutil.copyfile(directory / item["copy"], tmp)
                os.replace(tmp, path)
                done["restored"].append(path)
        except OSError:
            done["skipped"].append({"path": path, "why": WHY["busy"]})
            try:
                os.unlink(f"{path}.mozok-undo.tmp")
            except OSError:
                pass
    try:
        (keep / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    done["kept"] = str(keep)
    old = sorted((p for p in directory.glob("undone-*") if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for p in old[:-KEEP_UNDONE]:
        shutil.rmtree(p, ignore_errors=True)
    return done
