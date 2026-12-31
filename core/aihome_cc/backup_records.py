"""Записи копій (AH-179): що, куди, коли й скільки зберігати — у налаштуваннях ядра (config.yaml → backups).

    backups:
      exclude: [target, .godot, '*.tmp', 'C:\\Home\\builds']   # спільні для всіх копій
      records:
        - id: nas
          title: Дзеркало на NAS
          type: mirror                 # archive | mirror | restic
          sources: ['C:\\Home']
          dest: {kind: path, path: '\\\\Storage\\Backup'}      # або {kind: ssh, host, path} — лише archive
          schedule: {daily: "03:00"}   # або {weekly: "sun 05:30"}
          exclude: []                  # лише для цієї копії
          keep: {}                     # archive: {count}; restic: {daily, weekly, monthly}
          max_gb: 5                    # запобіжник: archive — розмір архіву; mirror і restic — нові дані за раз

Поля, яких немає у вікні (лише у файлі): job (id завдання), prefix (назва архіву), tag (мітка restic),
attach (файли, що кладуться поруч із копією), export_tasks {dir, match} (вивантажити задачі Windows).

Секретів тут немає: до мережевої теки пускає Windows, до SSH — ключ із ~/.ssh, пароль restic лежить поруч зі сховищем.
"""
from __future__ import annotations
import os
import re

from . import paths

TYPES = ("archive", "mirror", "restic")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
KEEP = {"archive": {"count": 7}, "mirror": {}, "restic": {"daily": 7, "weekly": 4, "monthly": 6}}
MAX_GB = {"archive": 3.0, "mirror": 5.0, "restic": 5.0}
WARN_H = {"daily": (26, 50), "weekly": (7 * 24 + 2, 8 * 24 + 2)}      # свіжість: попередження, тривога
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_BAD = re.compile(r'[<>"|?*\x00-\x1f]')


class RecordError(Exception):
    """Відмова з текстом для людини."""


def norm(p: str) -> str:
    p = os.path.normcase(os.path.normpath(p))
    return p.rstrip(os.sep) or p


def inside(child: str, parent: str) -> bool:
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def _abs(p, what: str) -> str:
    p = str(p or "").strip().strip('"')
    if os.name != "nt":
        if not p.startswith("/") or p.startswith("//") or _BAD.search(p) or ".." in p.split("/"):
            raise RecordError(f"{what}: потрібен повний шлях до теки, наприклад /mnt/backup.")
        return os.path.normpath(p)
    p = p.replace("/", "\\")
    drive, tail = os.path.splitdrive(p)
    if not drive or not tail.startswith("\\") or _BAD.search(tail) or ".." in tail.split("\\"):
        raise RecordError(f"{what}: потрібен повний шлях до теки, наприклад D:\\Копії або \\\\NAS\\Backup.")
    return drive + tail.rstrip("\\") if tail.strip("\\") else drive + "\\"


def _full(x: str) -> bool:
    """Чи це виключення — шлях, а не назва."""
    return bool(os.path.splitdrive(x)[0]) if os.name == "nt" else x.startswith("/")


def clean_exclude(items) -> list[str]:
    """Рядок виключення: назва (тека чи файл будь-де), «*.розширення» або повний шлях."""
    out: list[str] = []
    for x in items or []:
        x = str(x).strip().strip('"').replace("/", os.sep).rstrip(os.sep)
        if not x:
            continue
        if _full(x):
            x = _abs(x, "Виключення")
        elif not (re.fullmatch(r"\*\.[\w.\-]+", x) or ("\\" not in x and "/" not in x and not _BAD.search(x) and x not in (".", ".."))):
            raise RecordError(f"Виключення «{x[:80]}»: назва теки чи файла, «*.розширення» або повний шлях.")
        if x.lower() not in (y.lower() for y in out):
            out.append(x)
    return out[:300]


def _int(v, lo: int, hi: int, what: str) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v or not lo <= v <= hi:
        raise RecordError(f"{what}: ціле число від {lo} до {hi}.")
    return int(v)


def clean_dest(d, kind: str | None = None) -> dict:
    d = d if isinstance(d, dict) else {}
    if d.get("kind") != "ssh":
        return {"kind": "path", "path": _abs(d.get("path"), "Куди копіювати")}
    if kind not in (None, "archive"):
        raise RecordError("Через SSH передається лише архів. Для дзеркала й restic потрібна тека або мережеве сховище.")
    host, path = str(d.get("host") or "").strip(), str(d.get("path") or "").strip().rstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_][\w.@\-]{0,99}", host):
        raise RecordError("Комп'ютер для SSH: назва з ~/.ssh/config або користувач@адреса.")
    if not re.fullmatch(r"/[\w./ \-]{1,200}", path) or ".." in path.split("/"):
        raise RecordError("Тека на іншому комп'ютері: повний шлях, наприклад /share/backup.")
    return {"kind": "ssh", "host": host, "path": path}


def clean(raw: dict, old: dict | None = None) -> dict:
    """Перевірити запис із вікна. Поля, яких вікно не знає, переходять зі старого запису."""
    if not isinstance(raw, dict):
        raise RecordError("Запис копії має бути словником.")
    title = str(raw.get("title") or "").strip()
    if not 1 <= len(title) <= 60:
        raise RecordError("Назва копії: від 1 до 60 символів.")
    kind = raw.get("type")
    if kind not in TYPES:
        raise RecordError("Тип копії: архів, дзеркало або restic.")
    if old and old["type"] != kind:
        raise RecordError("Тип наявної копії не змінюється: створіть нову.")
    src = raw.get("sources")
    if not isinstance(src, list) or not any(str(s).strip() for s in src):
        raise RecordError("Додайте хоча б одну теку, яку копіювати.")
    sources = [_abs(s, "Що копіювати") for s in src if str(s).strip()]
    names = [os.path.basename(s).lower() for s in sources]
    if "" in names:
        raise RecordError("Увесь диск копіювати не можна: вкажіть теку.")
    if len(set(names)) != len(names):
        raise RecordError("Теки, що копіюються, мають різні назви: у копії вони лежать поруч.")
    if any(a != b and inside(a, b) for a in sources for b in sources):
        raise RecordError("Одна з тек уже лежить усередині іншої.")
    dest = clean_dest(raw.get("dest"), kind)
    if dest["kind"] == "path":
        for s in sources:
            if inside(dest["path"], s) or inside(s, dest["path"]):
                raise RecordError("Копія не може лежати в тій самій теці, яку копіюємо.")
    sch = raw.get("schedule") or {}
    if sch.get("weekly"):
        day, _, at = str(sch["weekly"]).partition(" ")
        if day not in DAYS or not _HHMM.match(at):
            raise RecordError("Розклад: день тижня й час, наприклад неділя 05:30.")
        schedule = {"weekly": f"{day} {at}"}
    elif _HHMM.match(str(sch.get("daily") or "")):
        schedule = {"daily": str(sch["daily"])}
    else:
        raise RecordError("Розклад: вкажіть час, наприклад 03:30.")
    k = raw.get("keep") or {}
    if kind == "archive":
        keep = {"count": _int(k.get("count", 7), 1, 365, "Скільки архівів зберігати")}
    elif kind == "restic":
        keep = {n: _int(k.get(n, v), 0, 999, t) for (n, v), t in zip(KEEP["restic"].items(), ("Днів", "Тижнів", "Місяців"))}
        if not any(keep.values()):
            raise RecordError("Залиште хоча б одну копію: днів, тижнів або місяців.")
    else:
        keep = {}
    gb = raw.get("max_gb", MAX_GB[kind])
    if isinstance(gb, bool) or not isinstance(gb, (int, float)) or not 0.1 <= gb <= 10_000:
        raise RecordError("Запобіжник розміру: від 0,1 до 10000 ГБ.")
    out = {k: v for k, v in (old or {}).items()}
    out.update(title=title, type=kind, sources=sources, dest=dest, schedule=schedule,
               exclude=clean_exclude(raw.get("exclude")), keep=keep, max_gb=round(float(gb), 2))
    return out


def load(rows, log=None) -> list[dict]:
    """Записи з файла; зіпсований пропускається з попередженням — решта копій працює."""
    out = []
    for r in rows or []:
        try:
            rec = clean(r, r)
            rec["id"] = str(r["id"])
            if not re.fullmatch(r"[a-z0-9][a-z0-9\-]{0,40}", rec["id"]) or any(x["id"] == rec["id"] for x in out):
                raise RecordError("id")
            out.append(rec)
        except (RecordError, KeyError, TypeError, AttributeError) as e:
            if log:
                log.warning("бекапи: запис %r пропущено: %s", (r or {}).get("id") if isinstance(r, dict) else r, e)
    return out


def clash(rec: dict, others: list[dict]) -> str | None:
    """Дві копії в одному місці затирали б одна одну."""
    for o in others:
        if o["id"] == rec.get("id") or o["dest"]["kind"] != rec["dest"]["kind"]:
            continue
        a, b = rec["dest"], o["dest"]
        same = (a["host"], a["path"]) == (b["host"], b["path"]) if a["kind"] == "ssh" else norm(a["path"]) == norm(b["path"])
        near = a["kind"] == "path" and "mirror" in (rec["type"], o["type"]) and (inside(a["path"], b["path"]) or inside(b["path"], a["path"]))
        if near or (same and not (rec["type"] == o["type"] == "archive" and prefix(rec) != prefix(o))):
            return f"Це місце вже займає копія «{o['title']}». Вкажіть окрему теку."
    return None


def prefix(rec: dict) -> str:
    return rec.get("prefix") or re.sub(r"[^\w\-]+", "-", os.path.basename(rec["sources"][0])).strip("-") or rec["id"]


def job_id(rec: dict) -> str:
    return rec.get("job") or f"backup.{rec['id']}"


def job_row(rec: dict) -> dict:
    return {"id": job_id(rec), "title": rec["title"], "kind": "native", "category": "schedule", "risk": "confirm",
            "command": ["pythonw", "-m", "aihome_cc.backup_run", rec["id"]], "cwd": str(paths.CODE),
            **rec["schedule"], "timeout_sec": 6 * 3600, "catch_up": True}


def limits_h(rec: dict) -> tuple[int, int]:
    return WARN_H["weekly" if "weekly" in rec["schedule"] else "daily"]


def where(rec: dict) -> str:
    d = rec["dest"]
    return f"{d['host']}:{d['path']}" if d["kind"] == "ssh" else d["path"]


def keeps(rec: dict) -> str:
    k = rec["keep"]
    if rec["type"] == "archive":
        return f"останніх архівів: {k['count']}"
    if rec["type"] == "mirror":
        return "повна копія без історії версій"
    return f"історія версій: {k['daily']} дн., {k['weekly']} тиж., {k['monthly']} міс."


def weaker(old: dict, new: dict) -> list[str]:
    """Чим нові налаштування захищають гірше за чинні. Непорожньо — потрібне підтвердження."""
    out = []
    if any(new["keep"].get(k, 0) < v for k, v in old["keep"].items()):
        out.append("старі копії зберігатимуться менше: зайві буде видалено під час наступного копіювання")
    if old["dest"] != new["dest"]:
        out.append("копії підуть в інше місце: наявні лишаться там, де є, але більше не оновлюватимуться")
    gone = [s for s in old["sources"] if not any(inside(s, n) for n in new["sources"])]
    if gone:
        out.append("не копіюватиметься: " + ", ".join(gone))
    more = [x for x in new["exclude"] if x.lower() not in {y.lower() for y in old["exclude"]}]
    if more:
        out.append("додано виключення: " + ", ".join(more[:8]))
    if "daily" in old["schedule"] and "weekly" in new["schedule"]:
        out.append("копія робитиметься раз на тиждень, а не щодня")
    return out


class Excludes:
    """Спільні виключення разом із власними виключеннями копії."""

    def __init__(self, *lists):
        items = [x for part in lists for x in part or []]
        self.names = {x.lower() for x in items if os.sep not in x and not x.startswith("*.")}
        self.exts = tuple(x[1:].lower() for x in items if x.startswith("*."))
        self.paths = {norm(x) for x in items if _full(x)}
        self.items = list(dict.fromkeys(items))

    def hit(self, path: str, name: str) -> bool:
        n = name.lower()
        return n in self.names or (bool(self.exts) and n.endswith(self.exts)) or norm(path) in self.paths

    def robocopy(self) -> list[str]:
        whole = [x for x in self.items if not x.startswith("*.")]
        files = whole + [x for x in self.items if x.startswith("*.")]
        return (["/XD", *whole] if whole else []) + (["/XF", *files] if files else [])

    def restic(self) -> list[str]:
        return [a for x in self.items for a in ("--iexclude", x)]
