"""AH-251: одразу після старту ядра те, що ще не піднялось, — «запускається», а не проблема."""
import logging, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import jobs as j, state as st, i18n

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
(tmp / "jobs.yaml").write_text("jobs:\n  - {id: svc, title: Служба, kind: native, category: service, service: true, command: [python, x.py], risk: confirm}\n", encoding="utf-8")
clock = [1000.0]
reg = j.JobRegistry(logging.getLogger("t"), tmp / "jobs.yaml", state=tmp / "s.json", logs=tmp / "logs", now=lambda: clock[0])
sv = {"running": False, "crashes": 0, "starts": 0, "note": "", "started": None}
reg.services = types.SimpleNamespace(status=lambda sid: dict(sv))
row = lambda: reg.list()[0]
r = row(); check("service not up yet right after start: starting, not a failure", r["state"] == "unknown" and r["result"] == "запускається" and r["starting"])
sv["crashes"] = 1; r = row(); check("a service that already crashed is a failure even during the grace", r["state"] == "warn" and not r["starting"])
sv["crashes"] = 0; sv["note"] = "не стартує"; check("a service with an error note is a failure", row()["state"] == "warn")
sv["note"] = ""; sv["running"] = True; r = row(); check("running service is fine", r["state"] == "ok" and not r["starting"])
sv["running"] = False
check("a warming service is not a failed job on the overview", [i["id"] for i in st.job_items(reg)] == ["jobs:ok"])
reg.set_paused("svc", True); r = row(); check("paused during the grace: paused, not starting", r["state"] == "unknown" and r["result"] == "" and not r["starting"])
reg.set_paused("svc", False)
full = reg.services; reg.services = types.SimpleNamespace(status=lambda sid: None)
check("supervisor knows nothing yet: starting", row()["result"] == "запускається")
reg.services = None; check("no supervisor attached yet: starting", row()["result"] == "запускається")
reg.services = full
clock[0] += j.STARTUP_GRACE + 1; r = row()
check("after the grace a service that is still down is a failure", r["state"] == "warn" and r["result"] == "не запущено" and not r["starting"])
check("...and a failed job on the overview", [i["id"] for i in st.job_items(reg)] == ["job:svc"])
reg.services.restart = lambda sid: None
reg.run_now("svc"); r = row(); check("just restarted by hand: starting for a moment", r["state"] == "unknown" and r["starting"])
sv["crashes"] = 3; check("a restart counts even when it crashed before", row()["starting"])
sv["note"] = "не стартує"; check("...but a start error shows at once", row()["state"] == "warn")
sv["note"] = ""; sv["crashes"] = 0; clock[0] += j.KICK_GRACE + 1; check("the moment passes: still down is a failure", row()["state"] == "warn")
reg.set_paused("svc", True); reg.set_paused("svc", False); check("taken off pause: starting for a moment", row()["starting"])
clock[0] += j.KICK_GRACE + 1


class Checks:
    def owner(self, key): return None
class Fac:
    checks = Checks(); jobs = None; uptime = 10; tel = {}
    def status(self): return {"engines": {}, "uptime_sec": self.uptime}
    def telemetry(self): return self.tel
    def mute_until(self): return None
st.check_items = lambda checks, results, problems: {}
f = Fac()
def item(iid):
    return next((i for g in st.build(f)["groups"] for i in g["items"] if i["id"] == iid), None)

f.tel = {"watchdog": {"ha_reachable": True}, "jarvis_supervisor": {}, "collector": {"live": False}}
a, c = item("agents:jarvis"), item("collector:stream")
check("Jarvis before the first check: starting", a["state"] == "unknown" and a["title"] == "Jarvis запускається")
f.tel["jarvis_supervisor"] = {"jarvis_alive": False, "launching": True, "heartbeat_age_min": 400}
a = item("agents:jarvis")
check("Jarvis the supervisor has just launched: starting, no stale age", a["state"] == "unknown" and a["title"] == "Jarvis запускається" and not a["detail"])
check("collector right after start: starting", c["state"] == "unknown" and c["title"] == "Колектор запускається")
# ---- Home Assistant чекає на перезапуск після оновлень (AH-267) ----
check("no updates module, nothing waits: no item", item("ha:restart") is None)
f.updates = types.SimpleNamespace(restart_wanted=lambda: [{"name": n, "since": None} for n in f.wants])
f.wants = ["Adaptive Lighting", "LocalThings"]
r = item("ha:restart")
check("Home Assistant waits for a restart: a warning that names what for", r["state"] == "warn" and r["title"] == "Home Assistant чекає на перезапуск"
      and r["detail"] == "після оновлення: Adaptive Lighting, LocalThings")
check("…it reaches the inbox", any(i["id"] == "alert:ha:restart" for i in st.build(f)["inbox"]))
check("…in English too", i18n.tr(r["title"], "en") == "Home Assistant is waiting for a restart" and i18n.tr(r["detail"], "en") == "after updating: Adaptive Lighting, LocalThings")
f.wants = ["A", "B", "C", "D", "E", "F"]
r = item("ha:restart")
check("a long list is cut", r["detail"] == "після оновлення: A, B, C, D і ще 2" and i18n.tr(r["detail"], "en") == "after updating: A, B, C, D and 2 more")
f.tel["watchdog"]["ha_reachable"] = False
check("while Home Assistant is unreachable the item is not shown", item("ha:restart") is None)
f.tel["watchdog"]["ha_reachable"] = True
def boom(): raise RuntimeError("x")
f.updates = types.SimpleNamespace(restart_wanted=boom)
check("a failing updates module does not break the overview", item("ha:restart") is None and item("ha:reachable") is not None)
del f.updates
b = st.build(f); check("nothing counted as a problem, nothing in the inbox", b["problems"] == 0 and not [i for i in b["inbox"] if i["kind"] == "alert"])
f.uptime = j.STARTUP_GRACE + 5
check("launching is the supervisor's word, not the clock's: still starting after the grace", item("agents:jarvis")["state"] == "unknown")
f.tel["jarvis_supervisor"]["launching"] = False
a, c = item("agents:jarvis"), item("collector:stream")
check("after that both are problems, with the age of the last action", a["state"] == "warn" and a["title"] == "Jarvis не запущений" and "400" in a["detail"] and c["state"] == "warn")
f.uptime = 10; check("Jarvis checked and found down is a problem even during the grace", item("agents:jarvis")["state"] == "warn")
f.tel["jarvis_supervisor"]["paused"] = True
a = item("agents:jarvis"); check("Jarvis stopped on purpose: paused, not starting and not a problem", a["state"] == "unknown" and a["title"] == "Jarvis на паузі")
f.tel["jarvis_supervisor"]["paused"] = False
f.uptime = None; check("unknown uptime gives no grace", item("collector:stream")["state"] == "warn")
f.uptime = 10; f.tel["jarvis_supervisor"]["jarvis_alive"] = True; f.tel["collector"]["live"] = True
check("what is up is green during the grace", item("agents:jarvis")["state"] == "ok" and item("collector:stream")["state"] == "ok")
f.tel["collector"] = {"live": False, "paused": True}; check("paused collector stays paused", item("collector:stream")["title"] == "Колектор на паузі")
f.tel = {"watchdog": {"ha_reachable": True}, "assistant": {"configured": True, "name": "Помічник", "alive": False}}
check("named assistant right after start: starting", item("agents:jarvis")["title"] == "Помічник запускається" and item("agents:jarvis")["state"] == "unknown")
f.tel["assistant"]["error"] = "немає CLI"; check("assistant with an error is a problem at once", item("agents:jarvis")["state"] == "warn")
f.tel["assistant"] = {"configured": True, "name": "Помічник", "alive": False, "paused": True}
check("paused assistant is neither starting nor a problem", item("agents:jarvis")["state"] == "ok" and "запускається" not in item("agents:jarvis")["title"])

# двигун нагляду: «запускається» лише на першій перевірці без сесії, далі — правда
from aihome_cc.engines import jarvis_engine as je
class JS:
    pids = []; KILL = types.SimpleNamespace(exists=lambda: False)
    def main(self): pass
    def session_pids(self): return list(self.pids)
    def hb_age(self): return None
je.RECHECK_SEC = 0.05
eng = je.JarvisSupervisorEngine.__new__(je.JarvisSupervisorEngine)
js = JS(); eng._launching = False; asked = []; eng.request_run = lambda: asked.append(1); eng._load = lambda: js
import time as _t
t1 = eng.tick(); _t.sleep(0.3); t2 = eng.tick()
check("engine: no session → launching once, with an early re-check; then the truth", t1["launching"] and not t1["jarvis_alive"] and asked == [1] and not t2["launching"])
JS.pids = [1]; t3 = eng.tick(); JS.pids = []; t4 = eng.tick()
check("engine: alive is alive; a later drop gets its own moment", t3["jarvis_alive"] and not t3["launching"] and t4["launching"])
JS.KILL = types.SimpleNamespace(exists=lambda: True); eng._launching = False; t5 = eng.tick()
check("engine: the pause file means paused, not launching", t5["paused"] and not t5["launching"])
check("English wording of the pause", i18n.localize({"title": "Jarvis на паузі", "detail": "файл аварійної паузи на місці"}, "en") == {"title": "Jarvis is paused", "detail": "the emergency pause file is in place"})
loc = lambda s: i18n.localize({"title": s}, "en")["title"]
check("English wording", loc("Jarvis запускається") == "Jarvis is starting" and loc("Помічник запускається") == "Помічник is starting" and i18n.localize({"result": "запускається"}, "en")["result"] == "starting")

# ---- AH-273: бейджі розділів ----
def it(iid, state, paused=False): return {"id": iid, "title": "t", "state": state, "detail": "", "paused": paused}
G = [{"id": "ha", "items": [it("ha:reachable", "crit"), it("ha:x", "ok")]},
     {"id": "backups", "items": [it("backup:a", "warn"), it("backup:b", "warn", paused=True), it("backup:c", "ok")]},
     {"id": "jobs", "items": [it("job:x", "warn"), it("errand:y", "crit")]},
     {"id": "network", "items": [it("lan:ok", "ok")]},
     {"id": "core", "items": [it("plugin:p", "warn"), it("engine:e", "unknown")]}]
BOX = [{"id": "a", "kind": "approval"}, {"id": "b", "kind": "ask"}, {"id": "c", "kind": "done"}, {"id": "d", "kind": "alert"}]
class Ups:
    n = 2
    warm = None
    def waiting(self, warm=True): Ups.warm = warm; return self.n
class Prot:
    rows = []
    def known_problems(self): return self.rows
fb = types.SimpleNamespace(updates=Ups(), protect=Prot())
b = st.badges(fb, G, BOX)
check("badges: the overview counts every live problem and takes the worst colour", b["overview"] == {"n": 5, "level": "crit"})
check("badges: a section gets its own group's problems; paused and healthy rows do not count", b["backups"] == {"n": 1, "level": "warn"} and b["jobs"] == {"n": 1, "level": "warn"})
check("badges: a section with nothing to see is simply absent", "network" not in b and "data" not in b and "journal" not in b)
check("badges: the inbox is amber while something waits for the owner", b["inbox"] == {"n": 3, "level": "warn"})
check("badges: a failed errand and a permission prompt in a conversation show on Agents; an approval is answered in the Inbox", b["agents"] == {"n": 2, "level": "crit"}
      and st.badges(fb, [], [{"id": "a", "kind": "approval"}]).keys() == {"inbox", "updates"})
check("badges: a turn stopped by the spending limit waits for a decision", st.badges(fb, [], [{"id": "c", "kind": "done", "budget": {"limit": 1}}])["inbox"]["level"] == "warn")
check("badges: the list of updates is refreshed in the background only while Home Assistant answers", Ups.warm is True
      and st.badges(fb, [], [], (), False)["updates"]["n"] == 2 and Ups.warm is False)
check("badges: a finished turn alone is just news", st.badges(fb, [], [{"id": "c", "kind": "done"}])["inbox"] == {"n": 1, "level": "info"}
      and "agents" not in st.badges(fb, [], [{"id": "c", "kind": "done"}]))
check("badges: a failed turn asks for attention", st.badges(fb, [], [{"id": "c", "kind": "failed"}])["inbox"]["level"] == "warn")
check("badges: pending updates", b["updates"] == {"n": 2, "level": "warn"})
check("badges: Home Assistant waiting for a restart counts as one more", st.badges(fb, [], [], [{"name": "x"}, {"name": "y"}])["updates"] == {"n": 3, "level": "warn"})
check("badges: a broken plugin shows on Settings", b["settings"] == {"n": 1, "level": "warn"})
Prot.rows = [("protect:list", ""), ("protect:new", "")]
check("badges: a tampered protected list is the red one on Settings", st.badges(fb, [], [])["settings"] == {"n": 2, "level": "crit"})
fb.checks = types.SimpleNamespace(enabled=lambda cid: False)
check("badges: a paused protect check keeps its badge quiet too", "settings" not in st.badges(fb, [], []))
del fb.checks
Prot.rows = []; Ups.n = None
check("badges: updates not read yet: no badge, not a zero", "updates" not in st.badges(fb, [], []))
def boom(): raise RuntimeError("x")
fb.updates.waiting = lambda warm=True: boom(); fb.protect.known_problems = boom
check("badges: a failing source never breaks the overview", st.badges(fb, G, BOX)["overview"]["n"] == 5)
check("badges: a core without those parts still answers", st.badges(types.SimpleNamespace(), [], []) == {})
f.tel = {"watchdog": {"ha_reachable": False}}; f.uptime = 5000
full = st.build(f)
check("badges: part of the state every client gets", full["badges"]["overview"]["level"] == "crit" and full["badges"]["overview"]["n"] == full["problems"])
from aihome_cc import updates as up_mod
u = up_mod.Updates(logging.getLogger("t"), states=lambda: [], extra=lambda want=True: (None, None), now=lambda: 50.0)
u._tried = 50.0                                  # щойно пробували: фонове оновлення не стартує й не заважає перевірці
check("updates: nothing known yet is None", u.waiting() is None)
u._cache = (50.0, [{"available": True}, {"available": False}, {"available": True}])
check("updates: the last known count, without waiting for Home Assistant", u.waiting() == 2)

# ---- «тихе вікно»: Home Assistant саме перезапускають із Mozok (AH-290) ----
HOLD = {"kind": "core", "since": 1.0, "run": "Перезапустити — Home Assistant", "title": "Home Assistant перезапускається", "detail": "Чекаю на сутності, що ще не повернулись: 45"}
h = Fac(); h.tel = {"watchdog": {"ha_reachable": False, "problems": {"inverter_silent": "Інвертор не надсилає дані"}}, "jarvis_supervisor": {"jarvis_alive": True}, "collector": {"live": False, "last_event_age_sec": 900}}
plain = st.build(h)
check("without a run, an unreachable Home Assistant and a silent inverter are problems", plain["hold"] is None and plain["problems"] >= 2 and plain["state"] in ("warn", "crit"))
h.ops = types.SimpleNamespace(settling=lambda: HOLD)
b = st.build(h); ha_row = next(i for g in b["groups"] for i in g["items"] if i["id"] == "ha:reachable")
check("during the restart the row says so and nothing counts as a problem", b["hold"] == HOLD and ha_row["title"] == HOLD["title"] and ha_row["state"] == "unknown"
      and b["problems"] == 0 and b["state"] not in ("warn", "crit") and not [i for i in b["inbox"] if i["kind"] == "alert"])
check("…what waits says why, in both languages", any(i.get("held") and i["detail"] == st.HELD for g in b["groups"] for i in g["items"]) and i18n.tr(st.HELD, "en") != st.HELD
      and i18n.tr(HOLD["title"], "en") == "Home Assistant is restarting")
g_jobs = st._group("jobs", "Завдання", [st._item("job:x", "Завдання впало", "warn", "")])
g_ha = st._group("power", "Живлення", [st._item("p:1", "Інвертор мовчить", "crit", ""), dict(st._item("p:2", "На паузі", "warn", ""), paused=True), st._item("p:3", "Гаразд", "ok", "")])
hg = st._held(g_ha)
check("held: problems of a group that depends on Home Assistant become «waiting», paused and healthy rows stay", [i["state"] for i in hg["items"]] == ["unknown", "warn", "ok"] and hg["items"][0]["held"]
      and "jobs" in st.HOLD_FREE and "power" not in st.HOLD_FREE and st._held(st._group("x", "X", [st._item("a", "A", "ok", "")]))["items"][0].get("held") is None)
g_p = st._group("ha", "Home Assistant", [st._item("protect:list", "Список захищеного змінено не через Mozok", "crit", ""), st._item("zigbee", "Zigbee мовчить", "warn", "")])
check("held: a changed protected list is never hushed", [i["state"] for i in st._held(g_p)["items"]] == ["crit", "unknown"])
def boom_hold(): raise RuntimeError("x")
h.ops = types.SimpleNamespace(settling=boom_hold)
check("a failing quiet-window check never breaks the overview", st.build(h)["hold"] is None)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
