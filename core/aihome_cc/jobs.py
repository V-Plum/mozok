"""Завдання: скрипти за розкладом і пастки (API v1, AH-156).

Два види (jobs.yaml):
  native  — запускає ядро: окремий процес БЕЗ вікна (CREATE_NO_WINDOW), вивід у logs/jobs/<id>.log,
            таймаут, стан у state/jobs.json (останній запуск, код, тривалість, пауза);
  wintask — задача Планувальника Windows: стан читається одним прихованим запитом PowerShell,
            «запустити» й «пауза» — через schtasks. Після AH-177 це лише подієві задачі (підготовка до
            вимкнення комп'ютера); бекапи й служби веде ядро.

Жодне завдання не відкриває вікна: усі дочірні процеси стартують із CREATE_NO_WINDOW.

AH-177 — усе живе всередині Mozok:
  * задача Планувальника може мати блок `native:` — ту саму роботу як власне завдання ядра. Котра з
    двох діє, вирішує стан `mode` (міняє tools/migrate_tasks.py через API): "wintask" — як раніше,
    "native" — запускає ядро, а задача Windows вимкнена. Ідентифікатор і рядок на сторінці ті самі;
  * `native.service: true` — постійна служба: її тримає запущеною наглядач (services.py);
  * `manual: true` — завдання без розкладу, лише кнопкою;
  * `catch_up: true` — пропущений запуск надолужується: один раз, не одразу після старту ядра й не
    паралельно з іншим надолуженням;
  * пауза всього (`hold_fn`) — завдання за розкладом не стартують, служби працюють далі.
"""
from __future__ import annotations
import json
import os
import pathlib
import subprocess
import sys
import threading
import time

import yaml

from . import jobs_state, paths
from .os_process import NO_WINDOW

_DEFS = paths.JOBS
_STATE = paths.STATE / "jobs.json"
_LOGS = paths.LOGS / "jobs"
_LOG_KEEP = 256 * 1024          # байт журналу на завдання
_WIN_REFRESH = 120              # с між опитуваннями Планувальника
KICK_GRACE = 30                 # с після «запустити» / «перезапустити» / зняття паузи: служба ще піднімається
STARTUP_GRACE = 300             # с після старту ядра: те, що ще не піднялось, — «запускається», а не збій
CATCHUP_DELAY = 420             # с після старту ядра чи кінця паузи до першого надолуження
CATCHUP_GRACE = 2 * 3600        # наскільки останній вдалий запуск може бути старшим за період
LATE_OK = 300                   # запізнення, яке ще вважається «вчасно» (ядро щойно стартувало)
CATEGORIES = ("trap", "schedule", "service")
RISKS = ("safe", "confirm", "dangerous")
# Коди Планувальника, що не є збоєм: успіх, виконується, ще не запускалась, екземпляр уже працює.
_WIN_OK = {0, 0x41301, 0x41303, 0x41325, 0x800710E0}


INTERRUPTED = "ядро перезапустилось під час запуску: підсумок невідомий"


class JobError(Exception):
    """Текст показується користувачеві як є."""


def _hidden(cmd, timeout=60, **kw):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW, **kw)


def _next_daily(hhmm: str, now: float) -> float:
    h, m = (int(x) for x in hhmm.split(":"))
    lt = time.localtime(now)
    at = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, 0, 0, 0, -1))
    # Наступний день — за календарем, не «плюс 24 години»: у день переведення годинника це різні речі.
    return at if at > now else time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, h, m, 0, 0, 0, -1))


_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_DAYS_UK = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")


def _weekly(spec: str) -> tuple[int, str]:
    """`weekly: "sun 04:30"` → (день тижня 0…6, "04:30"). ValueError — якщо записано не так."""
    day, hhmm = str(spec).split()
    h, m = (int(x) for x in hhmm.split(":"))
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(spec)
    return _DAYS.index(day.lower()), f"{h:02d}:{m:02d}"


def _expand(v):
    """{code}, {data}, {house} у командах і теках → справжні шляхи цього встановлення."""
    if isinstance(v, str):
        for k, p in (("{code}", paths.CODE), ("{data}", paths.DATA), ("{house}", paths.house())):
            v = v.replace(k, str(p))
        return v
    if isinstance(v, list):
        return [_expand(x) for x in v]
    return {k: _expand(x) for k, x in v.items()} if isinstance(v, dict) else v


def _period(d: dict) -> float | None:
    """Період розкладу в секундах; None — завдання без розкладу."""
    if d.get("every_sec"):
        return float(d["every_sec"])
    return 7 * 86400.0 if d.get("weekly") else 86400.0 if d.get("daily") else None


def _check_native(jid: str, d: dict) -> None:
    if not isinstance(d.get("command"), list) or not d["command"]:
        raise ValueError(f"{jid}: native потребує command")
    if d.get("service"):
        return
    if not (d.get("every_sec") or d.get("daily") or d.get("weekly") or d.get("manual")):
        raise ValueError(f"{jid}: native потребує every_sec, daily, weekly або manual")
    if d.get("weekly"):
        _weekly(d["weekly"])
    if d.get("daily"):
        _next_daily(str(d["daily"]), 0.0)


def read_defs(rows: list) -> dict[str, dict]:
    """Рядки jobs.yaml → id → визначення, як їх побачить ядро (шляхи вже підставлено, і в id теж). Помилка — виняток."""
    defs = {}
    for d in _expand(rows):
        jid = str(d["id"])
        kind = d.get("kind")
        if kind == "native":
            _check_native(jid, d)
        elif kind == "wintask":
            if not d.get("task"):
                raise ValueError(f"{jid}: wintask потребує task")
            if d.get("native") is not None:
                if not isinstance(d["native"], dict):
                    raise ValueError(f"{jid}: native має бути словником")
                _check_native(jid, d["native"])
        else:
            raise ValueError(f"{jid}: невідомий kind")
        d.setdefault("category", "schedule")
        d.setdefault("risk", "confirm")
        if d["category"] not in CATEGORIES or d["risk"] not in RISKS:
            raise ValueError(f"{jid}: невідома category або risk")
        defs[jid] = d
    return defs


def _next_run(d: dict, now: float) -> float:
    """Наступний запуск власного завдання за розкладом (щоденний або щотижневий)."""
    if d.get("weekly"):
        day, hhmm = _weekly(d["weekly"])
        at = _next_daily(hhmm, now)
        while time.localtime(at).tm_wday != day:
            at = _next_daily(hhmm, at)
        return at
    return _next_daily(d["daily"], now)


_PS_QUERY = r"""
$names = ConvertFrom-Json $env:MOZOK_TASKS
$out = foreach ($n in $names) {
  $t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
  if (-not $t) { [pscustomobject]@{ name = $n; missing = $true }; continue }
  $i = $t | Get-ScheduledTaskInfo
  $tr = @($t.Triggers | ForEach-Object {
    [pscustomobject]@{ type = ($_.CimClass.CimClassName -replace 'MSFT_Task|Trigger', '')
      at = $(if ($_.StartBoundary -match 'T(\d\d:\d\d)') { $Matches[1] } else { '' })
      every = [string]$_.Repetition.Interval } })
  [pscustomobject]@{ name = $n; missing = $false; state = [string]$t.State; triggers = $tr
    last = $(if ($i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { ([datetimeoffset]$i.LastRunTime).ToUnixTimeSeconds() } else { 0 })
    next = $(if ($i.NextRunTime) { ([datetimeoffset]$i.NextRunTime).ToUnixTimeSeconds() } else { 0 })
    result = [int64]$i.LastTaskResult }
}
ConvertTo-Json @($out) -Depth 4 -Compress
"""


class JobRegistry:
    def __init__(self, log, defs: pathlib.Path = _DEFS, state: pathlib.Path = _STATE,
                 logs: pathlib.Path = _LOGS, now=time.time):
        self.log = log
        self._now = now
        self._kicked: dict[str, float] = {}        # служба → коли її щойно запустили чи зняли з паузи
        self._born = now()                         # старт ядра: до STARTUP_GRACE служба «ще запускається», а не «збій»
        self.services = None                       # services.ServiceSupervisor — ставить ядро
        self.hold_fn = None                        # () → bool: пауза всього (lifecycle)
        self.last_ok_fn = None                     # (id) → час останнього вдалого запуску з іншого джерела
        self._catchup_after = now() + CATCHUP_DELAY
        self._catchup_scan = True                  # на старті й після паузи — перевірити, що пропущено
        self._win_tried = False                    # Планувальник уже опитували (його «останній запуск» потрібен надолуженню)
        self._held = False
        self._defs_path, self._state_path, self._logs = defs, state, logs
        self._lock = threading.Lock()
        self._defs: dict[str, dict] = {}
        self._defs_mtime = None
        self._refused: dict[str, str] = {}         # AH-321: завдання, які не взято, і чому
        self._recheck = 0.0
        self.vet = None                            # чому цього завдання не можна запускати (Linux, os_trust.py)
        self._extra: dict[str, dict] = {}          # завдання плагінів (AH-159)
        self._running: dict[str, float] = {}       # id → час старту
        self._win: dict[str, dict] = {}            # назва задачі → останній стан
        self._win_at = 0.0
        self._st: dict = {}
        self._blind = False                        # jobs.json є, але зайнятий: чия пауза, невідомо — нічого не запускаємо й не пишемо
        self._lost: float | None = None            # коли виявилось, що стан зіпсований і копії немає: завдання, про які нічого не відомо, — на паузу
        self._defs_read = False                    # jobs.yaml прочитано хоч раз
        self._held_ids: set[str] = set()           # уже поставлені так на паузу: зняту людиною паузу не повертаємо
        self._told: list[tuple[bool | None, str]] = []
        self._copy = jobs_state.Copy(state, now)
        self._interrupted: list[tuple[str, float]] = []
        for pause in (0, 0.2, 0.5):
            time.sleep(pause)
            if self._load():
                break
        self.reload()

    def _load(self) -> bool:
        """Прочитати паузи й позначки. False — файл зайнятий."""
        try:
            st, how = jobs_state.read(self._state_path)
        except OSError as e:
            if not self._blind:
                self.log.warning("завдання: стан не читається (%r): доки не прочитаю, за розкладом нічого не запускаю", e)
            self._blind = True
            return False
        self._st, self._blind = {**self._st, **st}, False
        if how:
            self.log.error("завдання: %s", how)
            self._told.append((how == jobs_state.RESTORED, how))
            self._lost = self._now() if how == jobs_state.LOST else None
            for v in st.values():                       # копія могла відстати: «наступний запуск» із неї — це вже минулий
                v.pop("next", None)
        # Завдання, яке застав збій ядра (AH-260): підсумок невідомий — так і показуємо, а не мовчимо.
        for jid, st in self._st.items():
            since = st.pop("running_since", None) if isinstance(st, dict) else None
            if isinstance(since, (int, float)) and not isinstance(since, bool):
                st.update(last_start=since, last_end=None, last_code=None, last_ms=None, last_note=INTERRUPTED, last_unknown=True)
                st.pop("catching", None)                # надолуження теж обірвалось: наступний запуск — звичайний
                self._interrupted.append((jid, since))
        if self._interrupted or how == jobs_state.RESTORED:      # утрачене пишемо разом із паузами, не раніше
            try:
                self._save()                            # щоб другий збій поспіль не повідомив про те саме ще раз
            except OSError as e:
                self.log.warning("завдання: стан після збою не записано: %r", e)
        elif not how:
            self._spare()
        self._hold_unknown(self._defs)
        return True

    def _unseen(self) -> bool:
        """Стан утрачено, а jobs.yaml є, але ще не прочитаний: чиї паузи ставити, невідомо."""
        return self._lost is not None and not self._defs_read and self._defs_path.exists()

    def _spare(self) -> None:
        try:
            self._copy.keep(self._st)
        except OSError as e:                            # без копії працюємо, як працювали; наступний запис спробує ще раз
            self.log.warning("завдання: копію стану не записано: %r", e)

    def _hold_unknown(self, ids) -> None:
        """Стан утрачено: чиє завдання стояло на паузі, невідомо, тож не запускаємо жодного. Завдання плагінів і копій
        приходять слідом за файлом, тому це діє й для них ще кілька хвилин; створене людиною пізніше — вже ні. Під замком."""
        if self._lost is None or self._now() - self._lost > STARTUP_GRACE:
            return
        new = [j for j in ids if j in self._defs and j not in self._held_ids and (self._defs[j]["kind"] == "native" or self.mode(j))]
        self._held_ids.update(new)
        for j in new:
            self._s(j).update(paused=True, lost=True)
        if new:
            try:
                self._save()
            except OSError as e:
                self.log.warning("завдання: паузи після втрати стану не записано: %r", e)

    @property
    def lost(self) -> bool:
        """Є завдання, які людина ще не переглянула після втрати стану."""
        return any(v.get("lost") for j, v in self._st.items() if j in self._defs)

    def told(self) -> list[tuple[bool | None, str]]:
        """Що сталося з файлом стану, — один раз, для журналу."""
        with self._lock:
            out, self._told = self._told, []
            return out

    @property
    def blind(self) -> bool:
        return self._blind

    def _whose(self, jid: str) -> None:
        """Подоба завдання (ядра чи Windows) записана там само, де й паузи; для звичайної задачі Windows файл не потрібен."""
        if self._defs[jid]["kind"] == "native" or self.mode(jid):
            with self._lock:
                self._see()

    def _see(self) -> None:
        """Перед дією людини: без прочитаних пауз діяти не можна."""
        if self._blind and not self._load():
            raise JobError("Стан завдань зараз не читається (файл зайнятий). Спробуйте за мить.")
        if self._unseen():
            raise JobError("Стан завдань зіпсовано, а jobs.yaml не читається. Спершу виправте jobs.yaml.")

    # ---- визначення ----
    def _doubt(self, d: dict) -> str:
        return self.vet(d) if self.vet is not None else ""

    def definitions(self) -> list[dict]:
        return list(self._defs.values())

    def reload(self) -> None:
        try:
            mtime = self._defs_path.stat().st_mtime
        except OSError:
            return
        if mtime == self._defs_mtime and not (self._refused and self._now() >= self._recheck):
            return                                # права могли виправити, не чіпаючи jobs.yaml: таке перевіряємо раз на хвилину
        self._recheck = self._now() + 60
        try:
            raw = yaml.safe_load(self._defs_path.read_text(encoding="utf-8")) or {}
            defs = read_defs(raw.get("jobs") or [])
            refused = {j: why for j, d in defs.items() if (why := self._doubt(d))}
            for jid, why in refused.items():      # AH-321: чужий код не запускаємо; решта завдань діє
                title = defs.pop(jid).get("title") or jid
                if self._refused.get(jid) != why:
                    self.log.error("завдання «%s» не взято: %s", jid, why)
                    self._told.append((False, f"Завдання «{title}» не запускається. {why}"))
            again, self._refused = self._defs_mtime == mtime and refused == self._refused, refused
            if again:
                return
            for jid, d in defs.items():
                if d["kind"] == "native" and d.get("start_paused") and jid not in self._st:      # нове завдання, яке вмикає людина
                    self._st[jid] = {"paused": True}
            self._defs, self._defs_mtime = {**{k: v for k, v in self._extra.items() if k not in defs}, **defs}, mtime
            self._win_at = 0.0
            with self._lock:
                if self._lost is not None and not self._defs_read:      # лише тепер видно, що ставити на паузу
                    self._lost = self._now()
                self._defs_read = True
                self._hold_unknown(defs)
            self.log.info("завдання: прочитано %d із %s", len(defs), self._defs_path.name)
        except Exception as e:      # зіпсований файл не має зупиняти вже відомі завдання
            if self._defs_mtime != mtime:
                self.log.warning("завдання: jobs.yaml не прочитано (%r) — лишаю попередній перелік", e)
            self._defs_mtime = mtime

    def add_defs(self, plugin: str, rows: list[dict]) -> None:
        """Завдання плагіна: id отримує префікс «<плагін>.», помилка в описі — ValueError."""
        for d in _expand(rows):
            jid = f"{plugin}.{d['id']}"
            _check_native(jid, d)
            d = {**d, "id": jid, "kind": "native"}
            d.setdefault("category", "service" if d.get("service") else "schedule")
            d.setdefault("risk", "confirm")
            if not d.get("title") or d["category"] not in CATEGORIES or d["risk"] not in RISKS:
                raise ValueError(f"{jid}: немає title або невідома category чи risk")
            if self._doubt(d):
                raise ValueError(self._doubt(d))
            if d.get("start_paused") and jid not in self._st:
                self._st[jid] = {"paused": True}
            self._extra[jid] = d
            self._defs.setdefault(jid, d)
            with self._lock:
                self._hold_unknown([jid])

    def replace_defs(self, group: str, rows: list[dict]) -> None:
        """Завдання, які веде саме ядро за власними налаштуваннями (копії, AH-179): весь перелік групи наново."""
        rows = {d["id"]: {**d, "group": group} for d in _expand(rows)}
        for jid, d in rows.items():
            _check_native(jid, d)
        with self._lock:
            same = lambda d: (d.get("group"), d.get("daily"), d.get("weekly"))
            for jid, d in rows.items():
                if jid in self._defs and same(self._defs[jid]) != same(d) and self._defs[jid].get("group") == group:
                    self._s(jid).pop("next", None)      # розклад змінено — порахувати наступний запуск заново
            keep = lambda defs: {k: v for k, v in defs.items() if v.get("group") != group}
            self._extra = {**keep(self._extra), **rows}
            self._defs = {**rows, **keep(self._defs)}
            self._hold_unknown(rows)

    def _save(self) -> None:
        if self._blind and not self._load():             # на диску — паузи, яких ми не бачили: не затираємо
            raise OSError("jobs.json is busy")
        if self._unseen():                               # справний файл без цих завдань означав би, що пауз у них немає
            raise OSError("jobs.yaml is not read yet")
        jobs_state.write(self._state_path, json.dumps(self._st, ensure_ascii=False))
        self._spare()

    def _s(self, jid: str) -> dict:
        return self._st.setdefault(jid, {})

    def interrupted(self) -> list[dict]:
        """Завдання, які застав минулий збій ядра, — один раз, для журналу."""
        with self._lock:
            left, self._interrupted = self._interrupted, []
            out = []
            for jid, since in left:
                d = self._defs.get(jid) or self._extra.get(jid) or {}
                out.append({"id": jid, "title": d.get("title") or jid, "started": since})
            return out

    def flush(self) -> None:
        """Записати стан зараз (ядро завершується)."""
        with self._lock:
            if not self._blind and not self._unseen():
                self._save()

    # ---- дві подоби одного завдання (AH-177) ----
    def _eff(self, jid: str) -> dict:
        """Чинне визначення: задача Windows із блоком native у режимі "native" — власне завдання ядра."""
        d = self._defs[jid]
        if d["kind"] == "wintask" and d.get("native") and (self._st.get(jid) or {}).get("mode") == "native":
            return {**{k: v for k, v in d.items() if k != "native"}, **d["native"], "kind": "native", "dual": True}
        return d

    def mode(self, jid: str) -> str | None:
        """"native" | "wintask" для завдання з двома подобами; None — подоба одна."""
        d = self._defs[jid]
        if d["kind"] != "wintask" or not d.get("native"):
            return None
        return "native" if (self._st.get(jid) or {}).get("mode") == "native" else "wintask"

    def set_mode(self, jid: str, mode: str) -> None:
        """Хто веде завдання: ядро ("native") чи Планувальник ("wintask"). Саму задачу Windows не чіпає."""
        if mode not in ("native", "wintask"):
            raise JobError("mode: native або wintask")
        if self.mode(jid) is None:
            raise JobError("У цього завдання одна подоба: перемикати нічого.")
        with self._lock:
            if jid in self._running:
                raise JobError("Завдання зараз виконується: перемкніть, коли закінчить.")
            self._see()
            st = self._s(jid)
            if mode == "native":
                st["mode"] = "native"
                st["paused"] = False
            else:
                st.pop("mode", None)
            for k in ("next", "catchup", "lost"):
                st.pop(k, None)
            self._save()
        self._win_at = 0.0
        self.log.info("завдання '%s': тепер веде %s", jid, "ядро" if mode == "native" else "Планувальник Windows")

    def service_defs(self) -> dict[str, dict]:
        """Служби, які має тримати ядро: id → визначення (лише в режимі native і не на паузі)."""
        out = {}
        for jid in () if self._blind else self._defs:
            d = self._eff(jid)
            if d["kind"] == "native" and d.get("service") and not (self._st.get(jid) or {}).get("paused"):
                out[jid] = d
        return out

    def _last_ok(self, jid: str, d: dict) -> float | None:
        """Останній вдалий запуск: власний, задачі Windows або з журналу скрипта (бекапи)."""
        seen = [(self._st.get(jid) or {}).get("last_ok")]
        w = self._win.get(self._defs[jid].get("task") or "")
        if w and not w.get("missing") and (int(w.get("result") or 0) & 0xFFFFFFFF) in _WIN_OK:
            seen.append(w.get("last") or None)
        if self.last_ok_fn:
            try:
                seen.append(self.last_ok_fn(jid))
            except Exception:      # noqa: BLE001 — стороннє джерело лише уточнює
                pass
        seen = [float(x) for x in seen if x]
        return max(seen) if seen else None

    def _overdue(self, jid: str, d: dict, now: float) -> bool:
        period = _period(d)
        last = self._last_ok(jid, d)
        return bool(period and last and now - last > period + CATCHUP_GRACE)

    def _scan_catchup(self, now: float) -> None:
        for jid in self._defs:
            d = self._eff(jid)
            st = self._s(jid)
            if (d["kind"] == "native" and d.get("catch_up") and not d.get("service") and not st.get("paused")
                    and jid not in self._running and not st.get("catchup") and self._overdue(jid, d, now)):
                st["catchup"] = True
                self.log.info("завдання '%s': останній вдалий запуск задавній — надолужу", jid)

    # ---- власні завдання ----
    def due(self, now: float) -> list[str]:
        """Власні завдання, яким час запускатись."""
        out = []
        held = bool(self.hold_fn and self.hold_fn())
        with self._lock:
            if self._blind and not self._load():
                return out
            if held:
                self._held = True
                return out
            if self._held:           # пауза щойно скінчилась: пропущене — через надолуження, не все разом
                self._held = False
                self._catchup_after = now + CATCHUP_DELAY
                self._catchup_scan = True
            for jid in self._defs:
                d = self._eff(jid)
                st = self._s(jid)
                if (d["kind"] != "native" or d.get("service") or d.get("manual")
                        or jid in self._running or st.get("paused")):
                    continue
                nxt = st.get("next")
                if nxt is None:      # перший раз: інтервальні — одразу, щоденні — у свій час
                    nxt = now if d.get("every_sec") else _next_run(d, now)
                    st["next"] = nxt
                if now < nxt:
                    continue
                if d.get("every_sec") or now - nxt <= LATE_OK:
                    out.append(jid)
                    continue
                # Час запуску минув, поки ядро не працювало або стояла пауза: не запускати навздогін усе разом.
                st["next"] = _next_run(d, now)
                self._catchup_scan = True
                self.log.info("завдання '%s': запуск о %s пропущено", jid,
                              time.strftime("%d.%m %H:%M", time.localtime(nxt)))
            if self._catchup_scan and (self._win_tried or not any(
                    d["kind"] == "wintask" for d in self._defs.values())):
                self._catchup_scan = False
                self._scan_catchup(now)
            if now >= self._catchup_after and not any(self._s(j).get("catching") for j in self._running):
                for jid in self._defs:
                    st = self._s(jid)
                    if not st.get("catchup") or jid in self._running or jid in out:
                        continue
                    d = self._eff(jid)
                    st.pop("catchup", None)
                    if d["kind"] == "native" and not st.get("paused") and self._overdue(jid, d, now):
                        st["catching"] = True
                        out.append(jid)
                        break            # по одному: наступне — коли це закінчить
        return out

    def start(self, jid: str, manual: bool = False) -> None:
        """Запускає власне завдання у фоновому потоці; повертається одразу."""
        with self._lock:
            self._see()
            d = self._eff(jid)
            if d["kind"] != "native" or d.get("service"):
                raise JobError("Це завдання ядро не запускає.")
            if jid in self._running:
                raise JobError("Завдання вже виконується.")
            now = self._now()
            self._running[jid] = now
            st = self._s(jid)
            st["running_since"] = time.time()       # на диск до запуску: після збою ядра буде видно, що завдання йшло
            if d.get("manual"):
                st.pop("next", None)
            elif (not manual or d.get("every_sec")) and not st.get("catching"):
                st["next"] = now + d["every_sec"] if d.get("every_sec") else _next_run(d, now)
            try:
                self._save()
            except OSError as e:                    # позначка — для звіту після збою; завдання через неї не скасовується
                self.log.warning("завдання '%s': позначку «почато» не записано: %r", jid, e)
        threading.Thread(target=self._run, args=(jid, d), daemon=True, name=f"job-{jid}").start()

    def _run(self, jid: str, d: dict) -> None:
        t0 = time.time()
        exe = pathlib.Path(sys.executable)
        swap = {"python": exe.with_name("python.exe"), "pythonw": exe.with_name("pythonw.exe")}
        cmd = [str(swap[a] if a in swap and swap[a].exists() else sys.executable if a in swap else a) for a in d["command"]]
        code, note = None, ""
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=float(d.get("timeout_sec", 600)),
                               creationflags=NO_WINDOW, cwd=d.get("cwd") or None,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"), stdin=subprocess.DEVNULL)
            code = r.returncode
            text = (r.stdout + r.stderr).decode("utf-8", errors="replace")
        except subprocess.TimeoutExpired as e:
            note, text = "таймаут", ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", errors="replace")
        except Exception as e:
            note, text = f"не запустилось: {e!r}"[:200], ""
        dur = time.time() - t0
        self._append_log(jid, t0, code, note, dur, text)
        with self._lock:
            self._running.pop(jid, None)
            st = self._s(jid)
            st.pop("running_since", None)
            st.pop("last_unknown", None)
            st.update(last_start=t0, last_end=time.time(), last_code=code, last_note=note, last_ms=int(dur * 1000))
            if st.pop("catching", None):
                self._catchup_after = max(self._catchup_after, self._now() + 60)   # перепочинок між надолуженнями
            if code == 0:
                st["last_ok"] = t0
            st["runs"] = st.get("runs", 0) + 1
            if code != 0:
                st["fails"] = st.get("fails", 0) + 1
                st["last_fail"] = t0
            if not d.get("every_sec"):
                self._copy.stale()                  # за старою копією добовий запуск «надолужили» б удруге
            self._save()
        if code != 0:
            self.log.warning("завдання '%s': %s", jid, note or f"код {code}")

    def _append_log(self, jid, t0, code, note, dur, text) -> None:
        try:
            self._logs.mkdir(parents=True, exist_ok=True)
            p = self._logs / f"{jid}.log"
            head = f"--- {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t0))} · {dur:.1f} с · " \
                   f"{note or ('ok' if code == 0 else f'код {code}')}\n"
            old = p.read_bytes()[-_LOG_KEEP:] if p.exists() else b""
            p.write_bytes(old + (head + (text.rstrip() + "\n" if text.strip() else "")).encode("utf-8"))
        except Exception as e:
            self.log.warning("завдання '%s': журнал не записано: %r", jid, e)

    def log_tail(self, jid: str, lines: int = 200) -> str:
        if jid not in self._defs:
            raise KeyError(jid)
        p = self._logs / f"{jid}.log"
        if not p.exists():
            return ""
        return "\n".join(p.read_bytes()[-_LOG_KEEP:].decode("utf-8", errors="replace").splitlines()[-lines:])

    # ---- задачі Windows ----
    def refresh_windows(self, force: bool = False) -> None:
        names = sorted({d["task"] for d in self._defs.values() if d["kind"] == "wintask"})
        if not names or os.name != "nt" or (not force and time.time() - self._win_at < _WIN_REFRESH):
            return
        self._win_at = time.time()
        self._win_tried = True
        try:
            r = _hidden(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_QUERY],
                        env=dict(os.environ, MOZOK_TASKS=json.dumps(names)))
            data = json.loads(r.stdout.decode("utf-8", errors="replace") or "[]")
            self._win = {x["name"]: x for x in data}
            self._settle()
        except Exception as e:
            self.log.warning("завдання: Планувальник не опитано: %r", e)

    def _settle(self) -> None:
        """Після втрати стану: задача Windows увімкнена — отже, її й веде Windows, і переглядати тут нічого."""
        with self._lock:
            done = [j for j, d in self._defs.items() if d["kind"] == "wintask" and (self._st.get(j) or {}).get("lost")
                    and (self._win.get(d["task"]) or {}).get("state") in ("Ready", "Running", "Queued")]
            for j in done:
                self._st[j].pop("lost")
                self._st[j].pop("paused", None)
            if done:
                self._save()

    def _schtasks(self, *args) -> None:
        if os.name != "nt":
            raise JobError("Задачі Планувальника є лише у Windows.")
        r = _hidden(["schtasks", *args], timeout=30)
        if r.returncode != 0:
            raise JobError("Планувальник Windows відмовив: " +
                           (r.stderr.decode("cp866", errors="replace").strip()[:160] or f"код {r.returncode}"))

    # ---- керування ----
    def run_now(self, jid: str, force: bool = False) -> str:
        """force — для дій ядра з власним підтвердженням (плановий перезапуск комп'ютера)."""
        self._whose(jid)
        d = self._eff(jid)
        if d["risk"] == "dangerous" and not force:
            raise JobError("Це завдання із застосунку не запускається.")
        if d["kind"] == "native" and d.get("service"):
            if self.services is None:
                raise JobError("Наглядач служб не працює.")
            self.services.restart(jid)
            self._kicked[jid] = self._now()
            return "Службу перезапущено."
        if d["kind"] == "native":
            self.start(jid, manual=True)
        else:
            self._schtasks("/run", "/tn", d["task"])
            self.refresh_windows(force=True)
        return "Завдання запущено."

    def set_paused(self, jid: str, paused: bool) -> None:
        self._whose(jid)
        d = self._eff(jid)
        if d["kind"] == "native":
            with self._lock:
                self._see()
                st = self._s(jid)
                st["paused"] = paused
                st.pop("catchup", None)
                st.pop("lost", None)
                if not paused:
                    self._kicked[jid] = self._now()
                    st.pop("next", None)
                    self._catchup_scan = True
                self._save()
        else:
            self._schtasks("/change", "/tn", d["task"], "/disable" if paused else "/enable")
            if (self._st.get(jid) or {}).get("lost"):    # людина подивилась і вирішила: далі веде Windows
                with self._lock:
                    self._st[jid].pop("lost", None)      # могло зникнути, поки працював schtasks
                    self._st[jid].pop("paused", None)
                    self._save()
            self.refresh_windows(force=True)

    # ---- подання ----
    @staticmethod
    def _schedule_text(d: dict, win: dict | None) -> str:
        if d["kind"] == "native":
            if d.get("service"):
                return "працює постійно"
            if d.get("manual"):
                return "вручну або за потребою"
            if d.get("daily"):
                return f"щодня о {d['daily']}"
            if d.get("weekly"):
                day, hhmm = _weekly(d["weekly"])
                return f"щотижня, {_DAYS_UK[day]} о {hhmm}"
            n = int(d["every_sec"])
            return f"кожні {n // 60} хв" if n >= 120 and n % 60 == 0 else "щохвилини" if n == 60 else f"кожні {n} с"
        if d["category"] == "service":
            return "працює постійно"
        for t in (win or {}).get("triggers") or []:
            if t.get("type") == "Daily":
                return f"щодня о {t.get('at')}"
            if t.get("type") == "Time" and not t.get("every"):
                return "вручну або за потребою"
            if t.get("type") == "Logon":
                return "при вході в систему"
            if t.get("type") == "Event":
                return "за подією системи"
        return ""

    def list(self) -> list[dict]:
        self.reload()
        out = []
        now = time.time()
        for jid in self._defs:
            d = self._eff(jid)
            base = {"id": jid, "title": d.get("title") or jid, "summary": d.get("summary") or "",
                    "kind": d["kind"], "category": d["category"], "risk": d["risk"],
                    "watch": d.get("watch", True), "can_run": d["risk"] != "dangerous",
                    "mode": self.mode(jid)}
            if d["kind"] == "native" and d.get("service"):
                st = self._st.get(jid) or {}
                sv = (self.services.status(jid) if self.services else None) or {}
                paused = bool(st.get("paused"))
                # Одразу після старту ядра служба, яка ще не падала, — «запускається», а не збій.
                # Те саме кілька секунд після «запустити», «перезапустити» чи зняття паузи. Помилка запуску — збій одразу.
                fresh = self._now() - self._born < STARTUP_GRACE and not sv.get("crashes")
                kicked = 0 <= self._now() - self._kicked.get(jid, float("-inf")) < KICK_GRACE
                warming = not sv.get("running") and not sv.get("note") and (fresh or kicked)
                base.update(kind="service", schedule=self._schedule_text(d, None), paused=paused,
                            running=False, alive=bool(sv.get("running")), last=sv.get("started"), last_ms=None,
                            next=None, runs=sv.get("starts", 0), fails=sv.get("crashes", 0), has_log=True,
                            starting=warming and not paused,
                            state="unknown" if paused or warming else "ok" if sv.get("running") else "warn",
                            result="" if paused else "запускається" if warming else
                            sv.get("note") or ("ok" if sv.get("running") else "не запущено"))
            elif d["kind"] == "native":
                st = self._st.get(jid) or {}
                running = jid in self._running
                code = st.get("last_code")
                failed = "last_start" in st and code != 0
                base.update(schedule=self._schedule_text(d, None), paused=bool(st.get("paused")),
                            running=running, last=st.get("last_start"), last_ms=st.get("last_ms"),
                            next=None if st.get("paused") or d.get("manual") else st.get("next"),
                            catch_up=bool(st.get("catchup") or st.get("catching")),
                            state="unknown" if st.get("paused") or "last_start" not in st or st.get("last_unknown") else "warn" if failed else "ok",
                            result=("" if "last_start" not in st else st.get("last_note") or
                                    ("ok" if code == 0 else f"код {code}")),
                            runs=st.get("runs", 0), fails=st.get("fails", 0), has_log=True)
            else:
                w = self._win.get(d["task"])
                if not w:
                    base.update(schedule="", paused=False, running=False, last=None, last_ms=None, next=None,
                                state="unknown", result="ще не опитано", runs=None, fails=None, has_log=False)
                elif w.get("missing"):
                    base.update(schedule="", paused=False, running=False, last=None, last_ms=None, next=None,
                                state="warn", result="задачі немає в Планувальнику", runs=None, fails=None,
                                has_log=False, can_run=False)
                else:
                    res = int(w.get("result") or 0) & 0xFFFFFFFF
                    paused = w.get("state") == "Disabled"
                    running = w.get("state") == "Running"
                    stopped_service = d["category"] == "service" and not running and not paused
                    bad = res not in _WIN_OK or stopped_service
                    base.update(schedule=self._schedule_text(d, w), paused=paused, running=running,
                                last=w.get("last") or None, last_ms=None,
                                next=None if paused else (w.get("next") or None),
                                state="unknown" if paused else "warn" if bad else "ok",
                                result=("не запущено" if stopped_service else "ok" if res in _WIN_OK
                                        else f"код 0x{res:X}"),
                                runs=None, fails=None, has_log=False)
            if (self._st.get(jid) or {}).get("lost"):
                base.update(result="стан завдань було зіпсовано: перегляньте й зніміть паузу, якщо воно потрібне" if d["kind"] == "native" else
                            "стан завдань було зіпсовано: якщо зняти паузу, це завдання вестиме Планувальник Windows")
            if self._blind and (d["kind"] == "native" or base["mode"]):      # чи на паузі й чиє воно, зараз невідомо
                base.update(state="unknown", result="стан не читається: файл зайнятий", next=None, starting=False)
            out.append(base)
        return out
