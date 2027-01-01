"""Тести оркестратора оновлень і перезапусків HA (AH-158). Home Assistant — заступник: нічого справжнього не змінюється."""
import sys, json, logging, pathlib, tempfile, time, types, datetime
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import ha_ops as o, i18n
o.os_child.booted = lambda: None      # справжній час завантаження цього комп'ютера до вигаданого годинника стосунку не має

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

# ---- знімок і порівняння ----
A = {"version": "1", "os": "18.4", "states": 10, "unavailable": ["a", "b"], "automations": {"automation.x": "on", "automation.y": "off", "automation.z": "on"},
     "entries": {"e1": {"name": "mqtt: M", "state": "loaded"}, "e2": {"name": "dlna: D", "state": "setup_retry"}, "e3": {"name": "zha: Z", "state": "loaded"}},
     "addons": {"z2m": {"name": "Zigbee2MQTT", "state": "started", "version": "1"}, "ssh": {"name": "SSH", "state": "stopped", "version": "1"}}}
B = json.loads(json.dumps(A)); B.update(version="2", states=11, unavailable=["b", "c"])
B["automations"].update({"automation.x": "unavailable", "automation.y": "on"}); del B["automations"]["automation.z"]
B["entries"]["e1"]["state"] = "setup_error"; B["entries"]["e2"]["state"] = "loaded"; del B["entries"]["e3"]
B["addons"]["z2m"].update(state="error", version="2")
d = o.diff(A, B)
check("diff: versions", d["version"] == ["1", "2"] and d["states"] == [10, 11])
check("diff: newly unavailable and came back", d["newly_unavailable"] == ["c"] and d["came_back"] == 1)
check("diff: only regressions of entries", d["entries"] == [{"id": "e1", "name": "mqtt: M", "was": "loaded", "now": "setup_error"}, {"id": "e3", "name": "zha: Z", "was": "loaded", "now": "немає"}])
check("diff: automations that were on", d["automations"] == [{"name": "automation.x", "was": "on", "now": "unavailable"}, {"name": "automation.z", "was": "on", "now": "немає"}])
check("diff: add-ons", d["addons"] == [{"id": "z2m", "name": "Zigbee2MQTT", "was": "started", "now": "error"}] and d["addon_versions"] == [{"name": "Zigbee2MQTT", "was": "1", "now": "2"}])
check("diff: worse count; no change → 0", d["worse"] == 6 and o.diff(A, A)["worse"] == 0)

# ---- заступник Home Assistant ----
class FakeHa:
    def __init__(self):
        self.t = 0.0                      # «час» рухає sleep
        self.boot = -1000.0               # коли HA стартував востаннє (для last_updated)
        self.down_until = -1.0
        self.version = "2026.12.3"
        self.calls = []
        self.unavail = 5
        self.upd = {"state": "on", "installed": "2.14.4", "latest": "2.15.0", "in_progress": False}
        self.entry_state = "loaded"; self.addon_state = "started"
        self.check = {"result": "valid"}
        self.becomes = None               # яка версія стає насправді (None — та, що просили)
        self.fails_code = 500; self.install_fails = None; self.install_noop = False; self.never_down = False; self.after_unavail = None
        self.core_state = "RUNNING"; self.gone = set()      # gone: сутності, яких у HA зараз просто немає
        self.late = {}                    # номер сутності → через скільки секунд після повернення HA вона оживає
        self.down_for = 35
    def _up(self):
        if self.t < self.down_until: raise ConnectionError("down")
    def get(self, path, timeout=30):
        self._up()
        if path == "/api/config": return {"version": self.version, "state": self.core_state}
        if path == "/api/states":
            lu = datetime.datetime.fromtimestamp(self.boot, datetime.timezone.utc).isoformat()
            return [{"entity_id": f"sensor.s{i}", "state": "unavailable" if i < self.unavail or (self.down_until >= 0 and self.t < self.down_until + self.late.get(i, -1e9)) else "1", "last_updated": lu} for i in range(20) if i not in self.gone] + [{"entity_id": "automation.a", "state": "on", "last_updated": lu}]
        if path == "/api/config/config_entries/entry":
            return [{"entry_id": "e1", "domain": "mqtt", "title": "Broker", "state": self.entry_state, "supports_unload": True, "disabled_by": None},
                    {"entry_id": "e2", "domain": "upnp", "title": "Router", "state": "loaded", "supports_unload": False, "disabled_by": None},
                    {"entry_id": "e3", "domain": "zha", "title": "Off", "state": "not_loaded", "supports_unload": True, "disabled_by": "user"}]
        if path.startswith("/api/states/update."):
            return {"state": self.upd["state"], "attributes": {"installed_version": self.version if path.endswith(o.CORE) else self.upd["installed"], "in_progress": self.upd["in_progress"],
                    "latest_version": self.upd["latest"], "supported_features": self.upd.get("feats", 9)}}
        raise KeyError(path)
    def post(self, path, body=None, timeout=30):
        self._up(); self.calls.append((path, body))
        if path == "/api/config/core/check_config": return self.check
        if path == "/api/services/update/install":
            if self.install_fails: raise o.OpsRefused(self.install_fails, self.fails_code)
            if not self.install_noop:
                self.upd.update(installed=self.becomes or body.get("version") or self.upd["latest"], state="off")
                if body["entity_id"] == o.CORE:
                    self.down_until = self.t + 40; self.version = self.upd["latest"]; raise ConnectionError("reset")
        if path in ("/api/services/homeassistant/restart", "/api/services/hassio/host_reboot") and not self.never_down:
            self.down_until = self.t + self.down_for
            if self.after_unavail is not None: self.unavail = self.after_unavail
        return []
    def sup(self, endpoint, timeout=30):
        self._up()
        if endpoint == "/os/info": return {"version": "18.4"}
        if endpoint == "/addons": return {"addons": [{"slug": "z2m", "name": "Zigbee2MQTT", "state": self.addon_state, "version": "2.14.4"}]}
        if endpoint == "/addons/z2m/info": return {"state": self.addon_state}
        raise KeyError(endpoint)

def make(ha=None, items=None, tmp=None, on_sleep=None, **kw):
    ha = ha or FakeHa()
    tmp = tmp or pathlib.Path(tempfile.mkdtemp())
    journal, quiet, pc = [], [], []
    items = items if items is not None else [
        {"id": "update.zigbee2mqtt_update", "name": "Zigbee2MQTT", "kind": "software", "available": True, "in_progress": False, "installed": "2.14.4", "latest": "2.15.0", "backup": True, "restart_after": True},
        {"id": o.CORE, "name": "Home Assistant Core", "kind": "system", "available": True, "in_progress": False, "installed": "2026.12.3", "latest": "2.15.0", "backup": True},
        {"id": "update.lock_firmware", "name": "Замок", "kind": "firmware", "available": True, "in_progress": False, "installed": "1", "latest": "2", "backup": False},
        {"id": "update.fresh", "name": "Fresh", "kind": "software", "available": False, "in_progress": False, "installed": "1", "latest": "1", "backup": False}]
    facade = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)),
                                   updates=types.SimpleNamespace(forgot=[], describe=lambda refresh=False: {
                                       "items": items, "restart": {"needed": True, "for": [{"name": "Thing", "since": None}]}}))
    facade.updates.forget = lambda: facade.updates.forgot.append(1)
    box = []
    def sleep(s):
        if on_sleep: on_sleep(box[0])
        ha.t += s
    facade.rechecks = []; facade.run_engine_now = lambda name: facade.rechecks.append(name)
    ops = o.HaOps(facade, logging.getLogger("t"), ha, tmp, quiet=lambda m: quiet.append(m), pc_reboot=lambda: pc.append(1),
                  sleep=sleep, now=lambda: ha.t, poll=10, settle_gap=30, **{"settle_max": 600, "follow": False, "watch": False, **kw})
    box.append(ops); ops.facade_ = facade
    return ops, ha, types.SimpleNamespace(journal=journal, quiet=quiet, pc=pc, tmp=tmp)
def read_runs(tmp):
    for _ in range(50):                   # прогін щойно завершився й ще дописує файл — Windows не дає читати під час заміни
        try: return json.loads((tmp / "runs.json").read_text(encoding="utf-8"))
        except (OSError, ValueError): time.sleep(0.02)
    raise AssertionError("runs.json не читається")
def done_(ops, journal=None):
    """Стан «завершено» видно раніше, ніж допишеться файл і журнал: дочекатися обох."""
    with ops._lock: pass
    for _ in range(100):
        if journal is None or journal: break
        time.sleep(0.01)
ALL = []                                  # усі завершені прогони — наприкінці перевіряється англійська
def run(ops, plan):
    r = ops.start(plan, "ui")
    for _ in range(400):
        cur = next(x for x in ops.runs if x["id"] == r["id"])
        if cur["state"] != "running": done_(ops); ALL.append(cur); return cur
        time.sleep(0.01)
    raise AssertionError("прогін не завершився")
def refused(fn, *a, part=""):
    try: fn(*a)
    except o.OpsError as e: return part in str(e)
    return False
steps = lambda r: [(s["id"], s["state"]) for s in r["steps"]]

# ---- плани ----
ops, ha, x = make()
p = ops.plan_update("update.zigbee2mqtt_update")
check("plan: add-on update is confirm, with backup", p["risk"] == "confirm" and p["kind"] == "software" and p["backup"] and p["to"] == "2.15.0")
check("plan: says when the update needs a restart afterwards", p["restart_after"] is True and ops.plan_update(o.CORE)["restart_after"] is False)
check("plan: Core update is dangerous", ops.plan_update(o.CORE)["risk"] == "dangerous" and ops.plan_update(o.CORE)["kind"] == "core")
check("plan: firmware refused (locks never)", refused(ops.plan_update, "update.lock_firmware", part="Прошивки"))
check("plan: nothing to install / unknown", refused(ops.plan_update, "update.fresh") and refused(ops.plan_update, "update.nope"))
check("plan: restarts", ops.plan_restart("core")["risk"] == "confirm" and ops.plan_restart("host")["risk"] == "dangerous" and ops.plan_restart("pc")["risk"] == "dangerous"
      and ops.plan_restart("addon", "z2m")["target"] == "Zigbee2MQTT" and ops.plan_restart("entry", "e1")["target"] == "mqtt: Broker")
check("plan: how to ask a person — fixes at once, updates and Core restart one click, machine reboots by typed name (AH-242)",
      [ops.plan_restart(k, x)["ask"] for k, x in (("addon", "z2m"), ("entry", "e1"), ("core", ""), ("host", ""), ("pc", ""))] == ["none", "none", "click", "type", "type"]
      and ops.plan_update(o.CORE)["ask"] == "click" and ops.plan_update("update.zigbee2mqtt_update")["ask"] == "click")
check("plan: risk for agents is unchanged by the way a person is asked", ops.plan_restart("addon", "z2m")["risk"] == "confirm" and ops.plan_restart("entry", "e1")["risk"] == "confirm")
check("plan: unknown targets", refused(ops.plan_restart, "addon", "x") and refused(ops.plan_restart, "entry", "e2") and refused(ops.plan_restart, "entry", "e3") and refused(ops.plan_restart, "boom"))
t = ops.targets()
check("targets: only reloadable, enabled entries", [e["id"] for e in t["entries"]] == ["e1"] and t["addons"][0]["slug"] == "z2m")

# ---- оновлення додатка ----
r = run(ops, p)
check("add-on update: all steps done", r["state"] == "done" and steps(r) == [(s, "done") for s in ("snapshot", "quiet", "act", "wait", "settle", "compare")])
check("install call with backup", ("/api/services/update/install", {"entity_id": "update.zigbee2mqtt_update", "backup": True}) in ha.calls)
check("quiet window before the install", x.quiet == [10] and r["report"]["worse"] == 0 and r["from"] == "2.14.4" and r["to"] == "2.15.0")
check("snapshots saved, journal start+finish", (x.tmp / f"{r['id']}-before.json").is_file() and (x.tmp / f"{r['id']}-after.json").is_file() and len(x.journal) == 2)
check("persisted", read_runs(x.tmp)[-1]["state"] == "done")
check("describe: nothing running, history", ops.describe()["current"] is None and ops.describe()["runs"][0]["id"] == r["id"])

# ---- оновлення Core: з'єднання рветься, HA лягає й повертається ----
ops, ha, x = make()
r = run(ops, ops.plan_update(o.CORE))
check("core update through a restart", r["state"] == "done" and "обірвалось" in r["steps"][2]["note"] and x.quiet == [20] and r["report"]["version"] == ["2026.12.3", "2.15.0"])

# ---- HA відмовив в оновленні ----
ops, ha, x = make(); ha.install_fails = "Home Assistant відповів 500: AppManager.update blocked"
r = run(ops, ops.plan_update("update.zigbee2mqtt_update"))
check("install refused → failed at act, later steps skipped", r["state"] == "failed" and "blocked" in r["result"] and steps(r)[2:] == [("act", "failed"), ("wait", "skipped"), ("settle", "skipped"), ("compare", "skipped")])

# ---- оновлення нічого не зробило ----
ops, ha, x = make(); ha.install_noop = True
r = run(ops, ops.plan_update("update.zigbee2mqtt_update"))
check("version did not change → failed at wait", r["state"] == "failed" and "лишилась 2.14.4" in r["result"] and steps(r)[3] == ("wait", "failed"))

# ---- рівно погоджена версія (AH-340): між планом і командою вийшла новіша, або стан уже не той ----
sent = lambda ha: [b for p_, b in ha.calls if p_.endswith("/update/install")]
def between(change, feats=9, left=0.0, longer=False, mute_fails=False):
    """Прогін, посеред якого (після вікна тиші, перед командою) світ змінився; вікно тиші — справжнє, з відліком."""
    ops, ha, x = make(); ha.upd["feats"] = feats; until = [ha.t + left]
    def quiet_left():
        if left > 600 and ha.upd["latest"] == "2.15.0": change(ha)      # наше вікно тиші тут не вмикається, тож і світ міняється не в ньому
        return max(0.0, until[0] - ha.t)
    ops._quiet_left = quiet_left
    def quiet(m):
        if mute_fails and len(x.quiet) == 1: raise o.OpsError("ні")
        x.quiet.append(m); until[0] = ha.t + m * 60
        if len(x.quiet) == 1:
            ha.t += 5; change(ha)
            if longer: until[0] = ha.t + 7200
    ops._quiet = quiet
    return run(ops, ops.plan_update("update.zigbee2mqtt_update")), ha, x, ops._quiet_left()
newer = lambda ha: ha.upd.update(latest="2.16.0")
r, ha, x, left = between(newer)
check("a newer one came out, no choice of version: refused, both named, nothing sent, the quiet window is off", r["state"] == "failed" and "2.15.0" in r["result"] and "2.16.0" in r["result"] and sent(ha) == [] and left == 0 and steps(r)[1:3] == [("quiet", "done"), ("act", "failed")] and "sent_at" not in r)
r, ha, x, left = between(newer, feats=11)
check("…can be told the version: exactly the approved one", r["state"] == "done" and sent(ha) == [{"entity_id": "update.zigbee2mqtt_update", "version": "2.15.0", "backup": True}] and ha.upd["installed"] == "2.15.0" and left > 0)
def deaf(ha):
    get = ha.get; ha.get = lambda path, timeout=30: 1 / 0 if path.startswith("/api/states/update.") else get(path, timeout)
for name, change in (("no answer", deaf), ("entity unavailable", lambda ha: ha.upd.update(state="unavailable")), ("no installed version", lambda ha: ha.upd.update(installed=None)), ("already being installed", lambda ha: ha.upd.update(in_progress=True)),
                     ("another version installed meanwhile", lambda ha: ha.upd.update(installed="2.14.9")), ("no longer offered", lambda ha: ha.upd.update(state="off"))):
    for feats in (9, 11):
        r, ha, x, left = between(change, feats)
        check(f"{name} (features {feats}): refused, nothing sent, no quiet window left", r["state"] == "failed" and r["result"].startswith("Оновлення не розпочато") and sent(ha) == [] and left == 0)
r, ha, x, left = between(newer, left=300)
check("a shorter window of the owner's is back as it was", 290 <= left <= 295 and sent(ha) == [])
r, ha, x, left = between(newer, left=3600)
check("a longer one was never touched", x.quiet == [] and left == 3600 and sent(ha) == [] and r["state"] == "failed")
r, ha, x, left = between(newer, longer=True)
check("one made longer meanwhile stays", left == 7200 and sent(ha) == [])
r, ha, x, left = between(newer, mute_fails=True)
check("could not take it off: said so", r["state"] == "failed" and "2.16.0" in r["result"] and ("quiet", "failed") in steps(r) and "зняти не вдалося" in r["steps"][1]["note"])
for feats in (9, 11):
    ops, ha, x = make(); ha.becomes = "2.16.0"; ha.upd["feats"] = feats
    r = run(ops, ops.plan_update("update.zigbee2mqtt_update"))
    check("another version got installed: neither done nor failed, both named, the comparison is made", r["state"] == "unknown" and steps(r)[3:] == [("wait", "unknown"), ("settle", "done"), ("compare", "done")] and r["report"] is not None and "2.15.0" in r["result"] and "2.16.0" in r["result"] and x.journal[-1][2] is None)

ops, ha, x = make(); ha.becomes = "2.16.0"
real_snap = o.snapshot; o.snapshot = lambda h: real_snap(h) if not ops.runs[-1].get("unsure") else (_ for _ in ()).throw(ConnectionError("down"))
r = run(ops, ops.plan_update("update.zigbee2mqtt_update")); o.snapshot = real_snap
check("the comparison failed after another version: both versions stay in the outcome", r["state"] == "unknown" and "2.16.0" in r["result"] and "Порівняти" in r["result"] and steps(r)[-1] == ("compare", "failed") and x.journal[-1][2] is None)
ops, ha, x = make(on_sleep=lambda op: setattr(ha, "unavail", 9)); ha.becomes = "2.16.0"
r = run(ops, ops.plan_update("update.zigbee2mqtt_update"))
check("…and nothing promises to keep watching", r["state"] == "unknown" and r["report"]["worse"] == 4 and "стежу" not in r["steps"][-2]["note"] and "не повернулись" in r["steps"][-2]["note"] and "follow_until" not in r)
for code, off in ((400, True), (500, False)):
    def refuse(ha, code=code): ha.install_fails, ha.fails_code = "Backup is not supported", code
    r, ha, x, left = between(refuse)
    check(f"Home Assistant said {code}: the quiet window " + ("is off, nothing had begun" if off else "stays, something may have begun"), r["state"] == "failed" and (left == 0) is off)

# ---- перезапуск Core ----
ops, ha, x = make()
r = run(ops, ops.plan_restart("core"))
check("core restart: check → quiet → restart → back", r["state"] == "done" and [s for s, _ in steps(r)] == ["snapshot", "check", "quiet", "act", "wait", "settle", "compare"]
      and [c[0] for c in ha.calls] == ["/api/config/core/check_config", "/api/services/homeassistant/restart"])
ops, ha, x = make(); ha.check = {"result": "invalid", "errors": "bad yaml in packages/x.yaml"}
r = run(ops, ops.plan_restart("core"))
check("bad config → restart never sent", r["state"] == "failed" and "bad yaml" in r["result"] and [c[0] for c in ha.calls] == ["/api/config/core/check_config"] and x.quiet == [])
ops, ha, x = make(); ha.never_down = True
r = run(ops, ops.plan_restart("core"))
check("HA never went down → failed", r["state"] == "failed" and "не пішов" in r["result"])
ops, ha, x = make(); ha.after_unavail = 8
r = run(ops, ops.plan_restart("core"))
check("worse after restart → warn with the list", r["state"] == "warn" and r["report"]["newly_unavailable"] == ["sensor.s5", "sensor.s6", "sensor.s7"] and "далі не чекаю" not in r["steps"][5]["note"])

# ---- хост, додаток, інтеграція, комп'ютер ----
ops, ha, x = make()
r = run(ops, ops.plan_restart("host"))
check("host reboot", r["state"] == "done" and x.quiet == [30] and ha.calls[-1][0] == "/api/services/hassio/host_reboot")
r = run(ops, ops.plan_restart("addon", "z2m"))
check("add-on restart", r["state"] == "done" and ha.calls[-1] == ("/api/services/hassio/addon_restart", {"addon": "z2m"}))
r = run(ops, ops.plan_restart("entry", "e1"))
check("integration reload: no quiet window", r["state"] == "done" and ha.calls[-1][0] == "/api/config/config_entries/entry/e1/reload" and "quiet" not in [s for s, _ in steps(r)] and x.quiet == [30, 10])
ha.entry_state = "setup_error"
r = run(ops, ops.plan_restart("entry", "e1"))
check("integration did not load → failed", r["state"] == "failed" and "інтеграцію завантажено" in r["result"])
ha.entry_state = "loaded"
r = run(ops, ops.plan_restart("pc"))
check("this PC: only the planned-reboot task", r["state"] == "done" and x.pc == [1] and steps(r) == [("act", "done")] and ha.calls[-1][0].endswith("/reload"))

# ---- одночасно один; перезапуск ядра посеред прогону ----
import threading
ops, ha, x = make(); gate = threading.Event()
ops._quiet = lambda m: gate.wait(2)
ops.start(ops.plan_restart("addon", "z2m"), "ui")
check("second run refused while one runs", refused(ops.start, ops.plan_restart("core"), "ui", part="Інший прогін"))
check("describe shows the current run", ops.describe()["current"]["state"] == "running")
raw = read_runs(x.tmp)
gate.set()
for _ in range(400):                      # прогін ще пише в цей файл: підміняти його можна лише після кінця
    if ops.describe()["current"] is None: break
    time.sleep(0.01)
done_(ops)
(x.tmp / "runs.json").write_text(json.dumps(raw), encoding="utf-8")          # файл, яким його застав би збій ядра
ops2 = o.HaOps(types.SimpleNamespace(), logging.getLogger("t"), ha, x.tmp, watch=False)
check("interrupted run → failed with an explanation", ops2.runs[-1]["state"] == "failed" and "Ядро перезапустилось" in ops2.runs[-1]["result"] and ops2.describe()["current"] is None)

# ---- поновлення після перезапуску ядра (AH-171) ----
def crashed(kind_plan, cut, act_state="done", t_act=100.0, mutate=None):
    """Прогін, який ядро покинуло на кроці `cut`: готовий запис + знімок «до», як їх лишив би збій."""
    ops, ha, x = make()
    plan = kind_plan(ops)
    r = run(ops, plan)
    calls = len(ha.calls)
    rec = read_runs(x.tmp)[-1]
    seen = False
    for s_ in rec["steps"]:
        if s_["id"] == cut: seen = True
        if s_["id"] == "act": s_["at"] = t_act
        if seen: s_.update(state="running" if s_["id"] == cut else "pending", note="")
    if cut != "act" and act_state != "done": raise AssertionError
    if cut == "act": rec["steps"][[s_["id"] for s_ in rec["steps"]].index("act")]["state"] = act_state
    rec.update(state="running", finished=None, result="", report=None)
    if mutate: mutate(rec, x, ha)
    (x.tmp / "runs.json").write_text(json.dumps([rec]), encoding="utf-8")
    (x.tmp / f"{rec['id']}-after.json").unlink(missing_ok=True)
    return ha, x, rec, calls
def reopen(ha, x):
    journal = []
    facade = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a, **k: journal.append(a)))
    def sleep(s_): ha.t += s_
    ops = o.HaOps(facade, logging.getLogger("t"), ha, x.tmp, sleep=sleep, now=lambda: ha.t, poll=10, settle_gap=30, settle_max=600, watch=False)
    for _ in range(400):
        if ops.runs[-1]["state"] != "running": break
        time.sleep(0.01)
    done_(ops, journal if ops.runs[-1].get("resumed") else None)
    ALL.append(ops.runs[-1])
    return ops, ops.runs[-1], journal

upd = lambda ops: ops.plan_update("update.zigbee2mqtt_update")
ha, x, rec, calls = crashed(upd, "wait")
ops2, r, j = reopen(ha, x)
check("resume at wait: finished with a report, nothing sent twice", r["state"] == "done" and r.get("resumed") and r["report"]["worse"] == 0
      and len(ha.calls) == calls and steps(r)[-3:] == [("wait", "done"), ("settle", "done"), ("compare", "done")] and (x.tmp / f"{r['id']}-after.json").is_file())
check("resume: journal gets the outcome; the plan stays out of the API", len(j) == 1 and "plan" not in ops2.describe()["runs"][0] and "plan" in ops2.runs[-1])
check("resume: persisted as done", read_runs(x.tmp)[-1]["state"] == "done")

ha, x, rec, calls = crashed(upd, "compare")
ops2, r, j = reopen(ha, x)
check("resume at compare: only the comparison is redone", r["state"] == "done" and len(ha.calls) == calls and r["report"] is not None)

def not_installed(rec, x, ha): ha.upd.update(installed="2.14.4", state="on")
ha, x, rec, calls = crashed(upd, "act", "running", mutate=not_installed)
ops2, r, j = reopen(ha, x)
check("resume, command never arrived: honest failure, not sent again", r["state"] == "failed" and "лишилась 2.14.4" in r["result"] and len(ha.calls) == calls)

core = lambda ops: ops.plan_restart("core")
def booted_after(rec, x, ha): ha.boot = 130.0
ha, x, rec, calls = crashed(core, "act", "running", mutate=booted_after)
ops2, r, j = reopen(ha, x)
check("resume core restart: HA came back while the core was down", r["state"] == "done" and "поки ядро не працювало" in r["steps"][4]["note"] and len(ha.calls) == calls)
ha, x, rec, calls = crashed(core, "act", "running")            # HA не перезапускався: last_updated старий
ops2, r, j = reopen(ha, x)
check("resume core restart: HA never restarted → failed, restart not re-sent", r["state"] == "failed" and "не пішов" in r["result"] and len(ha.calls) == calls)
def down_now(rec, x, ha): ha.down_until = ha.t + 60; ha.boot = ha.t + 60
ha, x, rec, calls = crashed(core, "wait", mutate=down_now)
ops2, r, j = reopen(ha, x)
check("resume core restart: HA still down → waits for it", r["state"] == "done" and r["steps"][4]["note"] == "Home Assistant знову працює")

addon = lambda ops: ops.plan_restart("addon", "z2m")
ha, x, rec, calls = crashed(addon, "act", "running")
ops2, r, j = reopen(ha, x)
check("resume add-on restart mid-command: says it is unsure", r["state"] == "done" and "невідомо" in r["steps"][3]["note"])

ha, x, rec, calls = crashed(upd, "quiet")
ops2, r, j = reopen(ha, x)
check("interrupted before the action → closed as not sent", r["state"] == "failed" and "команду не надіслано" in r["result"] and len(ha.calls) == calls
      and steps(r)[1:] == [("quiet", "failed"), ("act", "skipped"), ("wait", "skipped"), ("settle", "skipped"), ("compare", "skipped")] and not r.get("resumed"))
def no_plan(rec, x, ha): rec.pop("plan")
ha, x, rec, calls = crashed(upd, "wait", mutate=no_plan)
ops2, r, j = reopen(ha, x)
check("old record without a plan, command already sent → unknown, not failed (AH-260)", r["state"] == "unknown" and "міг завершити сам" in r["result"]
      and ("wait", "unknown") in steps(r) and not any(st_ == "failed" for _, st_ in steps(r)))
def no_before(rec, x, ha): (x.tmp / f"{rec['id']}-before.json").unlink()
ha, x, rec, calls = crashed(upd, "settle", mutate=no_before)
ops2, r, j = reopen(ha, x)
check("no «before» snapshot → unknown (the command had gone), says why, and the journal row is unknown too (AH-260)",
      r["state"] == "unknown" and "не зберігся" in r["result"] and not any(st_ == "failed" for _, st_ in steps(r)) and j[-1][2] is None)
def as_pc(rec, x, ha): rec["plan"]["kind"] = "pc"
ha, x, rec, calls = crashed(upd, "act", "running", mutate=as_pc)
ops2, r, j = reopen(ha, x)
check("this PC is never resumed: the outcome is unknown, nothing is sent again", r["state"] == "unknown" and x.pc == [])
check("and the text speaks about the computer, not Home Assistant", "комп'ютера" in r["result"] and "Home Assistant" not in r["result"])
check("the journal row of an interrupted run has an English form", j[-1][2] is None and not any("а" <= ch.lower() <= "я" for ch in i18n.tr(j[-1][3].replace(r["title"], "T").replace(r["target"], "X"), "en")))

o.os_child.booted = lambda: 9e12
ha, x, rec, calls = crashed(upd, "act", "running", mutate=as_pc); ops2, r, j = reopen(ha, x); o.os_child.booted = lambda: None
check("the computer has started since then: the restart did happen, nobody has to check", r["state"] == "done" and j[-1][2] is True and "перезапустився" in r["result"] and x.pc == [] and not any(s_ in ("running", "pending", "unknown") for _, s_ in steps(r)))

# ---- інструменти для агентів через шлюз (AH-171) ----
from aihome_cc import agent_gateway as g
def gateway():
    ops, ha, x = make()
    f = ops.facade
    f.ops = ops
    f.journal.rows = x.journal
    gw = g.AgentGateway(f, logging.getLogger("t"), g.Approvals(x.tmp / "approvals.json"), g.Rules(x.tmp / "rules.json"))
    return gw, ops, ha, x
def denied(gw, tool, args, part=""):
    try: gw.call(tool, args, "mcp:a")
    except g.GatewayError as e: return part in str(e)
    return False
def settle(ops):
    for _ in range(400):
        if ops.runs and ops.runs[-1]["state"] != "running": return ops.runs[-1]
        time.sleep(0.01)
    raise AssertionError("прогін не завершився")

gw, ops, ha, x = gateway()
names = {t["name"]: t for t in gw.tools()}
check("mcp: catalogue has the tools; reads marked read-only", all(n in names for n in o.MCP_TOOLS) and names["updates_list"]["read_only"] and names["ops_status"]["read_only"]
      and names["restart_targets"]["read_only"] and not names["update_install"]["read_only"] and not names["restart"]["read_only"])
r = gw.call("updates_list", {}, "mcp:a")["result"]
check("mcp: updates_list says which update needs a restart afterwards and what already waits for one (AH-267)",
      r["items"][0]["restart_after"] is True and not r["items"][1]["restart_after"] and r["restart_pending"] == ["Thing"])
check("mcp: updates_list hides firmware entirely", [i["id"] for i in r["items"]] == ["update.zigbee2mqtt_update", o.CORE, "update.fresh"] and r["firmware_hidden"] == 1 and r["available"] == 2)
check("mcp: restart_targets and empty ops_status", gw.call("restart_targets", {}, "mcp:a")["result"]["addons"][0]["slug"] == "z2m" and gw.call("ops_status", {}, "mcp:a")["result"] == {"current": None, "runs": []})
check("mcp: firmware install refused (never opened)", denied(gw, "update_install", {"entity": "update.lock_firmware"}, "Прошивки") and ha.calls == [])
check("mcp: dangerous refused — Core update, host, this PC", denied(gw, "update_install", {"entity": o.CORE}, "небезпечна") and denied(gw, "restart", {"kind": "host"}, "небезпечна")
      and denied(gw, "restart", {"kind": "pc"}, "небезпечна") and ha.calls == [] and x.pc == [] and gw.approvals.pending() == [])
check("mcp: bad params", denied(gw, "update_install", {}, "entity") and denied(gw, "update_install", {"entity": "update.nope"}, "немає") and denied(gw, "restart", {"kind": "addon"}, "target")
      and denied(gw, "restart", {"kind": "addon", "target": "x"}, "Такого додатка") and denied(gw, "restart", {"kind": "boom"}, "Невідомий")
      and denied(gw, "restart", {"kind": "core", "force": True}, "Зайві") and denied(gw, "ops_status", {"limit": "5"}, "limit"))
r = gw.call("update_install", {"entity": "update.zigbee2mqtt_update"}, "mcp:a")
check("mcp: add-on update → approval, nothing sent yet", r["status"] == "approval_required" and r["title"] == "Оновити Zigbee2MQTT" and ha.calls == [] and ops.runs == [])
ap = gw.approvals.pending()[0]
check("mcp: approval is one-off (no standing rule), same level as the app", ap["rule"] is None and ap["risk"] == "confirm" and ap["args"] == {"entity": "update.zigbee2mqtt_update", "to": "2.15.0"} and "2.14.4 → 2.15.0" in ap["summary"])
done = gw.decide(ap["id"], True, "ui")
run_ = settle(ops)
check("mcp: after approval the supervised run starts and finishes", done["state"] == "done" and "ops_status" in done["result"] and run_["state"] == "done" and run_["by"].startswith("mcp:a")
      and ("/api/services/update/install", {"entity_id": "update.zigbee2mqtt_update", "backup": True}) in ha.calls)
st = gw.call("ops_status", {"limit": 1}, "mcp:a")["result"]
check("mcp: ops_status shows the run with its report, without the plan", st["current"] is None and st["runs"][0]["id"] == run_["id"] and st["runs"][0]["report"]["worse"] == 0 and "plan" not in st["runs"][0])
r = gw.call("restart", {"kind": "core"}, "mcp:a"); ap = gw.approvals.pending()[0]
check("mcp: Core restart → approval", r["status"] == "approval_required" and ap["args"] == {"kind": "core"} and ap["title"] == "Перезапустити Home Assistant")
gw.decide(ap["id"], False, "ui")
check("mcp: denied → nothing sent", not any(c[0].endswith("/restart") for c in ha.calls))
r = gw.call("restart", {"kind": "entry", "target": "e1"}, "mcp:a"); ap = gw.approvals.pending()[0]
ha.entry_state = "gone"; ops._targets = None
ha_get = ha.get
ha.get = lambda path, timeout=30: [] if path == "/api/config/config_entries/entry" else ha_get(path, timeout)
done = gw.decide(ap["id"], True, "ui")
check("mcp: target vanished before approval → fails cleanly, nothing sent", done["state"] == "failed" and "Такої інтеграції" in done["result"] and not any(c[0].endswith("/reload") for c in ha.calls))
ha.get = ha_get
gw, ops, ha, x = gateway(); gate = threading.Event(); ops._quiet = lambda m: gate.wait(2)
gw.call("restart", {"kind": "addon", "target": "z2m"}, "mcp:a"); a1 = gw.approvals.pending()[0]
gw.call("restart", {"kind": "core"}, "mcp:a"); a2 = [p_ for p_ in gw.approvals.pending() if p_["id"] != a1["id"]][0]
d1 = gw.decide(a1["id"], True, "ui"); d2 = gw.decide(a2["id"], True, "ui")
check("mcp: one run at a time also for agents", d1["state"] == "done" and d2["state"] == "failed" and "Інший прогін" in d2["result"])
gate.set(); settle(ops)

# ---- англійська: у прогонах не лишається українських рядків (AH-171) ----
from aihome_cc import i18n
cyr = lambda v: isinstance(v, str) and any("а" <= ch.lower() <= "я" or ch in "іїєґІЇЄҐ" for ch in v)
left = set()
# ---- повільні інтеграції після перезапуску (AH-290) ----
def settle_note(r): return next(s_["note"] for s_ in r["steps"] if s_["id"] == "settle")
def learned(tmp): return json.loads((tmp / "recovery.json").read_text(encoding="utf-8"))
# 1. сутність, про яку нічого не відомо, повертається за півтори хвилини: чекаємо (типові три хвилини), звіт чистий, час записано
ops, ha, x = make(); ha.late = {7: 100}
r = run(ops, ops.plan_restart("core"))
check("slow entity inside the default allowance: done, nothing in the report", r["state"] == "done" and r["report"]["worse"] == 0 and settle_note(r) == "Недоступних сутностей: 5 (було 5)" and "follow_until" not in r)
check("…and how long it took is remembered", list(learned(x.tmp)["core"]) == ["sensor.s7"] and 90 <= learned(x.tmp)["core"]["sensor.s7"][0] <= 130)
check("…the watchdog is asked to look again once things settled", ops.facade_.rechecks == ["watchdog"])
# 2. інвертор: сім хвилин, про нього ще нічого не відомо — звіт із погіршенням, але за ним стежать
ops, ha, x = make(); ha.late = {7: 420, 8: 420}
r = run(ops, ops.plan_restart("core"))
check("slower than the default allowance: warn, and the note says it is still watched", r["state"] == "warn" and r["report"]["newly_unavailable"] == ["sensor.s7", "sensor.s8"]
      and "2 не повернулись за 3 хв — стежу далі" in settle_note(r) and abs(r["follow_until"] - ha.t - 3600) < 5)
check("…the public run carries the follow-up deadline", "follow_until" in ops._public(r))
ops._follow(r)
check("the entities came back afterwards: the run turns to done by itself", r["state"] == "done" and r["report"]["worse"] == 0 and r["report"]["recovered"] == 2
      and r["result"].startswith("Готово: усе, що після прогону було недоступне, повернулось (останнє — через") and "follow_until" not in r)
check("…the step notes no longer promise or warn", settle_note(r).endswith("— повернулись пізніше") and r["steps"][-1]["note"] == "Без погіршень: усе повернулось пізніше")
check("…it is journalled, saved, and the overview is refreshed", any("повернулось" in str(a) for a in x.journal) and read_runs(x.tmp)[-1]["state"] == "done" and ops.facade_.rechecks == ["watchdog", "watchdog"])
t7 = learned(x.tmp)["core"]["sensor.s7"][0]
check("…and the time is learned from the follow-up too", 400 <= t7 <= 500)
ALL.append(r)
# 3. наступний перезапуск на тій самій теці: тепер цим сутностям дають їхній звичний час
notes = []
ops2, ha2, x2 = make(tmp=x.tmp, on_sleep=lambda op: notes.append(settle_note(op.runs[-1])) if op.runs and op.runs[-1]["state"] == "running" else None); ha2.late = {7: 420, 8: 420}
r = run(ops2, ops2.plan_restart("core"))
check("next restart: the learned time is given before anything is reported", r["state"] == "done" and r["report"]["worse"] == 0
      and any(n.startswith("Чекаю на сутності, що ще не повернулись: 2 (зазвичай їм треба до") for n in notes))
check("…times are kept per entity, the last few", len(learned(x.tmp)["core"]["sensor.s7"]) == 2)
check("english: the waiting notes are translated", notes and not any("\u0400" <= ch <= "\u04ff" for n in set(notes) for ch in i18n.tr(n, "en")))
ALL.append(r)
# 4. зламалось насправді: вивчений час не росте, прогін лишається з погіршенням, стеження закінчується саме
ops3, ha3, x3 = make(tmp=x.tmp, follow_sec=600); ha3.late = {7: 10 ** 6}
r = run(ops3, ops3.plan_restart("core")); t_end = ha3.t
check("really broken: warn after the learned allowance, capped by the longest wait", r["state"] == "warn" and r["report"]["newly_unavailable"] == ["sensor.s7"] and "не повернулись за 10 хв" in settle_note(r))
ops3._follow(r)
check("…the follow-up gives up after its time, the report stays and the note stops promising", r["state"] == "warn" and r["report"]["worse"] == 1 and "follow_until" not in r and 600 <= ha3.t - t_end <= 700
      and settle_note(r).endswith("— і пізніше теж"))
check("…the miss is remembered next to the good times", learned(x.tmp)["core"]["sensor.s7"][-1] == 601 and len(learned(x.tmp)["core"]["sensor.s7"]) == 3)
ALL.append(r)
# 4а. двічі поспіль не повернулась: прогін на неї більше не чекає, а одразу каже про неї у звіті
ops3b, ha3b, x3b = make(tmp=x.tmp); ha3b.late = {7: 10 ** 6}; r = run(ops3b, ops3b.plan_restart("core")); t_b = ha3b.t
ops3c, ha3c, x3c = make(tmp=x.tmp); ha3c.late = {7: 10 ** 6}; t_c0 = ha3c.t; r = run(ops3c, ops3c.plan_restart("core"))
check("an entity that keeps missing its time is no longer waited for", r["state"] == "warn" and r["report"]["newly_unavailable"] == ["sensor.s7"] and ha3c.t - t_c0 < 200)
# один невдалий раз після вдалих нічого не вимикає: наступного разу її чекають, як завжди
ops3e, ha3e, x3e = make(); ops3e._learn("core", {"sensor.s7": 300}); ops3e._learn("core", {}, missed=["sensor.s7"])
check("one miss after a good time does not switch the waiting off", ops3e._typical("core", "sensor.s7") == 300 and ops3e._allow("core", {"sensor.s7"}, 180) == (480, True))
ops3e._learn("core", {}, missed=["sensor.s7"])
check("…two in a row do", ops3e._typical("core", "sensor.s7") > 600 and ops3e._allow("core", {"sensor.s7"}, 180)[0] == 0)
# …а якщо повернулась під час стеження, справжній час замінює пропуск
ops3d, ha3d, x3d = make(); ha3d.late = {7: 420}; r = run(ops3d, ops3d.plan_restart("core"))
miss = learned(x3d.tmp)["core"]["sensor.s7"]; ops3d._follow(r)
check("a miss is replaced by the real time once the follow-up sees the entity back", miss == [601] and len(learned(x3d.tmp)["core"]["sensor.s7"]) == 1 and 400 <= learned(x3d.tmp)["core"]["sensor.s7"][0] <= 500)
# 4б. HA перезапустили не з Mozok, і він ще запускається: сутностей просто немає — це не «повернулись»
ops8, ha8, x8 = make(follow_sec=600); ha8.late = {7: 10 ** 6, 8: 10 ** 6}; r = run(ops8, ops8.plan_restart("core"))
ha8.late = {}; ha8.core_state = "NOT_RUNNING"; ops8._follow(r)      # сутності вже відповідають, але HA ще каже «запускаюсь»
check("while Home Assistant is still starting the report is not touched, even if the entities answer", r["state"] == "warn" and r["report"]["worse"] == 2 and learned(x8.tmp)["core"]["sensor.s7"] == [601])
r["follow_until"] = ha8.t + 600; ha8.core_state = "RUNNING"; ha8.gone = {7, 8}; ops8._follow(r)
check("…nor does a removed or disabled entity in a running one", r["state"] == "warn" and r["report"]["newly_unavailable"] == ["sensor.s7", "sensor.s8"])
# 4в. поки інший прогін щось перезапускає, звіт не чіпають
ops9, ha9, x9 = make(follow_sec=300); ha9.late = {7: 250}; r = run(ops9, ops9.plan_restart("core"))
other = {"id": "op_other", "state": "running", "steps": [], "kind": "addon"}; ops9.runs.append(other); ops9._follow(r)
check("while another run is running the report is left alone", r["state"] == "warn" and r["report"]["worse"] == 1)
ops9.runs.remove(other)
with ops9._lock: ops9._save()
# 4в2. потік стеження справді запускається — і після прогону, і коли ядро стартує посеред стеження (AH-294)
def wait_(cond):
    for _ in range(200):
        if cond(): return True
        time.sleep(0.02)
    return False
opsT, haT, xT = make(follow=True, follow_sec=3600); haT.late = {7: 700}; r = run(opsT, opsT.plan_restart("core"))
check("a run that ends with something missing starts its own follow-up", wait_(lambda: r["state"] == "done" and "follow_until" not in r) and r["report"]["worse"] == 0)
opsU, haU, xU = make(follow_sec=3600); haU.late = {7: 700}; run(opsU, opsU.plan_restart("core")); read_runs(xU.tmp); done_(opsU)
opsV, haV, xV = make(ha=haU, tmp=xU.tmp, follow=True, follow_sec=3600)
check("a core started in the middle of a follow-up takes it up again", wait_(lambda: opsV.runs[-1]["state"] == "done" and "follow_until" not in opsV.runs[-1]))
# 4г. ядро не працювало довше, ніж тривало стеження: позначка не висить вічно
saved = json.loads((x9.tmp / "runs.json").read_text(encoding="utf-8")); saved[-1]["follow_until"] = ha9.t - 5
(x9.tmp / "runs.json").write_text(json.dumps(saved), encoding="utf-8")
ops9b, ha9b, x9b = make(ha=ha9, tmp=x9.tmp)
check("a follow-up that ran out while the core was down leaves no stale mark", "follow_until" not in ops9b.runs[-1] and "follow_until" not in read_runs(x9.tmp)[-1] and ops9b.runs[-1]["state"] == "warn")
# 4ґ. перезапуск ядра посеред стабілізації не обнуляє відлік
ops10, ha10, x10 = make(); rr = {"back_at": 0.0, "steps": [{"id": "settle", "state": "running", "note": "", "at": 0}], "state": "running"}
ha10.t = 100.0; ha10.down_until = 0.0; ha10.late = {7: 150}
ops10._settle(rr, "core", {"unavailable": [f"sensor.s{i}" for i in range(5)]})
check("resuming mid-settle keeps the clock: the time is counted from when Home Assistant came back", 150 <= learned(x10.tmp)["core"]["sensor.s7"][0] <= 190)
# 5. стеження не чіпає звіт, поки інший прогін щось перезапускає, і не дописує нового лиха
ops4, ha4, x4 = make(follow_sec=300); ha4.late = {7: 250}
r = run(ops4, ops4.plan_restart("core"))
ha4.unavail = 0; ha4.late = {7: 10 ** 6, 15: 10 ** 6}; ha4.down_until = ha4.t
ops4._follow(r)
check("a later failure of something else is not added to this run", r["state"] == "warn" and r["report"]["newly_unavailable"] == ["sensor.s7"])
# shrink: лише зменшує
rep0 = {"worse": 4, "newly_unavailable": ["a", "b"], "entries": [{"name": "mqtt: M", "was": "loaded", "now": "setup_retry"}], "automations": [{"name": "automation.x", "was": "on", "now": "unavailable"}], "addons": []}
sh = o.shrink(rep0, {"unavailable": ["b", "zzz"], "entries": {"e": {"name": "mqtt: M", "state": "loaded"}}, "automations": {"automation.x": "unavailable"}, "addons": {}})
check("shrink: what came back leaves the report, nothing new enters it", sh["newly_unavailable"] == ["b"] and sh["entries"] == [] and len(sh["automations"]) == 1 and sh["worse"] == 2 and sh["recovered"] == 2)
twins = {"entries": {"a": {"name": "esphome: Node", "state": "loaded"}, "b": {"name": "esphome: Node", "state": "setup_retry"}}}
check("shrink: a twin with the same name does not clear the failed one", len(o.shrink({"worse": 1, "entries": [{"id": "b", "name": "esphome: Node", "was": "loaded", "now": "setup_retry"}]}, twins)["entries"]) == 1
      and len(o.shrink({"worse": 1, "entries": [{"name": "esphome: Node", "was": "loaded", "now": "setup_retry"}]}, twins)["entries"]) == 1
      and o.shrink({"worse": 1, "entries": [{"id": "a", "name": "esphome: Node", "was": "loaded", "now": "setup_retry"}]}, twins)["entries"] == [])
check("shrink: with the live view an entity must exist and answer to count as back", o.shrink({"worse": 2, "newly_unavailable": ["a", "b"]}, {"unavailable": [], "good": ["a"]})["newly_unavailable"] == ["b"])
check("shrink: counts add up over several passes", o.shrink(sh, {"unavailable": [], "automations": {"automation.x": "on"}})["recovered"] == 4)
# 6. «тихе вікно» для огляду
seen = []
ops5, ha5, x5 = make(on_sleep=lambda op: seen.append((op.ha.t, op.settling()))); ha5.late = {7: 100}
check("no run: no quiet window", ops5.settling() is None)
r = run(ops5, ops5.plan_restart("core"))
held = [h for _, h in seen if h]
check("while Home Assistant restarts and settles the overview is told to hold", held and all(h["title"] == "Home Assistant перезапускається" and h["kind"] == "core" for h in held)
      and any(h["detail"].startswith("Чекаю на сутності") for h in held) and ops5.settling() is None)
seen.clear(); ops6, ha6, x6 = make(on_sleep=lambda op: seen.append((op.ha.t, op.settling()))); ha6.down_for = 25 * 60
r = run(ops6, ops6.plan_restart("core"))
check("the hold never outlasts the quiet window of the run: after it the overview speaks plainly", any(h for t_, h in seen if t_ < 19 * 60) and not any(h for t_, h in seen if t_ > 21 * 60) and any(t_ > 21 * 60 for t_, _ in seen))
seen.clear(); ops7, ha7, x7 = make(on_sleep=lambda op: seen.append((op.ha.t, op.settling())))
post7 = ha7.post
def post_addon(path, body=None, timeout=30):
    out = post7(path, body, timeout)
    if "addon" in path: ha7.down_until = ha7.t; ha7.late = {7: 45}      # його сутності зникають на хвилину
    return out
ha7.post = post_addon
r = run(ops7, ops7.plan_restart("addon", "z2m"))
seen_addon = [h for _, h in seen if h]; seen.clear()
ops7b, ha7b, x7b = make(on_sleep=lambda op: seen.append((op.ha.t, op.settling()))); r = run(ops7b, ops7b.plan_restart("entry", "e1"))
check("reloading one integration does not hush the overview", r["state"] in ("done", "warn") and not any(h for _, h in seen))
seen[:] = [(0, h) for h in seen_addon]
check("an add-on restart holds too, under its own name", r["state"] == "done" and any(h and h["title"] == "Триває обслуговування Home Assistant" for _, h in seen))
for h in held[:1] + [h for _, h in seen if h][:1]:
    check("english: hold " + h["title"][:20], not any("\u0400" <= ch <= "\u04ff" for ch in i18n.tr(h["title"], "en") + i18n.tr(h["detail"], "en")))

# ---- Home Assistant перезапустили не з Mozok (AH-291, AH-292) ----
def outage(ha, ops, down_for, late=None):
    """HA зникає на down_for секунд і повертається перезапущеним; спостерігач опитує його раз на пів хвилини."""
    ha.down_until = ha.t + down_for; ha.boot = ha.t + down_for - 5; ha.late = late or {}
    for _ in range(int(down_for // 30) + 2):
        ops._watch_step(); ha.t += 30
ops, ha, x = make()
ops._watch_step(); ha.t += 30; ops._watch_step()
check("watching: a healthy Home Assistant starts nothing", ops.runs == [] and ops._w_base is not None)
outage(ha, ops, 70, late={7: 100})
r = ops.runs[-1] if ops.runs else {}
check("a restart made outside Mozok becomes a run of its own", r.get("external") and r["state"] == "done" and r["title"] == o.EXTERNAL_TITLE and r["by"] == "Home Assistant"
      and steps(r) == [(s, "done") for s in ("act", "wait", "settle", "compare")] and r["report"]["worse"] == 0)
check("…notifications get the same quiet window as after our own restart", x.quiet == [20])
check("…the entity that needed time was waited for and its time learned", 90 <= learned(x.tmp)["core"]["sensor.s7"][0] <= 140)
check("…it is journalled and the «before» snapshot is kept", any("не з Mozok" in str(a) for a in x.journal) and (x.tmp / f"{r['id']}-before.json").is_file())
ALL.append(r)
# довго стартує: звіт із погіршенням і стеження, як після власного перезапуску
ops, ha, x = make(); ops._watch_step(); ha.t += 30
outage(ha, ops, 70, late={7: 500})
r = ops.runs[-1]
check("outside restart with a slow integration: warn and a follow-up, then it heals", r["state"] == "warn" and r["report"]["newly_unavailable"] == ["sensor.s7"] and "follow_until" in r
      and (ops._follow(r), r["state"])[1] == "done")
# тихе вікно огляду діє й тут
seen.clear(); ops, ha, x = make(on_sleep=lambda op: seen.append((op.ha.t, op.settling()))); ops._watch_step(); ha.t += 30
outage(ha, ops, 70, late={7: 100})
check("…the overview holds during it too", any(h and h["title"] == "Home Assistant перезапускається" for _, h in seen) and ops.settling() is None)
# мережа блимнула, HA не перезапускався: нічого не починаємо
ops, ha, x = make(); ops._watch_step(); ha.t += 30
ha.down_until = ha.t + 40
for _ in range(4): ops._watch_step(); ha.t += 30
check("a network blip without a restart starts nothing", ops.runs == [] and x.quiet == [])
# HA ще запускається (API відповідає, але стан не RUNNING): чекаємо, а не рахуємо
ops, ha, x = make(); ops._watch_step(); ha.t += 30
ha.boot = ha.t + 5; ha.core_state = "NOT_RUNNING"; ops._watch_step(); ha.t += 30; ops._watch_step(); ha.t += 30
check("while Home Assistant says it is still starting nothing is judged", ops.runs == [])
ha.core_state = "RUNNING"; ops._watch_step()
check("…and once it is running the run starts", len(ops.runs) == 1 and ops.runs[0]["external"])
check("…and such a run can be resumed after a core restart like any other", o.HaOps._resume_point(dict(ops.runs[0], steps=[dict(s_, state="pending") if s_["id"] in ("settle", "compare") else s_ for s_ in ops.runs[0]["steps"]])) == "settle")
# одразу після нашого власного прогону, і без знімка «як було» (ядро щойно стартувало) — не чужий перезапуск
ops, ha, x = make(); r0 = run(ops, ops.plan_restart("core")); n0 = len(ops.runs)
ops._watch_step(); ha.t += 30; outage(ha, ops, 40)
check("an outage right after our own run is not an outside restart", len(ops.runs) == n0)
ops, ha, x = make(); outage(ha, ops, 70)
check("no «before» picture yet (the core has just started): nothing to compare, no run", ops.runs == [])
# наш прогін триває: спостерігач мовчить
ops, ha, x = make(); ops._watch_step(); ops.runs.append({"id": "op_x", "state": "running", "steps": [], "kind": "core"})
outage(ha, ops, 70)
check("while our own run is running the watcher stays out of it", len(ops.runs) == 1 and ops._w_base is None)
# довга перерва (збій живлення, холодний старт): звіт і стеження є, але огляд нічого не ховає, сповіщення не приглушено, часи не вчаться
seen.clear(); ops, ha, x = make(on_sleep=lambda op: seen.append((op.ha.t, op.settling()))); ops._watch_step(); ha.t += 30
outage(ha, ops, 1500, late={7: 100})
r = ops.runs[-1] if ops.runs else {}
check("a long outage is not an ordinary restart: a run with a report, but no hush and no hold", r.get("title") == o.OUTAGE_TITLE and r["state"] == "done" and x.quiet == [] and not any(h for _, h in seen))
check("…and nothing is learned from it", not (x.tmp / "recovery.json").exists())
ALL.append(r)
# комп'ютер спав: що було з HA за цей час, не бачили — давній перезапуск не стає щойним
ops, ha, x = make(); ops._watch_step(); ha.t += 30; ops._watch_step()
ha.t += 4 * 3600; ha.boot = ha.t - 3600; ha.down_until = ha.t + 20; ops._watch_step(); ha.t += 30; ops._watch_step(); ha.t += 30; ops._watch_step()
check("after the computer slept an old restart is not taken for a fresh one", ops.runs == [])
# HA знову зник посеред перевірки: «невідомо» людською мовою, а не «збій»
ops, ha, x = make(); ops._watch_step(); ha.t += 30
real_get = ha.get
def flaky(path, timeout=30):
    if ops.runs and ops.runs[-1]["state"] == "running" and path == "/api/config/config_entries/entry": raise ConnectionError("gone again")
    return real_get(path, timeout)
ha.down_until = ha.t + 70; ha.boot = ha.t + 65; ops._watch_step(); ha.t += 30; ops._watch_step(); ha.t += 30; ops._watch_step(); ha.t += 30; ha.get = flaky; ops._watch_step()
r = ops.runs[-1] if ops.runs else {}
check("Home Assistant vanishing again mid-check ends as «unknown» in plain words", r.get("state") == "unknown" and r["result"] == o.EXTERNAL_LOST and "ConnectionError" not in json.dumps(r))
ALL.append(r)
# збій у самому Mozok посеред перевірки чужого перезапуску — не «HA зник»
ops, ha, x = make(); ops._watch_step(); ha.t += 30
def broken(*a, **k): raise ValueError("bad report")
ha.down_until = ha.t + 70; ha.boot = ha.t + 65; ops._watch_step(); ha.t += 30; ops._watch_step(); ha.t += 30; ops._watch_step(); ha.t += 30; ops._settle = broken; ops._watch_step()
r = ops.runs[-1] if ops.runs else {}
check("a fault of our own in the middle of that check is not reported as Home Assistant vanishing", r.get("state") == "unknown" and "bad report" in r["result"] and r["result"] != o.EXTERNAL_LOST)
check("…and the watcher does not take the minutes it spent there for the computer sleeping", ops._w_last == ha.t)
ALL.append(r)
# довше вікно тиші, яке поставив власник, не вкорочуємо
ops, ha, x = make(); ops._quiet_left = lambda: 7200.0; r = run(ops, ops.plan_restart("core"))
check("a longer quiet window that is already in force is never shortened", r["state"] == "done" and x.quiet == [])
# дія тривала довго (оновлення з копією): вікно тиші починається заново, щоб вистачило на стабілізацію
ops, ha, x = make(); act0 = ops._act
def slow_act(plan): ha.t += 900; return act0(plan)
ops._act = slow_act; r = run(ops, ops.plan_restart("core"))
check("after a long action the quiet window is started afresh", r["state"] == "done" and x.quiet == [20, 20])
# дія швидка, а чекати довелось довго (перезавантаження машини): вікно починається заново вже після очікування
ops, ha, x = make(); wait0 = ops._wait
def slow_wait(*a, **k): note = wait0(*a, **k); ha.t += 1500; return note
ops._wait = slow_wait; r = run(ops, ops.plan_restart("core"))
q = next(s for s in r["steps"] if s["id"] == "quiet")
check("after a long wait the quiet window is started afresh too, counted from the comeback", r["state"] == "done" and x.quiet == [20, 20] and q["at"] - r["started"] >= 1500)
ops, ha, x = make(); r = run(ops, ops.plan_restart("core"))
check("…and after a quick one it is not", x.quiet == [20])

for r_ in ALL:
    en = i18n.localize(o.HaOps._public(r_), "en")
    for k in ("title", "target", "result"):
        if cyr(en[k]): left.add(en[k])
    for s_ in en["steps"]:
        for k in ("title", "note"):
            if cyr(s_[k]): left.add(s_[k])
if left: print("не перекладено:", *sorted(left), sep="\n  ")
check(f"english: every text of {len(ALL)} runs is translated", len(ALL) > 25 and not left)
check("english: Ukrainian stays as it was", i18n.localize(o.HaOps._public(ALL[0]), "uk") == o.HaOps._public(ALL[0]))
ops, ha, x = make()
plans = [ops.plan_update("update.zigbee2mqtt_update"), ops.plan_restart("core"), ops.plan_restart("host"), ops.plan_restart("pc"), ops.plan_restart("addon", "z2m"), ops.plan_restart("entry", "e1")]
en = i18n.localize(plans, "en")
check("english: plans (dialog title and target)", not any(cyr(p_["title"]) or cyr(p_["target"]) for p_ in en) and en[0]["title"] == "Update Zigbee2MQTT" and en[2]["target"] == "the Home Assistant host")
for fn, a_ in ((ops.plan_update, ("update.lock_firmware",)), (ops.plan_update, ("update.fresh",)), (ops.plan_update, ("update.nope",)), (ops.plan_restart, ("addon", "x")), (ops.plan_restart, ("entry", "x")), (ops.plan_restart, ("boom",))):
    try: fn(*a_)
    except o.OpsError as e: check("english: refusal " + str(e)[:30], not cyr(i18n.tr(str(e), "en")))
for text in (o.INTERRUPTED_NOT_SENT, o.INTERRUPTED_UNKNOWN, o.INTERRUPTED_PC, "Вікно тиші не ввімкнулось: boom", "Завдання планового перезапуску не стартувало: boom", "Не дочекався: додаток запущено (понад 5 хв).",
             "Недоступних сутностей: ? (було 5) — далі не чекаю", "Варто глянути: 3", "Розпочато: Перезапустити додаток — Zigbee2MQTT", "щотижня, нд о 05:30",
             "Home Assistant відповів 500: AppManager.update blocked", "Конфігурація з помилками, перезапуск скасовано: bad\nyaml"):
    check("english: " + text[:40], not cyr(i18n.tr(text, "en")))

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
