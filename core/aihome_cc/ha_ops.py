"""Контрольовані оновлення й перезапуски Home Assistant (AH-158).

Один прогін = послідовність кроків із записом кожного: знімок стану → (перевірка конфігурації) → вікно
тиші → дія → очікування → стабілізація → порівняння «до/після» → звіт. Так само, як це робилось руками
(`ha_update\\ha_snapshot.py`, `watchdog\\maintenance.py ha N`), але кнопкою й з однаковим звітом щоразу.

Усе через API Home Assistant токеном користувача-агента: REST (`update.install`, `homeassistant.restart`,
`hassio.*`, перезавантаження запису конфігурації) і WebSocket `supervisor/api` (додатки, версія ОС). SSH не потрібен.
Одночасно — один прогін. Прошивки пристроїв (зокрема замків) звідси не ставляться.
"""
from __future__ import annotations
import datetime
import json
import pathlib
import secrets
import subprocess
import sys
import threading
import time
import urllib.error

from . import paths
from . import generic_watch
from . import updates as updates_mod
from .home import HomeError, link

DIR = paths.STATE / "ha_ops"
MAINTENANCE = paths.house("watchdog", "maintenance.py")
PC_REBOOT_TASK = "AIHome Planned Reboot"
NO_WINDOW = 0x08000000
KEEP_RUNS = 20
SYSTEM = updates_mod.SYSTEM
CORE, OS, SUPERVISOR = (e for e, _ in sorted(SYSTEM.items(), key=lambda kv: kv[1]))
# хвилин тиші й скільки чекати на завершення (с) — за видом дії
QUIET = {"core": 20, "os": 30, "host": 30, "supervisor": 10, "software": 10, "addon": 10, "entry": 0}
WAIT = {"core": 30 * 60, "os": 45 * 60, "host": 20 * 60, "supervisor": 15 * 60, "software": 20 * 60, "addon": 5 * 60, "entry": 120}


class OpsError(Exception):
    """Відмова чи збій кроку з текстом для людини."""


class OpsUnknown(OpsError):
    """Команду надіслано, а перевірити підсумок нема чим: це «невідомо», а не «не вдалося»."""


class Ha:
    """Тонкий клієнт HA. Адресу й токен дає home.link; токен далі заголовка не йде."""

    def _req(self, method: str, path: str, body=None, timeout: float = 30):
        try:
            return link.request(method, path, body, timeout)
        except HomeError as e:
            raise OpsError(str(e)) from None
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            try:
                text = json.loads(text).get("message") or text
            except ValueError:
                pass
            raise OpsError(f"Home Assistant відповів {e.code}: {text[:300]}") from None

    def get(self, path: str, timeout: float = 30):
        return self._req("GET", path, None, timeout)

    def post(self, path: str, body=None, timeout: float = 30):
        return self._req("POST", path, body or {}, timeout)

    def sup(self, endpoint: str, timeout: float = 30):
        """Supervisor (лише читання) через WebSocket `supervisor/api`."""
        try:
            res = link.ws({"type": "supervisor/api", "endpoint": endpoint, "method": "get"}, timeout=timeout)[0]
        except HomeError as e:
            raise OpsError(str(e)) from None
        if res is None:
            raise OpsError("Supervisor не відповів.")
        return res


# ---- знімок і порівняння ----
def snapshot(ha, live: bool = False) -> dict:
    """live=True — ще й те, що потрібне стеженню після прогону (у файл знімка не йде): чи HA вже повністю запустився
    і які сутності справді є й відповідають."""
    states = ha.get("/api/states", 60)
    cfg = ha.get("/api/config")
    snap = {"version": cfg["version"], "states": len(states),
            "unavailable": sorted(s["entity_id"] for s in states if s["state"] in ("unavailable", "unknown")),
            "automations": {s["entity_id"]: s["state"] for s in states if s["entity_id"].startswith("automation.")},
            "entries": {e["entry_id"]: {"name": f'{e["domain"]}: {e["title"]}', "state": e["state"]}
                        for e in ha.get("/api/config/config_entries/entry", 60)},
            "os": None, "addons": {}}
    try:
        snap["os"] = ha.sup("/os/info").get("version")
        snap["addons"] = {a["slug"]: {"name": a["name"], "state": a["state"], "version": a["version"]}
                          for a in ha.sup("/addons").get("addons", [])}
    except Exception:                    # noqa: BLE001 — без Supervisor (Container/Core) знімок усе одно корисний
        pass
    if live:
        snap["running"] = cfg.get("state") == "RUNNING"
        snap["good"] = [s["entity_id"] for s in states if s["state"] not in ("unavailable", "unknown")]
    return snap


def diff(a: dict, b: dict) -> dict:
    """Що змінилось між знімками. `worse` — те, на що людині варто глянути."""
    out = {"version": [a["version"], b["version"]], "os": [a.get("os"), b.get("os")], "states": [a["states"], b["states"]],
           "newly_unavailable": sorted(set(b["unavailable"]) - set(a["unavailable"])),
           "came_back": len(set(a["unavailable"]) - set(b["unavailable"])),
           "entries": [], "automations": [], "addons": []}
    for k, e in a["entries"].items():
        now = (b["entries"].get(k) or {}).get("state", "немає")
        if now != e["state"] and e["state"] == "loaded":
            out["entries"].append({"id": k, "name": e["name"], "was": e["state"], "now": now})
    for k, was in a["automations"].items():
        now = b["automations"].get(k, "немає")
        if now != was and was == "on":
            out["automations"].append({"name": k, "was": was, "now": now})
    for k, x in a["addons"].items():
        y = b["addons"].get(k) or {}
        if x["state"] == "started" and y.get("state") != "started":
            out["addons"].append({"id": k, "name": x["name"], "was": x["state"], "now": y.get("state", "немає")})
    out["addon_versions"] = [{"name": x["name"], "was": x["version"], "now": b["addons"][k]["version"]}
                             for k, x in a["addons"].items() if k in b["addons"] and b["addons"][k]["version"] != x["version"]]
    out["worse"] = len(out["newly_unavailable"]) + len(out["entries"]) + len(out["automations"]) + len(out["addons"])
    return out


def shrink(rep: dict, now: dict) -> dict:
    """Звіт прогону проти теперішнього знімка: що з «гіршого» вже повернулось, зі звіту зникає. Лише зменшує —
    нове лихо, яке сталось пізніше, до цього прогону не дописується."""
    down = set(now.get("unavailable") or [])
    good = set(now["good"]) if now.get("good") is not None else None
    entries, addons = now.get("entries") or {}, now.get("addons") or {}
    autos = now.get("automations") or {}
    def fine(row, book, want):           # за id; рядок старого звіту без id — за назвою, лише якщо така назва одна
        if row.get("id") is not None:
            return (book.get(row["id"]) or {}).get("state") == want
        same = [v for v in book.values() if v.get("name") == row["name"]]
        return len(same) == 1 and same[0].get("state") == want
    out = dict(rep,
               # «повернулась» — це є й відповідає; сутність, якої в HA зараз просто немає (ще не завантажилась,
               # вимкнена чи видалена), зі звіту не зникає
               newly_unavailable=[e for e in rep.get("newly_unavailable") or [] if (e not in good if good is not None else e in down)],
               entries=[x for x in rep.get("entries") or [] if not fine(x, entries, "loaded")],
               automations=[x for x in rep.get("automations") or [] if autos.get(x["name"]) != "on"],
               addons=[x for x in rep.get("addons") or [] if not fine(x, addons, "started")])
    out["worse"] = len(out["newly_unavailable"]) + len(out["entries"]) + len(out["automations"]) + len(out["addons"])
    out["recovered"] = int(rep.get("recovered") or 0) + int(rep.get("worse") or 0) - out["worse"]
    return out


HOLD_MIN = 10            # хв: найменше «тихе вікно» огляду для прогону без власного вікна тиші
KEEP_TIMES = 5           # стільки останніх часів повернення пам'ятаємо на сутність
MAX_LEARNED = 4000       # сутностей на вид прогону


def _mins(sec: float) -> int:
    return max(1, round(sec / 60))


def _quiet(minutes: int) -> None:
    if not MAINTENANCE.is_file():
        generic_watch.set_quiet("ha", time.time() + minutes * 60)
        return
    r = subprocess.run([sys.executable, str(MAINTENANCE), "ha", str(minutes)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=60)
    if r.returncode != 0:
        raise OpsError("Вікно тиші не ввімкнулось: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:200])


def quiet_left() -> float:
    """Скільки секунд іще триває вікно тиші вартового щодо HA (0 — його немає)."""
    path = MAINTENANCE.with_name("maintenance.json") if MAINTENANCE.is_file() else generic_watch.QUIET_FILE
    try:
        return max(0.0, float(json.loads(path.read_text(encoding="utf-8")).get("ha_until") or 0) - time.time())
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


PC_REBOOT_JOB = "planned_reboot"
jobs_registry = None            # AH-177: реєстр завдань ядра — ставить HaOps; None у тестах і поза ядром


def pc_reboot_ready() -> bool:
    """Перезапуск ПК веде завдання «planned_reboot»; без нього кнопки немає."""
    reg = jobs_registry
    try:
        return reg is None or bool(reg.mode(PC_REBOOT_JOB))
    except KeyError:
        return False


def _pc_reboot() -> None:
    reg = jobs_registry
    if reg is not None:
        try:
            if reg.mode(PC_REBOOT_JOB) == "native":      # завдання веде ядро, задача Windows вимкнена
                reg.run_now(PC_REBOOT_JOB, force=True)
                return
        except KeyError:
            pass
        except Exception as e:      # noqa: BLE001
            raise OpsError(f"Завдання планового перезапуску не стартувало: {e}") from None
    r = subprocess.run(["schtasks", "/run", "/tn", PC_REBOOT_TASK], capture_output=True, text=True, creationflags=NO_WINDOW, timeout=30)
    if r.returncode != 0:
        raise OpsError("Задача планового перезапуску не стартувала.")


AFTER = ["wait", "settle", "compare"]
EXTERNAL_TITLE = "Home Assistant перезапустили не з Mozok"
OUTAGE_TITLE = "Home Assistant повернувся після перерви"
EXTERNAL_BROKE = "Перевірку після перезапуску не завершено через збій у самому Mozok: {e}"
EXTERNAL_LOST = "Home Assistant знову перестав відповідати посеред перевірки: порівняння не завершено."
OUTAGE_SEC = 600         # довша перерва — це збій живлення чи холодний старт, а не перезапуск
INTERRUPTED_NOT_SENT = "Ядро перезапустилось до дії: команду не надіслано. Запустіть прогін ще раз."
INTERRUPTED_UNKNOWN = "Ядро перезапустилось під час прогону. Дію Home Assistant міг завершити сам — перевірте стан."
INTERRUPTED_PC = "Ядро перезапустилось під час прогону. Плановий перезапуск комп'ютера міг запуститись — перевірте."
UNSURE = " (чи дійшла команда до Home Assistant — невідомо)"

STEP_TITLES = {"snapshot": "Знімок стану до", "check": "Перевірка конфігурації", "quiet": "Вікно тиші",
               "act": "Дія", "wait": "Очікування", "settle": "Стабілізація", "compare": "Порівняння «до» й «після»"}


class HaOps:
    def __init__(self, facade, log, ha=None, directory: pathlib.Path = DIR, quiet=_quiet, pc_reboot=_pc_reboot,
                 sleep=time.sleep, now=time.time, poll: float = 10, settle_gap: float = 30, settle_max: float = 900,
                 resume: bool = True, settle_floor: float = 180, follow_sec: float = 3600, follow_gap: float = 60, follow: bool = True,
                 watch: bool = True, watch_gap: float = 30, baseline_gap: float = 300):
        self.facade, self.log, self.ha, self.dir = facade, log, ha or Ha(), directory
        # AH-291: перезапуск HA, зроблений не з Mozok. Раз на watch_gap питаємо HA, чи він працює; раз на baseline_gap
        # запам'ятовуємо знімок «як було», щоб після чужого перезапуску було з чим порівняти.
        self.watch_gap, self.baseline_gap = watch_gap, baseline_gap
        self._w_down: float | None = None       # відколи HA не відповідає
        self._w_up: float | None = None         # коли востаннє бачили його робочим
        self._w_base: dict | None = None
        self._w_last: float | None = None       # коли був попередній крок спостереження
        self._w_base_at = 0.0
        self._quiet, self._pc_reboot, self._sleep, self._now = quiet, pc_reboot, sleep, now
        self._quiet_left = quiet_left if quiet is _quiet else (lambda: 0.0)      # тестове вікно тиші файлів не має
        self.poll, self.settle_gap, self.settle_max = poll, settle_gap, settle_max
        # AH-290: скільки чекати на сутності, про які ще нічого не відомо; скільки й як часто стежити за звітом «із погіршеннями»
        self.settle_floor, self.follow_sec, self.follow_gap, self.follow = settle_floor, follow_sec, follow_gap, follow
        self._lock = threading.Lock()
        try:                             # {вид прогону: {сутність: [секунд до повернення, …]}} — з минулих прогонів
            raw = json.loads((directory / "recovery.json").read_text(encoding="utf-8"))
            self._times: dict = {k: {e: [float(x) for x in v][-KEEP_TIMES:] for e, v in d.items() if isinstance(v, list)}
                                 for k, d in raw.items() if isinstance(d, dict)}
        except (OSError, ValueError, TypeError, AttributeError):
            self._times = {}
        self._targets: tuple[float, dict] | None = None
        try:
            self.runs: list[dict] = json.loads((directory / "runs.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.runs = []
        # Ядро зупинилось посеред прогону (AH-171): якщо дію вже було надіслано — дочитати стан і довести
        # прогін до звіту; якщо ні — закрити як перерваний. Удруге дія не надсилається ніколи.
        for r in self.runs:
            if r["state"] != "running":
                continue
            point = self._resume_point(r)
            if point is None:
                sent = any(s["id"] == "act" and s["state"] in ("running", "done") for s in r["steps"])
                text = ((INTERRUPTED_PC if "pc" in (r.get("kind"), (r.get("plan") or {}).get("kind")) else INTERRUPTED_UNKNOWN) if sent else INTERRUPTED_NOT_SENT)
                how = "unknown" if sent else "failed"       # команду надіслано — «не вдалося» було б неправдою (AH-260)
                for s in r["steps"]:
                    if s["state"] == "running":
                        s.update(state=how, note=text)
                    elif s["state"] == "pending":
                        s["state"] = "skipped"
                r.update(state=how, finished=self._now(), result=text)
                journal = getattr(facade, "journal", None)
                if journal is not None:
                    try:
                        journal.add("ядро", "ops." + str(r.get("op")), None if sent else False, f"{r.get('title')} — {r.get('target')}: {text}")
                    except Exception as e:           # noqa: BLE001 — старт ядра від журналу не залежить
                        log.warning("прогони: запис про перерваний прогін не потрапив у журнал: %r", e)
                self._save()
            elif resume:
                r["resumed"] = True
                threading.Thread(target=self._resume, args=(r, point), daemon=True, name="ha-op-resume").start()
        if resume and follow:            # звіт «із погіршеннями», за яким ще стежили, коли ядро зупинилось (AH-290)
            for r in self.runs:
                if r["state"] == "warn" and isinstance(r.get("follow_until"), (int, float)) and r["follow_until"] > self._now():
                    threading.Thread(target=self._follow, args=(r,), daemon=True, name="ha-op-follow").start()
        if watch:
            threading.Thread(target=self._watch_loop, daemon=True, name="ha-op-watch").start()
        stale = [r for r in self.runs if "follow_until" in r and not (resume and follow and r["state"] == "warn"
                                                                      and isinstance(r["follow_until"], (int, float)) and r["follow_until"] > self._now())]
        for r in stale if resume else ():      # стеження скінчилось, поки ядро не працювало: позначка «стежу далі» не має висіти вічно
            self._gave_up(r)
        if stale and resume:
            self._save()

    def _save(self) -> None:
        for attempt in range(6):         # запис стану не має обривати прогін посеред оновлення
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                tmp = self.dir / "runs.tmp"
                tmp.write_text(json.dumps(self.runs[-KEEP_RUNS:], ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(self.dir / "runs.json")
                return
            except OSError as e:         # Windows не дає замінити файл, поки його читають: з поновленням (AH-171)
                if attempt == 5:         # від цього запису залежить, чи прогін продовжиться після перезапуску ядра
                    self.log.warning("прогони: стан не записався: %r", e)
                time.sleep(0.03)

    # ---- що можна перезапустити ----
    def targets(self, refresh: bool = False) -> dict:
        now = self._now()
        if refresh or self._targets is None or now - self._targets[0] > 60:
            try:
                addons = [{"slug": a["slug"], "name": a["name"], "state": a["state"], "version": a["version"]}
                          for a in self.ha.sup("/addons").get("addons", [])]
            except Exception:            # noqa: BLE001 — установка без Supervisor
                addons = []
            try:
                entries = [{"id": e["entry_id"], "domain": e["domain"], "title": e["title"], "state": e["state"]}
                           for e in self.ha.get("/api/config/config_entries/entry", 60)
                           if e.get("supports_unload") and not e.get("disabled_by")]
            except Exception as e:       # noqa: BLE001
                raise OpsError("Home Assistant не відповідає.") from e
            self._targets = (now, {"addons": sorted(addons, key=lambda a: a["name"].lower()),
                                   "entries": sorted(entries, key=lambda e: (e["domain"], e["title"].lower())),
                                   "supervisor": link.supervisor(), "pc": pc_reboot_ready()})
        return self._targets[1]

    # ---- план: що за дія, її ризик і слово підтвердження ----
    # risk — рівень для агентів і кольору кнопки; ask — як питати ЛЮДИНУ (AH-242, рішення власника 30.12.2026):
    # лагодження (перезапуск додатка, перезавантаження інтеграції) — без запитання ("none"); оновлення й перезапуск
    # Core — одне підтвердження ("click"); перезавантаження машини — ввести назву цілі ("type"). Однаково у вікні й у клієнті.
    def plan_update(self, entity_id: str) -> dict:
        item = next((x for x in self.facade.updates.describe(True)["items"] if x["id"] == entity_id), None)
        if item is None:
            raise OpsError("Такого оновлення немає.")
        if item["kind"] == "firmware":
            raise OpsError("Прошивки пристроїв звідси не встановлюються.")
        if not item["available"]:
            raise OpsError("Для цього оновлення немає: встановлена версія остання.")
        if item["in_progress"]:
            raise OpsError("Це оновлення вже встановлюється.")
        kind = {CORE: "core", OS: "os", SUPERVISOR: "supervisor"}.get(entity_id, "software")
        return {"op": "update", "kind": kind, "entity": entity_id, "name": item["name"], "from": item["installed"],
                "to": item["latest"], "backup": item["backup"], "restart_after": bool(item.get("restart_after")), "risk": "dangerous" if kind in ("core", "os", "supervisor") else "confirm",
                "ask": "type" if kind == "os" else "click",      # оновлення ОС — це ще й перезавантаження хоста
                "title": f"Оновити {item['name']}", "target": item["name"]}

    def plan_restart(self, kind: str, target: str = "") -> dict:
        if kind in ("host", "addon") and not link.supervisor():
            raise OpsError("У цій установці Home Assistant немає Supervisor: додатки й хост звідси не керуються.")
        if kind == "pc" and not pc_reboot_ready():
            raise OpsError("Плановий перезапуск комп'ютера на цій машині не налаштовано.")
        if kind == "core":
            return {"op": "restart", "kind": "core", "risk": "confirm", "ask": "click", "title": "Перезапустити Home Assistant", "target": "Home Assistant Core", "name": "Home Assistant Core"}
        if kind == "host":
            return {"op": "restart", "kind": "host", "risk": "dangerous", "ask": "type", "title": "Перезавантажити хост Home Assistant", "target": "хост Home Assistant", "name": "хост Home Assistant"}
        if kind == "pc":
            return {"op": "restart", "kind": "pc", "risk": "dangerous", "ask": "type", "title": "Перезапустити цей комп'ютер", "target": "цей комп'ютер", "name": "цей комп'ютер"}
        t = self.targets()
        if kind == "addon":
            a = next((a for a in t["addons"] if a["slug"] == target), None)
            if a is None:
                raise OpsError("Такого додатка немає.")
            return {"op": "restart", "kind": "addon", "slug": a["slug"], "risk": "confirm",
                    "ask": "none" if a.get("state") in (None, "started") else "click",      # зупинений додаток перезапуск запустить — про це питаємо
                    "title": "Перезапустити додаток", "target": a["name"], "name": a["name"]}
        if kind == "entry":
            e = next((e for e in t["entries"] if e["id"] == target), None)
            if e is None:
                raise OpsError("Такої інтеграції немає.")
            name = f"{e['domain']}: {e['title']}"
            return {"op": "restart", "kind": "entry", "entry": e["id"], "risk": "confirm", "ask": "none", "title": "Перезавантажити інтеграцію", "target": name, "name": name}
        raise OpsError("Невідомий вид перезапуску.")

    # ---- запуск ----
    def start(self, plan: dict, by: str) -> dict:
        steps = (["act"] if plan["kind"] == "pc" else
                 ["snapshot"] + (["check"] if plan["kind"] == "core" and plan["op"] == "restart" else [])
                 + (["quiet"] if QUIET[plan["kind"]] else []) + ["act", "wait", "settle", "compare"])
        with self._lock:
            if any(r["state"] == "running" for r in self.runs):
                raise OpsError("Інший прогін ще виконується. Дочекайтеся його завершення.")
            run = {"id": "op_" + secrets.token_hex(4), "op": plan["op"], "kind": plan["kind"], "title": plan["title"],
                   "target": plan["target"], "by": by, "started": self._now(), "finished": None, "state": "running",
                   "result": "", "from": plan.get("from"), "to": plan.get("to"), "report": None, "plan": dict(plan),
                   "steps": [{"id": s, "title": STEP_TITLES[s], "state": "pending", "note": "", "at": None} for s in steps]}
            self.runs.append(run)
            self._save()
        self.facade.journal.add(by, "ops." + plan["op"], True, f"Розпочато: {plan['title']} — {plan['target']}")
        threading.Thread(target=self._run, args=(run, plan), daemon=True, name="ha-op").start()
        return self._public(run)

    @staticmethod
    def _public(run: dict) -> dict:
        return {k: v for k, v in run.items() if k != "plan"}

    def describe(self) -> dict:
        with self._lock:
            runs = [self._public(r) for r in self.runs[-KEEP_RUNS:]][::-1]
        return {"current": runs[0] if runs and runs[0]["state"] == "running" else None, "runs": runs}

    # ---- виконання ----
    def _step(self, run: dict, sid: str, state: str, note: str = "") -> None:
        with self._lock:
            for s in run["steps"]:
                if s["id"] == sid:
                    s.update(state=state, note=note or s["note"], at=self._now())
            if sid == "act" and state == "done":
                run.setdefault("sent_at", self._now())      # один раз: від цього рахується «тихе вікно» огляду
            self._save()

    def _hush(self, minutes: int) -> None:
        """Вікно тиші вартового — але ніколи не коротше за те, що вже діє (власник міг поставити довше на час робіт)."""
        if self._quiet_left() < minutes * 60:
            self._quiet(minutes)

    def _alive(self) -> bool:
        try:
            return self.ha.get("/api/config", 8).get("state") == "RUNNING"
        except Exception:                # noqa: BLE001
            return False

    def _until(self, cond, timeout: float, what: str):
        end = self._now() + timeout
        while True:
            try:
                v = cond()
            except Exception:            # noqa: BLE001 — HA перезапускається: запити падають, це очікувано
                v = None
            if v:
                return v
            if self._now() >= end:
                raise OpsError(f"Не дочекався: {what} (понад {int(timeout // 60) or 1} хв).")
            self._sleep(self.poll)

    def _run(self, run: dict, plan: dict) -> None:
        kind, cur = plan["kind"], ["act"]
        try:
            if kind == "pc":
                self._step(run, "act", "running")
                self._pc_reboot()
                self._step(run, "act", "done", "Запущено плановий перезапуск: оновлення Windows, вікно тиші, перезавантаження.")
                return self._finish(run, "done", "Комп'ютер перезапуститься сам за кілька хвилин.")
            cur[0] = "snapshot"
            self._step(run, cur[0], "running")
            before = snapshot(self.ha)
            (self.dir / f"{run['id']}-before.json").write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
            self._step(run, cur[0], "done", f"Версія {before['version']}, сутностей {before['states']}, недоступних {len(before['unavailable'])}")
            if any(s["id"] == "check" for s in run["steps"]):
                cur[0] = "check"
                self._step(run, cur[0], "running")
                r = self.ha.post("/api/config/core/check_config", timeout=120) or {}
                if r.get("result") != "valid":
                    raise OpsError("Конфігурація з помилками, перезапуск скасовано: " + str(r.get("errors") or "")[:400])
                self._step(run, cur[0], "done", "Конфігурація справна")
            if QUIET[kind]:
                cur[0] = "quiet"
                self._step(run, cur[0], "running")
                self._hush(QUIET[kind])
                self._step(run, cur[0], "done", f"Вартовий і Home Assistant мовчать про перезапуск {QUIET[kind]} хв")
            cur[0] = "act"
            self._step(run, cur[0], "running")
            note = self._act(plan)
            self._step(run, cur[0], "done", note)
            self._after(run, plan, before, "wait", cur)
        except Exception as e:           # noqa: BLE001 — будь-який збій має стати звітом, а не тишею
            self._fail(run, cur[0], e)

    def _fail(self, run: dict, step: str, e: Exception) -> None:
        text = str(e) if isinstance(e, OpsError) else f"Збій: {e!r}"
        self._step(run, step, "failed", text)
        self._finish(run, "failed", text)

    def _after(self, run: dict, plan: dict, before: dict, start: str, cur: list, resumed: dict | None = None) -> None:
        """Друга половина прогону — усе після дії. `start` — з якого кроку (поновлення починає не з першого)."""
        kind, todo = plan["kind"], AFTER[AFTER.index(start):]

        def rearm(waited: bool = False) -> None:
            # Вікно тиші почалось до дії. Якщо дія чи очікування тривали довго (оновлення з копією, перезавантаження
            # машини), до кінця стабілізації його могло б не вистачити — тоді починаємо відлік заново, і «тихе вікно»
            # огляду рахується від того ж моменту.
            q = next((s for s in run["steps"] if s["id"] == "quiet" and s["state"] == "done"), None)
            if (resumed is None or waited) and QUIET.get(kind) and q and q.get("at") is not None and self._now() - q["at"] > 120:
                try:
                    self._hush(QUIET[kind])
                    with self._lock:
                        q["at"] = self._now()
                except Exception as e:   # noqa: BLE001 — прогін уже відбувся: без довшого вікна він усе одно має дійти до звіту
                    self.log.warning("прогін %s: вікно тиші не подовжилось: %r", run["id"], e)

        if start == "wait":
            rearm()
        if "wait" in todo:
            cur[0] = "wait"
            self._step(run, cur[0], "running")
            self._step(run, cur[0], "done", self._wait(plan, before, resumed))
            rearm(True)                  # HA повернувся: стабілізація попереду, а вікно рахувалось від початку
        if "settle" in todo:
            cur[0] = "settle"
            self._step(run, cur[0], "running")
            note = self._settle(run, kind, before)
            self._recheck()              # ще до кінця «тихого вікна»: огляд після нього має показати вже свіжу перевірку
            self._step(run, cur[0], "done", note)
        cur[0] = "compare"
        self._step(run, cur[0], "running")
        after = snapshot(self.ha)
        (self.dir / f"{run['id']}-after.json").write_text(json.dumps(after, ensure_ascii=False), encoding="utf-8")
        rep = diff(before, after)
        with self._lock:
            run["report"] = rep
        self._step(run, cur[0], "done", "Без погіршень" if not rep["worse"] else f"Варто глянути: {rep['worse']}")
        if rep["worse"]:                 # те, що просто довго стартує, ще повернеться: стежимо й знімаємо позначку самі (AH-290)
            with self._lock:
                run["follow_until"] = self._now() + self.follow_sec
                run.setdefault("back_at", self._now())
        self._finish(run, "done" if not rep["worse"] else "warn",
                     "Готово, погіршень немає." if not rep["worse"] else "Готово, але дещо змінилось на гірше — дивіться звіт.")
        if rep["worse"] and self.follow:
            threading.Thread(target=self._follow, args=(run,), daemon=True, name="ha-op-follow").start()

    # ---- перезапуск Home Assistant, зроблений не з Mozok (AH-291) ----
    def _watch_loop(self) -> None:
        while True:
            try:
                self._watch_step()
            except Exception as e:       # noqa: BLE001 — спостереження не має зупинитись через один збій
                self.log.warning("прогони: спостереження за перезапусками HA: %r", e)
            self._sleep(self.watch_gap)

    def _watch_step(self) -> None:
        """Один крок спостереження. HA зник і повернувся, а всі його стани записано заново — його перезапустили
        (з його власного вікна, автооновленням, після збою живлення). Тоді те саме, що й після нашого перезапуску:
        вікно тиші, очікування за вивченим часом, звіт і стеження — прогоном «не з Mozok»."""
        now = self._now()
        gap, self._w_last = now - self._w_last if self._w_last is not None else 0, now
        if gap > max(3 * self.watch_gap, 120):      # комп'ютер спав чи ядро зависало: що було з HA за цей час, ми не бачили —
            self._w_down = self._w_up = self._w_base = None      # давній перезапуск не видаємо за щойний
        with self._lock:
            busy = any(r["state"] == "running" for r in self.runs)
            last_end = max((r.get("finished") or 0 for r in self.runs), default=float("-inf"))
        if busy:                         # наш власний прогін сам усе веде; знімок «як було» потім зробимо заново
            self._w_down = self._w_base = None
            return
        if not self._alive():
            if self._w_down is None:
                self._w_down = now
            return
        if self._w_down is not None:
            down, self._w_down = self._w_down, None
            base, up, self._w_base = self._w_base, self._w_up, None
            # Одразу після нашого прогону HA ще може «доперезапускатись» — це не чужий перезапуск.
            if base is not None and up is not None and down - last_end > 120 and self._restarted_since(up):
                self._external(base, down)
                self._w_last = self._now()      # стеження за прогоном тривало хвилини: це не «комп'ютер спав»
                return
        self._w_up = now
        if self._w_base is None or now - self._w_base_at >= self.baseline_gap:
            try:
                self._w_base, self._w_base_at = snapshot(self.ha), now
            except Exception:            # noqa: BLE001 — не вдалося зараз, спробуємо наступного разу
                pass

    def _external(self, before: dict, down_at: float) -> None:
        now = self._now()
        # Довга перерва — це вже не перезапуск, а збій живлення чи холодний старт: огляд тоді нічого не ховає,
        # сповіщення не приглушуються, а часи повернення не вчаться (вид «outage» не має ні вікна тиші, ні пам'яті).
        cold = now - down_at > OUTAGE_SEC
        plan = {"op": "restart", "kind": "outage" if cold else "core", "title": OUTAGE_TITLE if cold else EXTERNAL_TITLE,
                "target": "Home Assistant Core", "name": "Home Assistant Core", "external": True}
        steps = {"act": ("done", f"Не з Mozok: Home Assistant не відповідав {_mins(now - down_at)} хв"), "wait": ("done", "Home Assistant знову працює"),
                 "settle": ("pending", ""), "compare": ("pending", "")}
        rid = "op_" + secrets.token_hex(4)
        try:                             # знімок «до» — раніше за сам прогін: поновлення після збою має з чим порівняти
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / f"{rid}-before.json").write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            self.log.warning("прогони: знімок «до» для чужого перезапуску не записався: %r", e)
            return
        with self._lock:
            if any(r["state"] == "running" for r in self.runs):
                try:
                    (self.dir / f"{rid}-before.json").unlink()
                except OSError:
                    pass
                return
            run = {"id": rid, "op": "restart", "kind": plan["kind"], "title": plan["title"], "target": plan["target"],
                   "by": "Home Assistant", "started": now, "finished": None, "state": "running", "result": "", "from": None, "to": None,
                   "report": None, "plan": dict(plan), "external": True, "sent_at": now,
                   "steps": [{"id": s, "title": STEP_TITLES[s], "state": st, "note": note, "at": now if st == "done" else None}
                             for s, (st, note) in steps.items()]}
            self.runs.append(run)
            self._save()
        cur = ["settle"]
        try:
            self.facade.journal.add("ядро", "ops.restart", True, f"Помічено: {plan['title']} — стежу, чи все повернеться")
            if not cold:
                try:                     # сповіщення мовчать стільки ж, як після нашого перезапуску (AH-292)
                    self._hush(QUIET["core"])
                except Exception as e:   # noqa: BLE001 — без вікна тиші прогін усе одно корисний
                    self.log.warning("прогін %s: вікно тиші не ввімкнулось: %r", run["id"], e)
            self._after(run, plan, before, "settle", cur)
        except Exception as e:           # noqa: BLE001 — HA знову зник посеред перевірки: цього прогону ніхто не запускав, «збій» тут ні до чого
            self.log.warning("прогін %s: перевірку після чужого перезапуску не завершено: %r", run["id"], e)
            try:
                lost = isinstance(e, (OpsError, OSError)) or not self._alive()     # URLError теж OSError
            except Exception:            # noqa: BLE001
                lost = True
            text = EXTERNAL_LOST if lost else EXTERNAL_BROKE.format(e=str(e) if isinstance(e, OpsError) else repr(e))
            self._step(run, cur[0], "unknown", text)
            self._finish(run, "unknown", text)

    # ---- після прогону: час, який потрібен сутностям, і стеження за звітом (AH-290) ----
    def _typical(self, kind: str, entity: str) -> float | None:
        """Скільки цій сутності зазвичай треба, щоб повернутись після такого прогону: медіана вдалих разів.
        None — нічого не відомо. Більше за settle_max — двічі поспіль не вклалась: на неї прогін не чекає
        (один невдалий перезапуск, коли не піднявся весь Zigbee, ще нічого не значить)."""
        got = (self._times.get(kind) or {}).get(entity) or []
        if len(got) >= 2 and min(got[-2:]) > self.settle_max:
            return float(got[-1])
        good = sorted(t for t in got if t <= self.settle_max)
        return good[len(good) // 2] if good else None

    def _allow(self, kind: str, missing, floor: float) -> tuple[float, bool]:
        """(скільки чекати на ці сутності від моменту, коли HA відповів; чи хоч про одну щось відомо).
        Відомій даємо її звичний час із запасом у півтора раза; невідомій — floor. Більше за settle_max не чекаємо."""
        typ = [self._typical(kind, e) for e in missing]
        # Та, що минулими разами не поверталась у відведений час, прогін більше не тримає: піде у звіт, і за нею стежитимуть.
        waits = [floor if t is None else t * 1.5 + 30 for t in typ if t is None or t <= self.settle_max]
        return min(max(waits, default=0), max(self.settle_max, floor)), any(t is not None for t in typ)

    def _learn(self, kind: str, back: dict, missed=(), late: bool = False) -> None:
        """Запам'ятати, за скільки секунд сутності повернулись. missed — ті, що за відведений час не повернулись:
        їм пишемо «довше за межу» (settle_max + 1), інакше пам'ять знала б лише вдалі рази й наступні прогони чекали б
        даремно. late=True — повернулась уже після звіту (стеження): справжній час замінює щойно записаний пропуск,
        а довший за межу нічого не міняє."""
        if kind == "outage":             # після збою живлення часи нічого не кажуть про звичайний перезапуск
            return
        over = self.settle_max + 1
        fresh = {e: round(float(s)) for e, s in back.items() if 0 < s <= self.settle_max}
        fresh.update({e: over for e in missed if e not in fresh})
        if not fresh:
            return
        with self._lock:
            book = self._times.setdefault(kind, {})
            for e, s in fresh.items():
                had = book.pop(e, None) or []          # pop: щойно оновлена стає «найсвіжішою» — витісняються давно не бачені
                if late and had and had[-1] >= over:
                    had = had[:-1]
                book[e] = had[-(KEEP_TIMES - 1):] + [s]
            while len(book) > MAX_LEARNED:
                book.pop(next(iter(book)))
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                tmp = self.dir / "recovery.tmp"
                tmp.write_text(json.dumps(self._times, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.dir / "recovery.json")
            except OSError as e:
                self.log.warning("прогони: часи повернення сутностей не записались: %r", e)

    def _recheck(self) -> None:
        try:
            self.facade.run_engine_now("watchdog")
        except Exception:                # noqa: BLE001 — немає вартового чи фасад тестовий: огляд оновиться за розкладом
            pass

    def settling(self) -> dict | None:
        """«Тихе вікно» для огляду: прогін саме перезапускає чи оновлює щось у Home Assistant, і те, що через це
        зараз не відповідає, — не проблема, а перезапуск. Від надсилання команди до кінця стабілізації, але не довше
        за вікно тиші цього виду прогону: якщо HA так і не повернувся, огляд має сказати про це прямо."""
        with self._lock:
            run = next((r for r in reversed(self.runs) if r["state"] == "running"), None)
            if run is None or run.get("kind") == "pc":
                return None
            steps = {s["id"]: s for s in run["steps"]}
            act, settle = steps.get("act") or {}, steps.get("settle") or {}
            kind = (run.get("plan") or {}).get("kind") or run.get("kind")
            # Лише після того, як команду надіслано (оновлення з копією перед тим довго йде при здоровому HA), і лише
            # для прогонів із власним вікном тиші: перезавантаження однієї інтеграції огляд не приглушує.
            if act.get("state") != "done" or settle.get("state") not in ("pending", "running") or not QUIET.get(kind):
                return None
            since = run.get("sent_at") or act.get("at") or run["started"]
            quiet_at = (steps.get("quiet") or {}).get("at") if (steps.get("quiet") or {}).get("state") == "done" else None
            external = bool(run.get("external"))
            title, target, note = run.get("title"), run.get("target"), settle.get("note") if settle.get("state") == "running" else ""
        # Не довше за вікно тиші вартового (воно почалось на кроці «тиша»): огляд і сповіщення мають казати те саме.
        if self._now() > (quiet_at if quiet_at is not None else since) + QUIET[kind] * 60:
            return None
        whole = kind in ("core", "os", "host")
        return {"kind": kind, "since": since, "external": external, "run": f"{title} — {target}",
                "title": "Home Assistant перезапускається" if whole else "Триває обслуговування Home Assistant",
                "detail": note or "Пов'язані з цим проблеми покажу, коли все запуститься."}

    def _follow(self, run: dict) -> None:
        """Звіт «із погіршеннями» не вирок: інтеграція могла просто довго стартувати. Раз на follow_gap звіряємо
        його з Home Assistant; що повернулось — зникає зі звіту (і вчить, скільки цьому треба часу), а коли
        не лишилось нічого — прогін стає «готово». За follow_sec стеження закінчується, і звіт лишається, як є."""
        kind = (run.get("plan") or {}).get("kind") or run.get("kind")
        try:
            while True:
                with self._lock:
                    until, rep, state = run.get("follow_until"), run.get("report"), run["state"]
                if state != "warn" or not rep or not until or self._now() >= until:
                    break
                self._sleep(self.follow_gap)
                with self._lock:
                    busy = any(r["state"] == "running" for r in self.runs)
                if busy:                 # інший прогін саме щось перезапускає: його недоступні — не наші
                    continue
                try:
                    now = snapshot(self.ha, live=True)
                except Exception:        # noqa: BLE001 — HA саме не відповідає: спробуємо за хвилину
                    continue
                if not now.get("running"):      # HA ще запускається (його перезапустили не з Mozok): сутностей може просто ще не бути
                    continue
                left = shrink(rep, now)
                if left["worse"] >= rep["worse"]:
                    continue
                took = self._now() - (run.get("back_at") or run.get("finished") or self._now())
                self._learn(kind, {e: took for e in set(rep["newly_unavailable"]) - set(left["newly_unavailable"])}, late=True)
                with self._lock:
                    run["report"] = left
                    if not left["worse"]:
                        run.update(state="done", recovered_at=self._now(),
                                   result=f"Готово: усе, що після прогону було недоступне, повернулось (останнє — через {_mins(took)} хв).")
                        for s in run["steps"]:      # нотатки кроків писались до того, як усе повернулось
                            if s["id"] == "compare":
                                s["note"] = "Без погіршень: усе повернулось пізніше"
                            elif s["id"] == "settle":
                                s["note"] = s["note"].replace(" — стежу далі", " — повернулись пізніше")
                    self._save()
                if not left["worse"]:
                    self.facade.journal.add("ядро", "ops." + run["op"], True, f"{run['title']} — {run['target']}: {run['result']}")
                    self.log.info("прогін %s: усе недоступне повернулось за %d с", run["id"], took)
                    self._recheck()
        except Exception as e:           # noqa: BLE001 — стеження не має нічого зламати: звіт лишається, як був
            self.log.warning("прогін %s: стеження за звітом зупинилось: %r", run.get("id"), e)
        finally:
            with self._lock:
                if "follow_until" in run:
                    self._gave_up(run)
                    self._save()

    @staticmethod
    def _gave_up(run: dict) -> None:
        """Стеження за звітом скінчилось: позначка зникає, а нотатка кроку більше не обіцяє «стежу далі»."""
        run.pop("follow_until", None)
        if run["state"] == "warn":
            for s in run["steps"]:
                if s["id"] == "settle":
                    s["note"] = s["note"].replace(" — стежу далі", " — і пізніше теж")

    # ---- поновлення після перезапуску ядра (AH-171) ----
    @staticmethod
    def _resume_point(run: dict) -> str | None:
        """З якого кроку продовжити незавершений прогін; None — продовжувати нічого (дію не надіслано або
        прогін без збереженого плану / перезапуск самого комп'ютера)."""
        plan = run.get("plan")
        if not isinstance(plan, dict) or plan.get("kind") == "pc":
            return None
        state = {s["id"]: s["state"] for s in run["steps"]}
        if state.get("act") == "running":
            return "wait"                # команда пішла або саме йшла: HA покаже, чи вона відбулась
        if state.get("act") != "done":
            return None
        return next((s for s in AFTER if state.get(s) in ("running", "pending")), "compare")

    def _resume(self, run: dict, point: str) -> None:
        plan, cur = run["plan"], [point]
        try:
            try:
                before = json.loads((self.dir / f"{run['id']}-before.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise OpsUnknown("Знімок стану «до» не зберігся: порівняти нема з чим. Перевірте стан Home Assistant.") from None
            act = next(s for s in run["steps"] if s["id"] == "act")
            resumed = {"since": act.get("at") or run["started"], "uncertain": act["state"] == "running"}
            if act["state"] == "running":
                self._step(run, "act", "done", "Команду надсилали саме тоді, коли ядро перезапустилось")
            self.log.info("прогін %s: продовжую після перезапуску ядра з кроку %s", run["id"], point)
            self._after(run, plan, before, point, cur, resumed)
        except OpsUnknown as e:          # команда пішла ще до перезапуску ядра: «не вдалося» було б неправдою (AH-260)
            self._step(run, cur[0], "unknown", str(e))
            self._finish(run, "unknown", str(e))
        except Exception as e:           # noqa: BLE001
            self._fail(run, cur[0], e)

    def _restarted_since(self, t: float) -> bool | None:
        """Чи перезапускався HA після моменту t: після старту всі стани записано заново, тож найстаріший
        `last_updated` не старший за старт. None — зрозуміти не вдалося."""
        try:
            stamps = [s["last_updated"] for s in self.ha.get("/api/states", 60) if s.get("last_updated")]
            if not stamps:
                return None
            oldest = min(datetime.datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp() for x in stamps)
        except Exception:                # noqa: BLE001
            return None
        return oldest >= t - 5

    def _finish(self, run: dict, state: str, text: str) -> None:
        with self._lock:
            for s in run["steps"]:
                if s["state"] == "pending":
                    s["state"] = "skipped"
            run.update(state=state, result=text, finished=self._now())
            self._save()
        try:                             # після оновлення чи перезапуску перелік оновлень і «HA чекає на перезапуск» уже інші
            self.facade.updates.forget()
        except Exception:                # noqa: BLE001 — прогін має завершитись за будь-яких обставин
            pass
        self.facade.journal.add("ядро", "ops." + run["op"], None if state == "unknown" else state != "failed", f"{run['title']} — {run['target']}: {text}")
        self.log.info("прогін %s (%s — %s): %s", run["id"], run["title"], run["target"], text)

    def _act(self, plan: dict) -> str:
        kind = plan["kind"]
        try:
            if plan["op"] == "update":
                body = {"entity_id": plan["entity"]}
                if plan["backup"]:
                    body["backup"] = True
                self.ha.post("/api/services/update/install", body, timeout=WAIT[kind])
                return f"{plan['from']} → {plan['to']}" + (", з бекапом перед оновленням" if plan["backup"] else "")
            if kind == "core":
                self.ha.post("/api/services/homeassistant/restart", timeout=60)
            elif kind == "host":
                self.ha.post("/api/services/hassio/host_reboot", timeout=60)
            elif kind == "addon":
                self.ha.post("/api/services/hassio/addon_restart", {"addon": plan["slug"]}, timeout=WAIT[kind])
            elif kind == "entry":
                self.ha.post(f"/api/config/config_entries/entry/{plan['entry']}/reload", timeout=WAIT[kind])
            return "Команду надіслано"
        except OpsError:
            raise                        # HA відповів відмовою — це справжня помилка
        except Exception:                # noqa: BLE001 — з'єднання обірвалось, бо HA вже перезапускається
            return "Команду надіслано (з'єднання обірвалось — Home Assistant перезапускається)"

    def _wait(self, plan: dict, before: dict, resumed: dict | None = None) -> str:
        kind, t0 = plan["kind"], self._now()
        if plan["op"] == "update":
            def done():
                if not self._alive():
                    return None
                st = self.ha.get("/api/states/" + plan["entity"], 15)
                a = st.get("attributes") or {}
                if a.get("in_progress"):
                    return None
                if a.get("installed_version") == plan["to"]:
                    return True
                if self._now() - t0 > 180:      # HA живий, нічого не встановлюється, версія стара
                    raise _Stop(f"Оновлення не встановилось: версія лишилась {a.get('installed_version')}.")
                return None
            self._until_stop(done, WAIT[kind], "нова версія")
            return f"Встановлено {plan['to']}" if resumed else f"Встановлено {plan['to']} за {int(self._now() - t0)} с"
        if kind in ("core", "host"):
            went = [False]
            if resumed and self._alive() and self._restarted_since(resumed["since"]):
                return "Home Assistant перезапустився, поки ядро не працювало"
            def back():
                up = self._alive()
                if not up:
                    went[0] = True
                    return None
                if went[0]:
                    return True
                if self._now() - t0 > 180:
                    raise _Stop("Home Assistant так і не пішов на перезапуск.")
                return None
            self._until_stop(back, WAIT[kind], "Home Assistant після перезапуску")
            return "Home Assistant знову працює" if resumed else f"Home Assistant знову працює, {int(self._now() - t0)} с"
        if kind == "addon":
            self._until(lambda: (self.ha.sup(f"/addons/{plan['slug']}/info").get("state") == "started"), WAIT[kind], "додаток запущено")
            return "Додаток запущено" + (UNSURE if resumed and resumed["uncertain"] else "")
        self._until(lambda: next((e["state"] for e in self.ha.get("/api/config/config_entries/entry", 30)
                                  if e["entry_id"] == plan["entry"]), "") == "loaded", WAIT[kind], "інтеграцію завантажено")
        return "Інтеграцію завантажено" + (UNSURE if resumed and resumed["uncertain"] else "")

    def _until_stop(self, cond, timeout: float, what: str) -> None:
        end = self._now() + timeout
        while True:
            try:
                if cond():
                    return
            except _Stop as e:
                raise OpsError(str(e)) from None
            except Exception:            # noqa: BLE001
                pass
            if self._now() >= end:
                raise OpsError(f"Не дочекався: {what} (понад {int(timeout // 60)} хв).")
            self._sleep(self.poll)

    def _settle(self, run: dict, kind: str, before: dict) -> str:
        """Після перезапуску сутності оживають поступово (Zigbee — хвилин п'ять, інвертор — довше). Чекаємо, доки
        повернеться все, що працювало до прогону. Скільки чекати, кажуть минулі прогони (AH-290): сутності, яка
        зазвичай повертається за N секунд, даємо півтора N; тій, про яку нічого не відомо, — settle_floor.
        Що не встигло — піде у звіт, і за ним стежитиме _follow."""
        was = set(before["unavailable"])
        floor = 60 if kind in ("entry", "addon") else self.settle_floor
        with self._lock:                 # від цього моменту рахуємо, за скільки що повернулось; після перезапуску ядра
            t0 = run.setdefault("back_at", self._now())      # посеред кроку відлік той самий, а не з нуля
        late: set = set()                # чого бракувало хоч на одному опитуванні
        back: dict = {}
        want, n, missing = floor, None, None
        while True:
            try:
                down = {s["entity_id"] for s in self.ha.get("/api/states", 60) if s["state"] in ("unavailable", "unknown")}
            except Exception:            # noqa: BLE001
                down = None
            gone = self._now() - t0
            if down is not None:
                n, missing = len(down), down - was
                for e in late - missing:
                    back.setdefault(e, gone)
                late |= missing
                if not missing:
                    self._learn(kind, back)
                    return f"Недоступних сутностей: {n} (було {len(was)})"
                want, known = self._allow(kind, missing, floor)
            if gone >= want:
                # що блимнуло й знову зникло — не «повернулось»; а що не встигло, пам'ятаємо як пропуск
                self._learn(kind, {e: s for e, s in back.items() if not missing or e not in missing}, missed=missing or ())
                if missing is None:
                    return f"Недоступних сутностей: ? (було {len(was)}) — далі не чекаю"
                return f"Недоступних сутностей: {n} (було {len(was)}): {len(missing)} не повернулись за {_mins(gone)} хв — стежу далі"
            if missing:
                self._step(run, "settle", "running", f"Чекаю на сутності, що ще не повернулись: {len(missing)}"
                           + (f" (зазвичай їм треба до {_mins(want)} хв)" if known else ""))
            self._sleep(self.settle_gap)


class _Stop(Exception):
    """Умова очікування каже: далі чекати марно."""


# ---- інструменти для агентів (MCP `mozok_*`, AH-171) ----
# Каталог підхоплює шлюз агентів (agent_gateway.TOOLS). Рівень ризику — поле `risk` плану (для людини діє `ask`, AH-242):
# confirm → запит на схвалення власнику; dangerous (ядро HA, ОС, Supervisor, хост, цей комп'ютер) агентам
# недоступне взагалі. Прошивок пристроїв тут немає: ні в переліку, ні у встановленні.
MCP_TOOLS: dict[str, dict] = {
    "updates_list": {"read": True, "description": "Оновлення Home Assistant: система, додатки й інтеграції — встановлена й нова версія, "
                                                  "чи є оновлення. Прошивки пристроїв не показуються й не встановлюються.",
                     "params": {"refresh": "boolean?"}},
    "ops_status": {"read": True, "description": "Контрольовані прогони (оновлення й перезапуски): поточний із кроками та історія з підсумками "
                                                "й порівнянням «до» й «після».", "params": {"limit": "integer?"}},
    "restart_targets": {"read": True, "description": "Що можна перезапустити через restart: додатки Home Assistant (slug) та інтеграції (id).",
                        "params": {}},
    "update_install": {"description": "Встановити оновлення (entity з updates_list) під наглядом: знімок стану, вікно тиші, встановлення, "
                                      "очікування, порівняння. Додатки й інтеграції — зі схваленням власника; ядро, ОС і Supervisor — "
                                      "лише власник у застосунку.",
                       "params": {"entity": "string"}},
    "update_review": {"description": "Зберегти висновок про оновлення (entity з updates_list) для власника: risk = low | medium | high; "
                                     "needed = yes | optional | no (чи потрібне цьому дому); advice = now | backup_first | wait | skip; "
                                     "why — чому ризик такий; benefit — користь; where — де нове застосувати. Кожен текст — один "
                                     "короткий рядок. version — нова версія, яку ви розбирали (з довідки чи updates_list); якщо вона вже "
                                     "інша, висновок не збережеться. Нічого не встановлює; висновок видно біля оновлення, доки версія та сама.",
                      "params": {"entity": "string", "version": "string", "risk": "string", "needed": "string", "advice": "string", "why": "string",
                                 "benefit": "string?", "where": "string?"}},
    "restart": {"description": "Перезапуск під наглядом: kind = core (Home Assistant), addon (target = slug), entry (інтеграція, target = id) — "
                               "зі схваленням власника. host і pc — лише власник у застосунку.",
                "params": {"kind": "string", "target": "string?"}},
}


def _arg(args: dict, key: str, optional: bool = False) -> str:
    v = args.get(key)
    if v is None and optional:
        return ""
    if not isinstance(v, str) or not v.strip() or len(v) > 200:
        raise OpsError(f"Параметр «{key}»: потрібен непорожній рядок.")
    return v.strip()


def mcp_read(facade, tool: str, args: dict):
    if tool == "updates_list":
        if not isinstance(args.get("refresh", False), bool):
            raise OpsError("Параметр «refresh»: потрібно true або false.")
        d = facade.updates.describe(bool(args.get("refresh")))
        keep = ("id", "name", "kind", "available", "unavailable", "installed", "latest", "auto", "in_progress", "url", "summary", "restart_after")
        items = [{k: x.get(k) for k in keep} for x in d["items"] if x["kind"] != "firmware"]
        return {"items": items, "available": sum(1 for x in items if x["available"]), "at": d.get("at"), "error": d.get("error") or "",
                # оновлення не завершене, доки Home Assistant не перезапущено: restart (kind=core), зі згодою власника
                "restart_pending": [x["name"] for x in (d.get("restart") or {}).get("for") or []],
                "firmware_hidden": sum(1 for x in d["items"] if x["kind"] == "firmware")}
    if tool == "ops_status":
        limit = args.get("limit", 5)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise OpsError("Параметр «limit»: ціле число.")
        d = facade.ops.describe()
        return {"current": d["current"], "runs": d["runs"][:max(1, min(limit, KEEP_RUNS))]}
    if tool == "restart_targets":
        return facade.ops.targets()
    raise OpsError(f"Інструмента «{tool}» немає.")


def _mcp_plan(facade, tool: str, args: dict) -> dict:
    if tool == "update_install":
        return facade.ops.plan_update(_arg(args, "entity"))
    kind = _arg(args, "kind")
    return facade.ops.plan_restart(kind, _arg(args, "target", optional=kind not in ("addon", "entry")))


def mcp_plan(facade, tool: str, args: dict) -> tuple[dict, str, str, str, str]:
    """(чисті параметри, risk, назва, ціль, пояснення) — у тому вигляді, як їх чекає шлюз агентів."""
    if tool == "update_review":          # лише запис думки агента поруч з оновленням: нічого не встановлює й не змінює
        from . import update_review as review
        try:
            item = review.find(facade, _arg(args, "entity"))
            return ({"entity": item["id"], "version": review.same_version(item, args.get("version")), **review.clean(args)}, "safe", "Висновок про оновлення", str(item.get("name") or item["id"])[:80],
                    "Агент зберігає свою оцінку оновлення; саме оновлення не запускається.")
        except review.ReviewError as e:
            raise OpsError(str(e)) from None
    plan = _mcp_plan(facade, tool, args)
    if tool == "update_install":
        clean = {"entity": plan["entity"]}
        summary = (f"Оновлення {plan['from']} → {plan['to']} під наглядом: знімок стану, вікно тиші, встановлення"
                   + (" з бекапом перед ним" if plan.get("backup") else "") + ", очікування й порівняння «до» й «після».")
    else:
        clean = {"kind": plan["kind"]} | ({"target": plan.get("slug") or plan.get("entry")} if plan["kind"] in ("addon", "entry") else {})
        summary = ("Перезапуск під наглядом: знімок стану, перевірка конфігурації, вікно тиші, перезапуск, очікування й порівняння. "
                   "Home Assistant буде недоступний кілька хвилин." if plan["kind"] == "core"
                   else "Перезапуск під наглядом: знімок стану, дія, очікування й порівняння «до» й «після».")
    return clean, plan["risk"], plan["title"], plan["target"], summary


def mcp_execute(facade, tool: str, args: dict, actor: str) -> str:
    """Після схвалення: план будується ЗАНОВО з зафіксованих параметрів — якщо за цей час дія стала
    небезпечною чи неможливою (оновлення вже стоїть, інший прогін триває), вона не запуститься."""
    if tool == "update_review":
        from . import update_review as review
        try:
            rec = facade.reviews.save(args["entity"], args, actor)
        except review.ReviewError as e:
            raise OpsError(str(e)) from None
        # У журнал — лише назва й значення з переліків: вільний текст агента інші агенти з журналу читати не мають.
        facade.journal.add(actor, "updates.verdict", True, f"Висновок про оновлення {args['entity']} {rec['version']}: "
                           f"ризик {rec['risk']}, потрібне {rec['needed']}, порада {rec['advice']}")
        return f"Висновок збережено для версії {rec['version']}: власник бачить його біля оновлення в Mozok."
    plan = _mcp_plan(facade, tool, args)
    if plan["risk"] == "dangerous":
        raise OpsError("Ця дія небезпечна й агентам недоступна: її виконує лише власник у вікні застосунку.")
    run = facade.ops.start(plan, actor)
    return f"Прогін розпочато: {plan['title']} — {plan['target']} ({run['id']}). Перебіг і підсумок — ops_status."
