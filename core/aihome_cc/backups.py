"""Бекапи: налаштування копій (AH-179), їхній стан, перелік збереженого й відновлення в окрему теку.

Запис копії (backup_records.py) → завдання ядра за розкладом → виконавець (backup_run.py). Тут — усе, що бачить людина:
зміна записів із перевіркою й підтвердженням, свіжість, знімки restic, архіви, відновлення. Копії власних скриптів дому
(config.yaml → backups.targets) теж показуються: за їхнім журналом.

Відновлення — для кожного типу, але тільки в НОВУ теку поруч (backups.restore_root): робочу теку воно не чіпає ніколи,
а що з відновленого повертати на місце — вирішує людина.
"""
from __future__ import annotations
import datetime
import json
import os
import pathlib
import re
import shutil
import shlex
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid

from . import backup_records as br
from . import backup_run as run, mirror_copy
from . import paths
from . import os_child
from .jobs_state import write
from .os_process import NO_WINDOW

CHECK_FILE = paths.STATE / "restic_check.json"     # останній `restic check`: пише і ядро, і завдання за розкладом
CHECK_TIMEOUT = 2 * 3600
CHECK_ACTION = "backups.restic_check"
CHECK_LOST = "Перевірку перервано: підсумку немає."
RESTORE_LOST = "ядро зупинилось посеред відновлення, тож у теці може бути не все. Відновіть ще раз."
WARN_H, CRIT_H = 26, 50                 # добовий розклад: >26 год — пропущено запуск; >50 — як у вартового
_NOT_NAME = re.compile(r'[<>:"|?*\x00-\x1f]' if os.name == "nt" else r"\x00")      # назви, яких ця система не приймає
_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+(.*)$")

def load_targets(rows) -> list[dict]:
    """Цілі з config.yaml → backups.targets: журнал скрипта, позначки успіху й старту, де лежить копія."""
    out = []
    for r in rows or []:
        t = {"keeps": "", "where": "", "start": "=== старт", **r, "log": pathlib.Path(r["log"])}
        if r.get("restic"):
            t["restic"] = {k: pathlib.Path(r["restic"][k]) for k in ("repo", "password_file")}
        if all(t.get(k) for k in ("id", "title", "job", "ok")):
            out.append(t)
    return out


def as_target(rec: dict) -> dict:
    """Запис копії → ціль для сторінки: та сама форма, що й у копій власних скриптів."""
    t = {"id": rec["id"], "title": rec["title"], "job": br.job_id(rec), "where": br.where(rec), "keeps": br.keeps(rec),
         "log": run.log_path(rec["id"]), "ok": run.OK, "start": run.MARK, "type": rec["type"], "limits": br.limits_h(rec), "rec": rec}
    d = rec["dest"]
    if rec["type"] == "restic":
        t["restic"] = {"repo": pathlib.Path(d["path"]) / "repo", "password_file": pathlib.Path(d["path"]) / "restic-password.txt"}
    elif rec["type"] == "archive":
        t["archives"] = {"host": d.get("host"), "dir": d["path"], "pattern": f"{br.prefix(rec)}-*.tar.gz"}
    else:
        t["mirror"] = pathlib.Path(d["path"])
    return t


class BackupError(Exception):
    """Відмова з текстом для людини."""


class RepoError(BackupError):
    """Програма restic запустилась, але сховища не відкрила."""


class NeedsConfirmation(Exception):
    """Зміна послаблює захист: спершу показати, чим саме."""

    def __init__(self, reasons: list[str]):
        super().__init__("потрібне підтвердження")
        self.reasons = reasons


def _tail(path: pathlib.Path, max_bytes: int = 64_000) -> list[str] | None:
    """Останні рядки журналу; None — журнал недоступний (NAS спить, диска немає)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            return f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None


def read_target(t: dict, now: float) -> dict:
    out = {"id": t["id"], "title": t["title"], "job": t["job"], "where": t["where"], "keeps": t["keeps"],
           "restorable": "restic" in t or "rec" in t, "type": t.get("type"), "checkable": "restic" in t, "has_archives": "archives" in t, "state": "unknown", "last_ok": None, "age_h": None, "detail": "", "lines": []}
    warn_h, crit_h = t.get("limits") or (WARN_H, CRIT_H)
    lines = _tail(t["log"])
    if lines is None and "rec" in t:
        out["detail"] = "Ще жодної копії: перша — за розкладом або кнопкою."
        return out
    if lines is None:
        out["detail"] = "Журнал зараз недоступний (сховище не відповідає)."
        return out
    rows = [(m.group(1), m.group(2)) for m in map(_TS.match, lines) if m]
    start = max((i for i, (_, text) in enumerate(rows) if t["start"] in text), default=0)
    out["lines"] = [f"{ts[11:16]}  {text}" for ts, text in rows[start:]][-12:]
    ok_i = max((i for i, (_, text) in enumerate(rows) if t["ok"] in text), default=None)
    if ok_i is None:
        out.update(state="crit", detail="У журналі немає жодного успішного запуску.")
        return out
    last = datetime.datetime.strptime(rows[ok_i][0], "%Y-%m-%d %H:%M:%S").timestamp()
    age = (now - last) / 3600
    out.update(last_ok=last, age_h=round(age, 1), state="ok" if age <= warn_h else "warn" if age <= crit_h else "crit")
    # Останній запуск пізніший за останній успіх — він не вдався: показати, на чому зупинився.
    out["detail"] = (rows[-1][1] if start > ok_i else
                     "; ".join(text for _, text in rows[start:ok_i + 1] if any(ch.isdigit() for ch in text))[:300])
    if start > ok_i and out["state"] == "ok":
        out["state"] = "warn"
    return out


class Backups:
    def __init__(self, facade, log, targets=None, restore_root: pathlib.Path | None = None, runner=None, now=time.time,
                 lister=None, check_file: pathlib.Path = CHECK_FILE):
        self.facade, self.log, self._now = facade, log, now
        conf = (facade.config.get("backups", {}) or {}) if getattr(facade, "config", None) is not None else {}
        self._fixed = targets
        self.records: list[dict] = []
        self.shared: list[str] = []
        self.targets: list[dict] = []
        self._edit = threading.Lock()
        self.reload(conf)
        self.source = pathlib.PurePath(conf.get("source") or paths.HOUSE or paths.DATA)      # що копіюється
        self.restore_root = restore_root or pathlib.Path(conf.get("restore_root") or paths.DATA / "restore")
        self._run = runner or self._restic
        self._lock = threading.Lock()
        self._cache: tuple[float, list[dict]] | None = None
        self._snaps: dict[str, tuple[float, list[dict]]] = {}
        self.restore: dict | None = None            # останнє відновлення: стан і підсумок
        self._list = lister or self._ssh_list
        self._archives: dict[str, tuple[float, list[dict]]] = {}
        self._check_file = check_file
        self._checking = False                      # перевірка йде в ЦЬОМУ процесі
        self.verify = None                          # перевірка відновлення (backup_verify.Verify) — ставить ядро
        self._unsaved: dict[str, tuple] = {}        # підсумки перевірок, які не лягли на диск
        self._register_check()

    def recover(self) -> None:
        """Перевірка чи відновлення, які застало завершення їхнього процесу (AH-270): підсумок невідомий — так і кажемо.
        Кличе лише ядро: на старті й щоразу, як дивиться на копії."""
        for tid in [t["id"] for t in self.targets if "restic" in t]:
            self._lost_check(tid)
        with self._lock:
            for _st, tid in [] if self._checking else list(self._unsaved.values()):
                if kept := self._kept(tid):
                    self._write_check(kept, tid, 1)
        with self._lock:                            # позначка нового відновлення з'являється під цим самим замком
            try:
                st = json.loads(self._restore_file().read_text(encoding="utf-8"))
                if not isinstance(st, dict):
                    return
                owner = st.pop("owner", None)
                mine = isinstance(owner, dict) and owner == os_child.mark()
                if os_child.here(owner) and not mine or mine and self.restore and self.restore["state"] == "running":
                    return
                self._restore_file().unlink()
                if mine:                            # відновлення скінчилось, лише позначка тоді не прибралась
                    return
                text = f"Відновлення знімка {st['snapshot']}: {RESTORE_LOST}"
                self.restore = self.restore or dict(st, state="unknown", ok=None, result=RESTORE_LOST, finished=self._now())
            except (OSError, ValueError, KeyError):
                return
        self._tell("backups.restore", text)

    def _gone(self, st: dict) -> bool:
        """Чи скінчився процес, що вів цю перевірку. Не видно (запущена з вищими правами) — чекаємо не довше за її межу."""
        alive = os_child.here(st["owner"]) if st.get("owner") else None
        return not alive if alive is not None else self._now() - st.get("started", 0) > CHECK_TIMEOUT + 300

    def _lost_check(self, tid: str | None) -> None:
        if self._kept(tid):                        # про цю вже сказано, лише на диск не лягло
            return
        idle, st = not self._checking, self._check_read(tid)
        if st and st.get("state") == "running" and st.get("owner") and idle and not self._checking and self._gone(st):
            self._write_check(dict(st, state="unknown", ok=None, result=CHECK_LOST, finished=self._now()), tid)
            self._tell(CHECK_ACTION, f"Перевірка сховища restic: {CHECK_LOST}")

    def _tell(self, action: str, text: str) -> None:
        self.log.warning("бекапи: %s", text)
        journal = getattr(self.facade, "journal", None)
        if journal is not None:
            try:
                journal.add("ядро", action, None, text)
            except Exception as e:           # noqa: BLE001 — старт ядра від журналу не залежить
                self.log.warning("бекапи: рядок журналу не записано: %r", e)

    def _restore_file(self) -> pathlib.Path:
        return self._check_file.with_name("restore_running.json")

    def _mark_restore(self, st: dict | None) -> None:
        """Позначка «відновлення почато» на диску; не лягла — відновлюємо однаково."""
        for n in range(20):
            try:
                if st is None:
                    return self._restore_file().unlink(missing_ok=True)
                return write(self._restore_file(), json.dumps(dict(st, owner=os_child.mark()), ensure_ascii=False))
            except OSError as e:
                if n == 19 or st is not None:        # прибрати не дали — recover() спробує ще
                    return self.log.warning("відновлення: позначку не записано: %r", e)
                time.sleep(0.05)

    def _register_check(self) -> None:
        actions = getattr(self.facade, "actions", None)
        if actions is not None and any("restic" in t for t in self.targets):
            from .actions import Action, ActionError

            def check(params):
                try:
                    self.start_check("ui", (params or {}).get("target"))
                except BackupError as e:
                    raise ActionError(str(e)) from None
                return "Перевірку сховища запущено: підсумок з'явиться в картці копії."
            actions.register(Action(CHECK_ACTION, "Перевірити сховище restic", "confirm",
                                    "restic перечитає структуру сховища й перевірить, що знімки цілі. Нічого не змінює; "
                                    "триває кілька хвилин, копіювання в цей час не почнеться.",
                                    check, target="Restic на NAS"))

    # ---- записи копій (AH-179) ----
    def reload(self, conf: dict | None = None) -> None:
        """Перечитати записи з налаштувань: цілі для сторінки й завдання за розкладом."""
        if conf is None:
            conf = self.facade.config.get("backups", {}) or {}
        self.records = br.load(conf.get("records"), self.log)
        try:
            self.shared = br.clean_exclude(conf.get("exclude"))
        except br.RecordError as e:
            self.log.warning("бекапи: спільні виключення не прочитано: %s", e)
        own = [as_target(r) for r in self.records]
        ids = {t["id"] for t in own}
        self.targets = own + [t for t in (self._fixed if self._fixed is not None else load_targets(conf.get("targets"))) if t["id"] not in ids]
        self._cache = None
        self._snaps, self._archives = {}, {}
        jobs = getattr(self.facade, "jobs", None)
        if hasattr(jobs, "replace_defs"):
            jobs.replace_defs("backup", [br.job_row(r) for r in self.records])
        if getattr(self, "verify", None) is not None:       # перша копія з'явилась чи останню прибрано
            from . import backup_verify
            backup_verify.sync_job(self.facade, self.verify)

    def _busy(self, rec: dict) -> bool:
        return any(j["id"] == br.job_id(rec) and j.get("running") for j in self.facade.jobs.list())

    def _store(self, key: str, value, by: str, text: str) -> None:
        self.facade.config.set(f"backups.{key}", value)
        self.reload()
        self._register_check()
        self.facade.journal.add(by, "backups.settings", True, text)
        self.log.info("бекапи: %s (%s)", text, by)

    def save_record(self, raw: dict, confirmed: bool = False, by: str = "ui") -> dict:
        """Додати копію або змінити наявну (raw.id). Послаблення захисту — лише з підтвердженням."""
        with self._edit:
            rid = raw.get("id") if isinstance(raw, dict) else None
            old = next((r for r in self.records if r["id"] == rid), None)
            if rid and old is None:
                raise BackupError("Такої копії вже немає. Оновіть сторінку.")
            try:
                rec = br.clean(raw, old)
            except br.RecordError as e:
                raise BackupError(str(e)) from None
            for s in rec["sources"]:
                if (old is None or s not in old["sources"]) and not os.path.isdir(s):
                    raise BackupError(f"Теки {s} немає на цьому комп'ютері.")
            if text := br.clash(rec, self.records):
                raise BackupError(text)
            if old is None or old["dest"] != rec["dest"]:
                found = self.probe(rec["dest"])
                if not found["ok"]:
                    raise BackupError(found["result"])
            if old:
                if self._busy(old):
                    raise BackupError("Ця копія зараз робиться. Змініть налаштування, коли вона закінчиться.")
                reasons = br.weaker(old, rec)
                if reasons and not confirmed:
                    raise NeedsConfirmation(reasons)
                if old["dest"] != rec["dest"]:              # нове місце — нова історія: сховище можна створити
                    rec["create"] = True
                    run.write_state(rec["id"], last_ok=None, mount=None, alert=False, error="", since=self._now())
            else:
                rec["id"] = f"{rec['type']}-{uuid.uuid4().hex[:6]}"
                rec["create"] = True
                run.write_state(rec["id"], since=self._now())
            rows = [rec if r["id"] == rec["id"] else r for r in self.records] + ([] if old else [rec])
            self._store("records", rows, by, f"Копію «{rec['title']}» {'змінено' if old else 'додано'}")
            return self.describe()

    def delete_record(self, rid: str, by: str = "ui") -> dict:
        """Прибрати копію з розкладу. Уже зроблені копії лишаються там, де лежать."""
        with self._edit:
            old = next((r for r in self.records if r["id"] == rid), None)
            if old is None:
                raise BackupError("Такої копії вже немає. Оновіть сторінку.")
            if self._busy(old):
                raise BackupError("Ця копія зараз робиться. Змініть налаштування, коли вона закінчиться.")
            self._store("records", [r for r in self.records if r["id"] != rid], by, f"Копію «{old['title']}» прибрано з розкладу")
            return self.describe()

    def save_exclude(self, items, confirmed: bool = False, by: str = "ui") -> dict:
        with self._edit:
            try:
                new = br.clean_exclude(items if isinstance(items, list) else [])
            except br.RecordError as e:
                raise BackupError(str(e)) from None
            more = [x for x in new if x.lower() not in {y.lower() for y in self.shared}]
            if more and not confirmed:
                raise NeedsConfirmation(["з усіх копій зникне: " + ", ".join(more[:8])])
            self._store("exclude", new, by, "Змінено спільні виключення копій")
            return self.describe()

    def probe_raw(self, dest: dict) -> dict:
        return self.probe(br.clean_dest(dest))

    def probe(self, dest: dict) -> dict:
        """Чи доступне місце для копій: спроба запису й вільне місце. Нічого не лишає."""
        try:
            if dest.get("kind") == "ssh":
                q = shlex.quote(dest["path"])
                r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", dest["host"],
                                    f"p={q}; [ -d \"$p\" ] || p=$(dirname \"$p\"); [ -w \"$p\" ] && df -Pk \"$p\" | tail -1"],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                                   timeout=30, stdin=subprocess.DEVNULL)
                if r.returncode == 255:
                    return {"ok": False, "result": f"{dest['host']} не відповідає по SSH або не приймає ключ."}
                cols = r.stdout.split()
                if r.returncode or len(cols) < 6 or not cols[3].isdigit():
                    return {"ok": False, "result": f"Тека {dest['path']} на {dest['host']} недоступна для запису."}
                free = int(cols[3]) * 1024
            else:
                p = pathlib.Path(dest["path"])
                at = p if p.is_dir() else p.parent
                if not at.is_dir():
                    return {"ok": False, "result": f"Теки {dest['path']} немає, або сховище не відповідає."}
                with tempfile.NamedTemporaryFile(dir=at, prefix=".mozok-"):
                    pass
                free = shutil.disk_usage(at).free
        except subprocess.TimeoutExpired:
            return {"ok": False, "result": f"{dest['host']} не відповідає по SSH або не приймає ключ."}
        except OSError as e:
            return {"ok": False, "result": f"Записати в {dest.get('path')} не вдалося: {e.strerror or e}"}
        return {"ok": True, "result": f"Місце доступне, вільно {free / 2**30:.0f} ГБ", "free": free}

    # ---- для вартового ----
    def problems(self) -> list[tuple[str, str]]:
        """Копія задавніла або її зупинено не через недоступне сховище."""
        out = []
        for t in self.targets:
            rec = t.get("rec")
            if not rec:
                continue
            st, now = run.read_state(rec["id"]), self._now()
            last = st.get("last_ok") or st.get("since")
            if st.get("alert"):
                out.append((f"backup:{rec['id']}", f"Копію «{rec['title']}» не зроблено: {st.get('error')}"))
            elif last and now - last > t["limits"][1] * 3600:
                n = round((now - last) / 86400)
                out.append((f"backup:{rec['id']}", f"Копія «{rec['title']}» не оновлювалась {n} дн." + (f" Остання помилка: {st['error']}" if st.get("error") else "")))
        if self.verify is not None:                 # AH-262: чи з копії справді відновлюється
            out += self.verify.problems()
        return out

    def last_ok_for_job(self, job_id: str) -> float | None:
        """Час останньої вдалої копії за журналом скрипта — для надолуження пропущених запусків (AH-177)."""
        t = next((t for t in self.targets if t["job"] == job_id), None)
        return read_target(t, self._now())["last_ok"] if t else None

    # ---- стан цілей ----
    def describe(self) -> dict:
        now = self._now()
        with self._lock:
            if self._cache is None or now - self._cache[0] > 30:
                self._cache = (now, [read_target(t, now) for t in self.targets])
            targets = [dict(x) for x in self._cache[1]]
        jobs = {j["id"]: j for j in self.facade.jobs.list()}
        for x in targets:
            j = jobs.get(x["job"]) or {}
            x.update(schedule=j.get("schedule") or "", paused=bool(j.get("paused")), running=bool(j.get("running")),
                     next=j.get("next"), can_run=bool(j.get("can_run")))
            if x["checkable"]:
                x["check"] = self.check_state(x["id"])
        vs = self.verify.state() if self.verify is not None else None
        for x in targets:
            v = vs["targets"].get(x["id"]) if vs else None
            x["verify"] = v
            if v and (v["bad"] or v["stale"]) and x["state"] == "ok":
                x["state"] = "warn"                 # копія свіжа, але чи відновиться з неї — не перевірено або ні
        return {"verify": {k: vs[k] for k in ("running", "warn_days", "full")} if vs else None, "targets": targets, "restore": self.restore, "restore_root": str(self.restore_root),
                "check": self.check_state() if any("restic" in t for t in self.targets) else None,
                "records": [{k: r.get(k) for k in ("id", "title", "type", "sources", "dest", "schedule", "exclude", "keep", "max_gb")} for r in self.records],
                "exclude": self.shared, "defaults": {"keep": br.KEEP, "max_gb": br.MAX_GB, "source": str(self.source)}}

    # ---- архіви на Home Assistant (лише перелік) ----
    @staticmethod
    def _ssh_list(cfg: dict) -> str:
        """`назва|байт|час` на рядок. Лише читання: stat на файлах теки з архівами."""
        if not cfg.get("host"):
            d = pathlib.Path(cfg["dir"])
            if not d.is_dir():
                raise BackupError("Сховище не відповідає: перелік архівів недоступний.")
            return "\n".join(f"{p.name}|{p.stat().st_size}|{int(p.stat().st_mtime)}" for p in d.glob(cfg["pattern"]))
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", cfg["host"],
                            f"stat -c '%n|%s|%Y' {shlex.quote(cfg['dir'])}/{cfg['pattern']} 2>/dev/null"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=30)
        if r.returncode not in (0, 1):               # 1 — файлів за шаблоном немає; 255 — SSH не з'єднався
            raise BackupError("Home Assistant не відповів по SSH: перелік архівів недоступний.")
        return r.stdout

    def archives(self, refresh: bool = False, tid: str | None = None) -> list[dict]:
        t = self._pick("archives", tid, "Архівів на Home Assistant не налаштовано.")
        now = self._now()
        known = self._archives.get(t["id"])
        if not refresh and known and now - known[0] < 600:
            return known[1]
        try:
            raw = self._list(t["archives"])
        except subprocess.TimeoutExpired:
            raise BackupError("Home Assistant не відповів по SSH: перелік архівів недоступний.") from None
        except OSError as e:
            raise BackupError(f"Не вдалося запустити ssh: {e}") from None
        out = []
        for line in raw.splitlines():
            parts = line.strip().rsplit("|", 2)
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                out.append({"name": parts[0].rsplit("/", 1)[-1], "bytes": int(parts[1]), "time": int(parts[2])})
        out.sort(key=lambda x: (x["time"], x["name"]), reverse=True)
        self._archives[t["id"]] = (now, out)
        return out

    # ---- перевірка сховища restic (`restic check`) ----
    def _check_path(self, tid: str | None = None) -> pathlib.Path:
        """Перше сховище restic — у давньому файлі, решта — кожне у своєму."""
        ids = [t["id"] for t in self.targets if "restic" in t]
        return self._check_file if tid is None or tid not in ids[1:] else self._check_file.with_name(f"restic_check-{tid}.json")

    def _check_read(self, tid: str | None = None) -> dict | None:
        try:
            st = json.loads(self._check_path(tid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return st if isinstance(st, dict) else None

    def _kept(self, tid: str | None) -> dict | None:
        """Підсумок, який не ліг на диск, — доки там не з'явилась новіша перевірка (її міг почати інший процес)."""
        key = str(self._check_path(tid))
        st = self._unsaved.get(key)
        if st and ((self._check_read(tid) or {}).get("started") or 0) > (st[0].get("started") or 0):
            self._unsaved.pop(key, None)
            return None
        return st and st[0]

    def check_state(self, tid: str | None = None) -> dict | None:
        idle = not self._checking                  # до читання: перевірка могла скінчитись, доки ми читали
        if idle and (kept := self._kept(tid)):
            return {k: v for k, v in kept.items() if k != "owner"}
        st = self._check_read(tid)
        if st and st.get("state") == "running" and idle and not self._checking and (self._gone(st) or st.get("owner") == os_child.mark()):
            st.update(state="unknown", ok=None, result=CHECK_LOST)      # процес зник, не дописавши
        if st:
            st.pop("owner", None)
        return st

    def _write_check(self, st: dict, tid: str | None = None, tries: int = 8) -> None:
        path = self._check_path(tid)
        for attempt in range(tries):         # Windows не дає замінити файл, поки його саме читають: повторити
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
                self._unsaved.pop(str(path), None)
                return
            except OSError as e:
                if attempt == tries - 1:
                    self.log.warning("перевірка сховища: стан не записався: %r", e)
                    if st["state"] != "running":
                        self._unsaved[str(path)] = (st, tid)      # підсумок пам'ятаємо й допишемо, коли файл звільниться
                    return
                time.sleep(0.05)

    def start_check(self, by: str = "ui", tid: str | None = None) -> dict:
        cfg = self._cfg(tid)
        with self._lock:
            self._lost_check(tid)
            st = self.check_state(tid)
            if self._checking or (st and st.get("state") == "running"):
                raise BackupError("Перевірка сховища вже виконується.")
            if self.restore and self.restore["state"] == "running":
                raise BackupError("Іде відновлення. Перевірте сховище після нього.")
            self._checking = True
            st = {"state": "running", "started": self._now(), "finished": None, "ok": None, "result": "", "by": by, "owner": os_child.mark()}
            self._write_check(st, tid)
        threading.Thread(target=self._do_check, args=(cfg, st, tid), daemon=True, name="restic-check").start()
        return st

    def run_check(self, by: str, tid: str | None = None) -> dict:
        """Те саме, але в цьому потоці — для завдання за розкладом (окремий процес)."""
        cfg = self._cfg(tid)
        self._lost_check(tid)
        st = self.check_state(tid)
        if st and st.get("state") == "running":
            raise BackupError("Перевірка сховища вже виконується.")
        self._checking = True
        st = {"state": "running", "started": self._now(), "finished": None, "ok": None, "result": "", "by": by, "owner": os_child.mark()}
        self._write_check(st, tid)
        return self._do_check(cfg, st, tid)

    def _do_check(self, cfg: dict, st: dict, tid: str | None = None) -> dict:
        try:
            code, out, err = self._run(cfg, ["check"], CHECK_TIMEOUT)
            low = ((err or "") + (out or "")).lower()
            if code == 0:
                ok, text = True, "Помилок не знайдено."
            elif "already locked" in low or "unable to create lock" in low:
                ok, text = False, "Сховище зараз зайняте іншим процесом restic (напевно, йде копіювання). Спробуйте пізніше."
            else:
                ok, text = False, "restic знайшов помилки: " + ((err or out or "").strip().splitlines() or [f"код {code}"])[-1][:300]
        except subprocess.TimeoutExpired:
            ok, text = False, "Перевірка тривала понад 2 години й була зупинена."
        except BackupError as e:
            ok, text = False, str(e)
        except Exception as e:           # noqa: BLE001 — підсумок має дійти до людини
            ok, text = False, f"Не вдалося перевірити: {e}"
        st = dict({k: v for k, v in st.items() if k != "owner"}, state="done" if ok else "failed", ok=ok, result=text, finished=self._now())
        # Стан «завершено» пишеться останнім: хто побачив його, той уже бачить і запис у журналі, і може почати нову перевірку.
        journal = getattr(self.facade, "journal", None)
        if journal is not None:
            journal.add("ядро" if st["by"] == "ui" else st["by"], CHECK_ACTION, ok, f"Перевірка сховища restic: {text}")
        with self._lock:                 # побачив «завершено» раніше — start_check() зачекає тут, доки ми справді скінчимо
            self._write_check(st, tid, 40)
            self._checking = False
        self.log.info("перевірка сховища restic: %s", text)
        return st

    # ---- restic ----
    @staticmethod
    def _exe() -> str:
        base = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        found = sorted(base.glob("restic.restic_*/restic*.exe"), key=lambda p: p.stat().st_mtime)
        exe = str(found[-1]) if found else shutil.which("restic")
        if not exe:
            raise BackupError("Програму restic не знайдено на цьому комп'ютері.")
        return exe

    def _restic(self, cfg: dict, args: list[str], timeout: float) -> tuple[int, str, str]:
        # Пароль restic бере сам із файла на сховищі; сюди він не потрапляє.
        r = subprocess.run([self._exe(), "-r", str(cfg["repo"]), "--password-file", str(cfg["password_file"]), *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW, timeout=timeout)
        return r.returncode, r.stdout, r.stderr

    def _pick(self, kind: str, tid: str | None, absent: str) -> dict:
        t = next((t for t in self.targets if kind in t and tid in (None, t["id"])), None)
        if t is None:
            raise BackupError(absent)
        return t

    def _cfg(self, tid: str | None = None) -> dict:
        return self._pick("restic", tid, "Сховища з історією версій не налаштовано.")["restic"]

    def snapshots(self, refresh: bool = False, tid: str | None = None) -> list[dict]:
        now = self._now()
        t = self._pick("restic", tid, "Сховища з історією версій не налаштовано.")
        known = self._snaps.get(t["id"])
        if not refresh and known and now - known[0] < 600:
            return known[1]
        try:
            code, out, err = self._run(t["restic"], ["snapshots", "--json", "--no-lock"], 90)
        except subprocess.TimeoutExpired:
            raise BackupError("Сховище не відповіло за 90 с.") from None
        except OSError as e:
            raise BackupError(f"Не вдалося запустити restic: {e}") from None
        if code != 0:
            raise RepoError("Сховище не відкрилось: " + (err.strip().splitlines() or ["невідома помилка"])[-1][:200])
        snaps = []
        for s in json.loads(out or "[]"):
            try:
                ts = datetime.datetime.fromisoformat(s["time"][:19] + s["time"][-6:] if "+" in s["time"][-6:] or "-" in s["time"][-6:]
                                                     else s["time"][:19]).timestamp()
            except ValueError:
                continue
            sm = s.get("summary") or {}
            snaps.append({"id": s["short_id"], "time": ts, "files": sm.get("total_files_processed"),
                          "bytes": sm.get("total_bytes_processed"), "added": sm.get("data_added_packed"),
                          "paths": s.get("paths") or []})
        snaps.sort(key=lambda x: -x["time"])
        self._snaps[t["id"]] = (now, snaps)
        return snaps

    # ---- відновлення в окрему теку ----
    @staticmethod
    def _rel(path: str) -> str:
        path = (path or "").strip().replace(os.sep, "/").strip("/")
        if path and (len(path) > 300 or any(p in ("", ".", "..") or _NOT_NAME.search(p) for p in path.split("/"))):
            raise BackupError("Шлях має бути відносним до теки, що копіюється: наприклад «docs» або «repo/scripts».")
        return path

    def _split(self, t: dict, path: str) -> tuple[pathlib.PurePath, str]:
        """(тека, що копіюється; шлях у ній). Копіюється кілька тек — шлях починається з назви однієї з них."""
        rel = self._rel(path)
        src = [pathlib.PurePath(s) for s in t["rec"]["sources"]] if "rec" in t else [self.source]
        if len(src) == 1:
            return src[0], rel
        head, _, rest = rel.partition("/")
        found = next((s for s in src if s.name.lower() == head.lower()), None)
        if found is None:
            raise BackupError("Копіюється кілька тек: почніть шлях із назви однієї з них — " + ", ".join(s.name for s in src) + ".")
        return found, rest

    def copies(self, tid: str, refresh: bool = False) -> list[dict]:
        """Що можна відновити: знімки restic, архіви або єдиний поточний стан дзеркала."""
        t = next((t for t in self.targets if t["id"] == tid), None)
        if t is None:
            raise BackupError("Такої копії вже немає. Оновіть сторінку.")
        if "restic" in t:
            return self.snapshots(refresh, tid)
        if "archives" in t:
            return [{"id": a["name"], "time": a["time"], "bytes": None, "packed": a["bytes"]} for a in self.archives(refresh, tid)]
        last = run.read_state(tid).get("last_ok")
        return [{"id": "current", "time": last, "bytes": None}] if last else []

    def start_restore(self, snapshot: str, path: str = "", by: str = "ui", tid: str | None = None) -> dict:
        t = self._pick("restic", None, "Сховища з історією версій не налаштовано.") if tid is None else next((x for x in self.targets if x["id"] == tid), {})
        snap = next((s for s in (self.copies(t["id"]) if t else []) if s["id"] == snapshot), None)
        if snap is None:
            raise BackupError("Такого знімка немає. Оновіть перелік.")
        rel = self._rel(path)
        include = rel or None
        if rel:
            self._split(t, path)                      # відмовити зараз, а не посеред відновлення
        with self._lock:
            if self.restore and self.restore["state"] == "running":
                raise BackupError("Відновлення вже виконується. Дочекайтеся його завершення.")
            stamp = datetime.datetime.fromtimestamp(self._now()).strftime("%Y%m%d-%H%M%S")
            target = self.restore_root / f"{stamp}_{snap['id'].removesuffix('.tar.gz')}"
            need = snap.get("bytes") or 3 * snap.get("packed", 0)      # архів розпакується приблизно втричі
            if include is None and need:
                self.restore_root.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(self.restore_root).free
                if free < need + 5 * 2**30:
                    raise BackupError(f"Мало місця на диску: знімок {need / 2**30:.1f} ГБ, вільно {free / 2**30:.1f} ГБ. "
                                      "Відновіть окрему теку або звільніть місце.")
            self.restore = {"state": "running", "snapshot": snap["id"], "snapshot_time": snap["time"], "path": path.strip(), "from": t["id"],
                            "target": str(target), "started": self._now(), "finished": None, "ok": None, "result": ""}
            self._mark_restore(self.restore)
        self.facade.journal.add(by, "backups.restore", True,
                                f"Відновлення знімка {snap['id']}" + (f" («{path.strip()}»)" if include else "") + f" у {target}")
        how = self._from_restic if "restic" in t else self._from_archive if "archives" in t else self._from_mirror
        threading.Thread(target=self._do_restore, args=(t, how, snap["id"], include, target), daemon=True, name="restore").start()
        return dict(self.restore)

    def _from_restic(self, t: dict, sid: str, path: str | None, target: pathlib.Path) -> str:
        """Береться підтека знімка (`знімок:/C/House`): з повним шляхом restic спотикається об права на C:\\Users."""
        src = [(pathlib.PurePath(s), "") for s in t["rec"]["sources"]] if "rec" in t and not path else [self._split(t, path or "")]
        tail = ""
        for source, rel in src:
            inner = "/" + "/".join(p for p in (source.drive.strip("\\:").replace("\\", "/"), *source.parts[1:]) if p)
            args = ["restore", f"{sid}:{inner}", "--target", str(target / source.name), "--no-lock"] + (["--include", "/" + rel] if rel else [])
            code, out, err = self._run(t["restic"], args, 6 * 3600)
            tail = ((out or "").strip().splitlines() or [""])[-1]
            if code != 0:
                raise BackupError("restic завершився з помилкою: " + ((err or "").strip().splitlines() or [tail or f"код {code}"])[-1][:300])
        return tail[:300]

    def _from_archive(self, t: dict, name: str, path: str | None, target: pathlib.Path) -> str:
        """Розпакувати архів. Назви в ньому не ведуть за межі теки: шлях складається заново з перевірених частин."""
        a, tmp = t["archives"], None
        want = ""
        if path:
            source, rel = self._split(t, path)
            want = (source.name + ("/" + rel if rel else "")).lower()
        try:
            if a.get("host"):
                tmp = target.with_name(target.name + ".tar.gz")
                r = subprocess.run(["scp", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"{a['host']}:{a['dir']}/{name}", str(tmp)],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                                   timeout=6 * 3600, stdin=subprocess.DEVNULL)
                if r.returncode:
                    raise BackupError("Архів не передався через SSH: " + ((r.stderr or "").strip().splitlines() or ["невідома помилка"])[-1][:200])
            files = size = skipped = 0
            modes = []
            with tarfile.open(tmp or pathlib.Path(a["dir"]) / name, "r|gz") as tar:
                for m in tar:
                    low = m.name.lower()
                    if want and low != want and not low.startswith(want + "/"):
                        continue
                    parts = m.name.split("/")
                    if any(p in ("", ".", "..") or _NOT_NAME.search(p) or os.sep in p for p in parts):
                        skipped += m.isreg()
                        continue
                    dst = target.joinpath(*parts)
                    if m.isdir():
                        os.makedirs(run.long(dst), exist_ok=True)
                        modes.append((dst, m.mode))
                    elif m.isreg():
                        os.makedirs(run.long(dst.parent), exist_ok=True)
                        with open(run.long(dst), "wb") as f:
                            shutil.copyfileobj(tar.extractfile(m), f, 1 << 20)
                        os.utime(run.long(dst), (m.mtime, m.mtime))
                        if os.name != "nt" and m.mode & 0o777:
                            mirror_copy.set_mode(dst, m.mode)
                        files, size = files + 1, size + m.size
            for d, mode in reversed(modes) if os.name != "nt" else ():      # наприкінці: у теку без права запису файли вже не лягли б
                mirror_copy.set_mode(d, mode | 0o700)
        except tarfile.TarError as e:
            raise BackupError(f"Архів пошкоджений: {e}") from None
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        if skipped:                        # таких назв ця система не приймає: мовчки втрачати файл не можна
            return f"Відновлено файлів: {files}, {size / 2**30:.2f} ГБ. Пропущено через назву: {skipped}"
        return f"Відновлено файлів: {files}, {size / 2**30:.2f} ГБ" if files else ""

    def _from_mirror(self, t: dict, _sid: str, path: str | None, target: pathlib.Path) -> str:
        jobs = [(pathlib.PurePath(s), "") for s in t["rec"]["sources"]] if not path else [self._split(t, path)]
        for source, rel in jobs:
            src, dst = t["mirror"] / source.name / rel, target / source.name / rel
            one = src.is_file()
            if not one and not src.is_dir():
                return ""
            if os.name != "nt":
                bad = mirror_copy.back(str(src), str(dst))
                if bad:
                    raise BackupError(f"Частину файлів не скопійовано: {bad[0][:200]}")
                continue
            cmd = ["robocopy", str(src.parent if one else src), str(dst.parent if one else dst), *([src.name] if one else ["/E"]),
                   "/XJ", "/R:1", "/W:1", "/COPY:DAT", "/DCOPY:DAT", "/NFL", "/NDL", "/NP", "/NJH", "/NJS"]
            r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=6 * 3600, stdin=subprocess.DEVNULL)
            if r.returncode >= 8:
                raise BackupError(f"robocopy завершився з кодом {r.returncode}: частину файлів не скопійовано")
        return "Відновлено."

    def _do_restore(self, t: dict, how, sid: str, include: str | None, target: pathlib.Path) -> None:
        try:
            target.mkdir(parents=True, exist_ok=False)
            text = how(t, sid, include, target)
            if any(p.is_file() for p in target.rglob("*")) or not include and any(target.iterdir()):
                ok, text = True, text or "Відновлено."
            else:
                ok, text = False, "У знімку немає такого шляху: нічого не відновлено."
        except BackupError as e:
            ok, text = False, str(e)
        except subprocess.TimeoutExpired:
            ok, text = False, "Відновлення тривало понад 6 годин і було зупинене."
        except Exception as e:           # noqa: BLE001 — підсумок має дійти до людини
            ok, text = False, f"Не вдалося відновити: {e}"
        if not ok:
            for d in [*sorted((p for p in target.rglob("*") if p.is_dir()), reverse=True), target]:
                try:                     # порожні теки після невдачі прибрати; з файлами — лишити як є
                    d.rmdir()
                except OSError:
                    pass
        # «Завершено» — останнім: доки його немає, нового відновлення не почнуть, і позначка на диску точно ще ця.
        self.facade.journal.add("ядро", "backups.restore", ok, f"Відновлення знімка {sid}: {text}")
        self._mark_restore(None)
        with self._lock:
            self.restore.update(state="done" if ok else "failed", ok=ok, result=text, finished=self._now())
        self.log.info("відновлення %s у %s: %s", sid, target, text)


def register(reg, backups: Backups) -> None:
    """Перевірка вартового: свіжість кожної копії й відмови запобіжників."""
    from .checks import Check

    def rows():
        bad = dict(backups.problems())
        out = []
        for x in backups.describe()["targets"]:
            key = f"backup:{x['id']}"
            key = key if key in bad or key + ":verify" not in bad else key + ":verify"      # копія свіжа, але не відновлюється (AH-262)
            out.append({"id": key, "title": bad.get(key) or x["title"], "state": "warn" if key in bad else "ok" if x["last_ok"] else "unknown",
                        "detail": "" if x["last_ok"] is None else f"остання копія {time.strftime('%d.%m %H:%M', time.localtime(x['last_ok']))}"})
        if "backup:full-restore" in bad:
            out.append({"id": "backup:full-restore", "title": bad["backup:full-restore"], "state": "warn", "detail": ""})
        return out
    reg.register(Check("backups", "Свіжість копій", "backups", ("backup:",), "Копії свіжі", lambda _wd, _mem, _auth: (backups.recover(), backups.problems())[1],
                       "Кожна копія: чи робилась вчасно й чи не зупинив її запобіжник.", rows))


if __name__ == "__main__":   # завдання за розкладом: python -m aihome_cc.backups check
    import logging
    import types
    from .actions import Journal
    from .config import Config
    if sys.argv[1:] != ["check"]:
        sys.exit("usage: python -m aihome_cc.backups check")
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    bk = Backups(types.SimpleNamespace(journal=Journal(), config=Config(paths.CONFIG)), logging.getLogger("restic-check"))
    good = True
    for tid in [t["id"] for t in bk.targets if "restic" in t]:
        try:
            good = bk.run_check("розклад", tid)["ok"] and good
        except BackupError as e:
            print(e)
            good = False
    sys.exit(0 if good else 1)
