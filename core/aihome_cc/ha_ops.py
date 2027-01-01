"""Контрольовані оновлення й перезапуски Home Assistant (AH-158).

Один прогін = послідовність кроків із записом кожного: знімок стану → (перевірка конфігурації) → вікно
тиші → дія → очікування → стабілізація → порівняння «до/після» → звіт: кнопкою й з однаковим звітом щоразу.

Усе через API Home Assistant токеном користувача-агента: REST (`update.install`, `homeassistant.restart`,
`hassio.*`, перезавантаження запису конфігурації) і WebSocket `supervisor/api` (додатки, версія ОС). SSH не потрібен.
Одночасно — один прогін. Прошивки пристроїв (зокрема замків) звідси не ставляться.
"""
from __future__ import annotations
import json
import pathlib
import secrets
import threading
import time
import urllib.error

from . import ha_ops_update, os_child, paths
from . import quiet as quiet_mod
from . import updates as updates_mod
from .home import HomeError, link
from .ha_compare import diff, shrink, snapshot
from .ha_ops_base import (AFTER, EXTERNAL_LOST, EXTERNAL_TITLE, INTERRUPTED_NOT_SENT, INTERRUPTED_PC, INTERRUPTED_UNKNOWN, PC_DONE, KEEP_RUNS,
                          KEEP_TIMES, OUTAGE_TITLE, OpsError, OpsNotSent, OpsRefused, OpsUnknown, QUIET, STEP_TITLES, WAIT)
from .ha_ops_mcp import MCP_TOOLS, mcp_execute, mcp_plan, mcp_read
from .ha_ops_settle import Settle
from .ha_ops_watch import Watch

DIR = paths.STATE / "ha_ops"
SYSTEM = updates_mod.SYSTEM
CORE, OS, SUPERVISOR = (e for e, _ in sorted(SYSTEM.items(), key=lambda kv: kv[1]))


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
            raise OpsRefused(f"Home Assistant відповів {e.code}: {text[:300]}", e.code) from None

    def get(self, path: str, timeout: float = 30):
        return self._req("GET", path, None, timeout)

    def post(self, path: str, body=None, timeout: float = 30):
        return self._req("POST", path, body or {}, timeout)

    def registry(self, timeout: float = 30) -> list[dict]:
        """Реєстр сутностей: чия кожна (ha_groups.py)."""
        try:
            res = link.ws({"type": "config/entity_registry/list"}, timeout=timeout)[0]
        except HomeError as e:
            raise OpsError(str(e)) from None
        if res is None:
            raise OpsError("Home Assistant не віддав перелік сутностей.")
        return res

    def sup(self, endpoint: str, timeout: float = 30):
        """Supervisor (лише читання) через WebSocket `supervisor/api`."""
        try:
            res = link.ws({"type": "supervisor/api", "endpoint": endpoint, "method": "get"}, timeout=timeout)[0]
        except HomeError as e:
            raise OpsError(str(e)) from None
        if res is None:
            raise OpsError("Supervisor не відповів.")
        return res


def _quiet(minutes: int) -> None:
    try:
        quiet_mod.start("ha", minutes)
    except Exception as e:                # noqa: BLE001 — без тиші перезапуск підняв би тривогу: не починаємо
        raise OpsError("Вікно тиші не ввімкнулось: " + (str(e) or type(e).__name__)[:200]) from None


def quiet_left() -> float:
    """Скільки секунд іще триває вікно тиші вартового щодо HA (0 — його немає)."""
    return quiet_mod.left("ha")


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
    try:                              # ядром чи через Планувальник Windows — вирішує реєстр завдань
        jobs_registry.run_now(PC_REBOOT_JOB, force=True)
    except Exception as e:            # noqa: BLE001
        raise OpsError(f"Завдання планового перезапуску не стартувало: {e}") from None


class HaOps(Watch, Settle):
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
        self._owner: dict = {}               # сутність → чия вона (ha_groups.py); перечитується щопрогону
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
                asked = next((s.get("at") for s in r["steps"] if s["id"] == "act"), None) or r.get("started")
                up = os_child.booted() if text == INTERRUPTED_PC else None
                back = isinstance(up, float) and isinstance(asked, (int, float)) and up > asked      # AH-270: комп'ютер справді перезапустився
                text = PC_DONE if back else text
                how = "done" if back else "unknown" if sent else "failed"       # команду надіслано — «не вдалося» було б неправдою (AH-260)
                for s in r["steps"]:
                    if s["state"] == "running":
                        s.update(state=how, note=text)
                    elif s["state"] == "pending":
                        s["state"] = "skipped"
                r.update(state=how, finished=self._now(), result=text)
                journal = getattr(facade, "journal", None)
                if journal is not None:
                    try:
                        journal.add("ядро", "ops." + str(r.get("op")), True if back else None if sent else False, f"{r.get('title')} — {r.get('target')}: {text}")
                    except Exception as e:           # noqa: BLE001 — старт ядра від журналу не залежить
                        log.warning("прогони: запис про перерваний прогін не потрапив у журнал: %r", e)
                self._save()
            elif resume:
                r["resumed"] = True
                threading.Thread(target=self._resume, args=(r, point), daemon=True, name="ha-op-resume").start()
        stale = [r for r in self.runs if "follow_until" in r and not (resume and follow and r["state"] == "warn" and isinstance(r["follow_until"], (int, float)))]
        if resume and follow:            # звіт «із погіршеннями», за яким ще стежили, коли ядро зупинилось (AH-290)
            for r in self.runs:
                if r["state"] == "warn" and isinstance(r.get("follow_until"), (int, float)):      # строк минув — лише подивитись, що не піднялось
                    threading.Thread(target=self._follow, args=(r,), daemon=True, name="ha-op-follow").start()
        if watch:
            threading.Thread(target=self._watch_loop, daemon=True, name="ha-op-watch").start()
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

    def _unhush(self, run: dict, minutes: int, until: float) -> None:
        """Дію не надіслано: повернути вікно тиші таким, яким воно було до прогону (`until` — коли мало скінчитись).
        Довше за наше — його тим часом поставив хтось інший: не чіпаємо."""
        if self._quiet_left() > minutes * 60:
            return
        try:
            self._quiet(max(0.0, until - self._now()) / 60)
            self._step(run, "quiet", "done", "Дія не почалась — вікно тиші повернуто, як було")
        except Exception as e:           # noqa: BLE001 — відмова лишається відмовою, але мовчання людина має бачити
            self.log.warning("прогін %s: вікно тиші не знялось: %r", run["id"], e)
            self._step(run, "quiet", "failed", f"Вікно тиші зняти не вдалося: вартовий мовчатиме ще до {minutes} хв")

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
        kind, cur, calm = plan["kind"], ["act"], None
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
                left = self._quiet_left()
                if left < QUIET[kind] * 60:      # інакше _hush нічого не змінить, і повертати буде нічого
                    calm = self._now() + left
                self._hush(QUIET[kind])
                self._step(run, cur[0], "done", f"Вартовий і Home Assistant мовчать про перезапуск {QUIET[kind]} хв")
            cur[0] = "act"
            self._step(run, cur[0], "running")
            note = self._act(plan)
            self._step(run, cur[0], "done", note)
            self._after(run, plan, before, "wait", cur)
        except Exception as e:           # noqa: BLE001 — будь-який збій має стати звітом, а не тишею
            if isinstance(e, OpsNotSent) and calm is not None:
                self._unhush(run, QUIET[kind], calm)
            self._fail(run, cur[0], e)

    def _fail(self, run: dict, step: str, e: Exception) -> None:
        text = str(e) if isinstance(e, OpsError) else f"Збій: {e!r}"
        state = "unknown" if isinstance(e, OpsUnknown) else "failed"      # команда пішла: «не вдалося» було б неправдою (AH-260)
        self._step(run, step, state, text)
        if run.get("unsure"):            # стала інша версія — це головне, а не збій порівняння після неї
            state, text = "unknown", run["unsure"] + " Порівняти стан «до» й «після» не вдалося."
        self._finish(run, state, text)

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
            try:
                self._step(run, cur[0], "done", self._wait(plan, before, resumed))
            except OpsUnknown as e:      # стала інша версія: звіт «до й після» тут найпотрібніший, тож ідемо далі, а підсумок — «невідомо»
                with self._lock:
                    run["unsure"] = str(e)
                self._step(run, cur[0], "unknown", str(e))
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
        if rep["newly_unavailable"]:
            rep["groups"] = self._groups(rep["newly_unavailable"], kind, after["entries"])
        with self._lock:
            run["report"] = rep
        self._step(run, cur[0], "done", "Без погіршень" if not rep["worse"] else f"Варто глянути: {rep['worse']}")
        if run.get("unsure"):
            return self._finish(run, "unknown", run["unsure"])
        if rep["worse"]:                 # те, що просто довго стартує, ще повернеться: стежимо й знімаємо позначку самі (AH-290)
            with self._lock:
                run["follow_until"] = self._now() + self.follow_sec
                run.setdefault("back_at", self._now())
        self._finish(run, "done" if not rep["worse"] else "warn",
                     "Готово, погіршень немає." if not rep["worse"] else "Готово, але дещо змінилось на гірше — дивіться звіт.")
        if rep["worse"] and self.follow:
            threading.Thread(target=self._follow, args=(run,), daemon=True, name="ha-op-follow").start()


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
        except Exception as e:           # noqa: BLE001
            self._fail(run, cur[0], e)


    def _finish(self, run: dict, state: str, text: str) -> None:
        with self._lock:
            for s in run["steps"]:
                if s["state"] == "pending":
                    s["state"] = "skipped"
            run.update(state=state, result=text, finished=self._now())
            self._save()
        self._targets = None             # стани інтеграцій у переліку — вже не ті
        try:                             # після оновлення чи перезапуску перелік оновлень і «HA чекає на перезапуск» уже інші
            self.facade.updates.forget()
        except Exception:                # noqa: BLE001 — прогін має завершитись за будь-яких обставин
            pass
        self.facade.journal.add("ядро", "ops." + run["op"], None if state == "unknown" else state != "failed", f"{run['title']} — {run['target']}: {text}")
        self.log.info("прогін %s (%s — %s): %s", run["id"], run["title"], run["target"], text)

    def _act(self, plan: dict) -> str:
        kind = plan["kind"]
        body = ha_ops_update.body(self.ha, plan) if plan["op"] == "update" else None      # поза try: збій тут — «не надіслано»
        try:
            if body:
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
        except OpsRefused as e:          # 4xx — запит не прийнято, нічого не почалось; за 5xx дія могла початись
            if 400 <= e.code < 500:
                raise OpsNotSent(str(e)) from None
            raise
        except OpsError:
            raise                        # HA відповів відмовою — це справжня помилка
        except Exception:                # noqa: BLE001 — з'єднання обірвалось, бо HA вже перезапускається
            return "Команду надіслано (з'єднання обірвалось — Home Assistant перезапускається)"


