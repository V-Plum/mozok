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
def snapshot(ha) -> dict:
    states = ha.get("/api/states", 60)
    snap = {"version": ha.get("/api/config")["version"], "states": len(states),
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
            out["entries"].append({"name": e["name"], "was": e["state"], "now": now})
    for k, was in a["automations"].items():
        now = b["automations"].get(k, "немає")
        if now != was and was == "on":
            out["automations"].append({"name": k, "was": was, "now": now})
    for k, x in a["addons"].items():
        y = b["addons"].get(k) or {}
        if x["state"] == "started" and y.get("state") != "started":
            out["addons"].append({"name": x["name"], "was": x["state"], "now": y.get("state", "немає")})
    out["addon_versions"] = [{"name": x["name"], "was": x["version"], "now": b["addons"][k]["version"]}
                             for k, x in a["addons"].items() if k in b["addons"] and b["addons"][k]["version"] != x["version"]]
    out["worse"] = len(out["newly_unavailable"]) + len(out["entries"]) + len(out["automations"]) + len(out["addons"])
    return out


def _quiet(minutes: int) -> None:
    if not MAINTENANCE.is_file():
        generic_watch.set_quiet("ha", time.time() + minutes * 60)
        return
    r = subprocess.run([sys.executable, str(MAINTENANCE), "ha", str(minutes)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=60)
    if r.returncode != 0:
        raise OpsError("Вікно тиші не ввімкнулось: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:200])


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
INTERRUPTED_NOT_SENT = "Ядро перезапустилось до дії: команду не надіслано. Запустіть прогін ще раз."
INTERRUPTED_UNKNOWN = "Ядро перезапустилось під час прогону. Дію Home Assistant міг завершити сам — перевірте стан."
INTERRUPTED_PC = "Ядро перезапустилось під час прогону. Плановий перезапуск комп'ютера міг запуститись — перевірте."
UNSURE = " (чи дійшла команда до Home Assistant — невідомо)"

STEP_TITLES = {"snapshot": "Знімок стану до", "check": "Перевірка конфігурації", "quiet": "Вікно тиші",
               "act": "Дія", "wait": "Очікування", "settle": "Стабілізація", "compare": "Порівняння «до» й «після»"}


class HaOps:
    def __init__(self, facade, log, ha=None, directory: pathlib.Path = DIR, quiet=_quiet, pc_reboot=_pc_reboot,
                 sleep=time.sleep, now=time.time, poll: float = 10, settle_gap: float = 30, settle_max: float = 600,
                 resume: bool = True):
        self.facade, self.log, self.ha, self.dir = facade, log, ha or Ha(), directory
        self._quiet, self._pc_reboot, self._sleep, self._now = quiet, pc_reboot, sleep, now
        self.poll, self.settle_gap, self.settle_max = poll, settle_gap, settle_max
        self._lock = threading.Lock()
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
            self._save()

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
                self._quiet(QUIET[kind])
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
        if "wait" in todo:
            cur[0] = "wait"
            self._step(run, cur[0], "running")
            self._step(run, cur[0], "done", self._wait(plan, before, resumed))
        if "settle" in todo:
            cur[0] = "settle"
            self._step(run, cur[0], "running")
            self._step(run, cur[0], "done", self._settle(len(before["unavailable"]), short=kind in ("entry", "addon")))
        cur[0] = "compare"
        self._step(run, cur[0], "running")
        after = snapshot(self.ha)
        (self.dir / f"{run['id']}-after.json").write_text(json.dumps(after, ensure_ascii=False), encoding="utf-8")
        rep = diff(before, after)
        with self._lock:
            run["report"] = rep
        self._step(run, cur[0], "done", "Без погіршень" if not rep["worse"] else f"Варто глянути: {rep['worse']}")
        self._finish(run, "done" if not rep["worse"] else "warn",
                     "Готово, погіршень немає." if not rep["worse"] else "Готово, але дещо змінилось на гірше — дивіться звіт.")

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

    def _settle(self, base: int, short: bool) -> str:
        """Після перезапуску сутності оживають поступово (Zigbee — хвилин п'ять): чекати, доки лічильник
        недоступних не повернеться до рівня «до» або не перестане зменшуватись."""
        limit, t0, prev = (60 if short else self.settle_max), self._now(), None
        while True:
            try:
                n = sum(1 for s in self.ha.get("/api/states", 60) if s["state"] in ("unavailable", "unknown"))
            except Exception:            # noqa: BLE001
                n = None
            if n is not None and (n <= base or n == prev):
                return f"Недоступних сутностей: {n} (було {base})"
            if self._now() - t0 >= limit:
                return f"Недоступних сутностей: {n if n is not None else '?'} (було {base}) — далі не чекаю"
            prev = n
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
