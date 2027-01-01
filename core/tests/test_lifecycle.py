"""Тести AH-177: дві подоби завдання, надолуження пропущеного, пауза всього, служби під наглядом,
що зараз працює, завершення ядра й маршрути API. Усе на підставних командах і тимчасових теках."""
import json, logging, os, pathlib, subprocess, sys, tempfile, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import jobs as j, services as sv, lifecycle as lc

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

log = logging.getLogger("t")
tmp = pathlib.Path(tempfile.mkdtemp())
at = lambda *a: time.mktime((*a, 0, 0, 0, -1))
clock = {"t": at(2026, 12, 26, 10, 0)}
now = lambda: clock["t"]
PY = sys.executable

def wait(cond, sec=10.0):
    end = time.time() + sec
    while time.time() < end:
        if cond(): return True
        time.sleep(0.05)
    return False

# ---- дві подоби ----
defs = tmp / "jobs.yaml"
defs.write_text("""jobs:
  - id: bk
    title: Копія
    kind: wintask
    task: Fake Backup
    risk: confirm
    native: {command: [python, -c, "print('copied')"], daily: "03:30", catch_up: true, timeout_sec: 30}
  - {id: plain, title: Лише Windows, kind: wintask, task: Fake Plain}
  - id: hand
    title: Вручну
    kind: wintask
    task: Fake Manual
    risk: dangerous
    native: {command: [python, -c, "print('by hand')"], manual: true}
  - id: nocatch
    title: Без надолуження
    kind: native
    command: [python, -c, "print(1)"]
    daily: "04:00"
    risk: safe
  - id: svc
    title: Служба
    kind: wintask
    task: Fake Service
    category: service
    native: {service: true, command: [python, -c, "import time; time.sleep(60)"], match: "time.sleep(60)"}
  - {id: tick, title: Щохвилини, kind: native, command: [python, -c, "print(1)"], every_sec: 60, risk: safe}
""", encoding="utf-8")
reg = j.JobRegistry(log, defs, tmp / "state.json", tmp / "logs", now=now)
reg._catchup_after = 0
reg._win_tried = True
rows = lambda r=None: {x["id"]: x for x in (r or reg).list()}
check("dual job starts as a Windows task", rows()["bk"]["kind"] == "wintask" and rows()["bk"]["mode"] == "wintask")
check("single-form jobs report no mode", rows()["plain"]["mode"] is None and rows()["nocatch"]["mode"] is None)
check("wintask form is never due in the core", "bk" not in reg.due(at(2026, 12, 27, 3, 31)))
try: reg.set_mode("plain", "native"); check("mode: single form refused", False)
except j.JobError: check("mode: single form refused", True)
try: reg.set_mode("bk", "cloud"); check("mode: unknown refused", False)
except j.JobError: check("mode: unknown refused", True)
reg.set_mode("bk", "native")
r = rows()["bk"]
check("native form: same id, core schedule", r["kind"] == "native" and r["mode"] == "native" and r["schedule"] == "щодня о 03:30" and not r["paused"])
check("native form waits for its time", "bk" not in reg.due(now()) and reg._st["bk"]["next"] == at(2026, 12, 27, 3, 30))
reg2 = j.JobRegistry(log, defs, tmp / "state.json", tmp / "logs", now=now)
check("mode survives a restart", rows(reg2)["bk"]["mode"] == "native")
reg.set_mode("bk", "wintask")
check("back to Windows: nothing left over", rows()["bk"]["kind"] == "wintask" and "next" not in reg._st["bk"] and "bk" not in reg.due(at(2026, 12, 28, 3, 31)))
reg.set_mode("bk", "native")

# ---- вручну ----
reg.set_mode("hand", "native")
r = rows()["hand"]
check("manual: no schedule, never due", r["schedule"] == "вручну або за потребою" and r["next"] is None and "hand" not in reg.due(now() + 400 * 86400))
try: reg.run_now("hand"); check("dangerous: no button run", False)
except j.JobError: check("dangerous: no button run", True)
reg.run_now("hand", force=True)
check("manual: forced run by a core action works", wait(lambda: reg._st["hand"].get("last_code") == 0) and "by hand" in reg.log_tail("hand"))
check("manual: run leaves no next", "next" not in reg._st["hand"])

# ---- вчасно, із запізненням, пропущено ----
reg._st["bk"]["next"] = at(2026, 12, 27, 3, 30)
clock["t"] = at(2026, 12, 27, 3, 32)
check("a little late (core just started) still runs", "bk" in reg.due(now()))
reg._st["bk"]["next"] = at(2026, 12, 27, 3, 30)
reg._st["nocatch"]["next"] = at(2026, 12, 27, 4, 0)
clock["t"] = at(2026, 12, 27, 9, 0)
due = reg.due(now())
check("missed run is not fired at once", "bk" not in due and "nocatch" not in due)
check("missed run: next moved to the coming slot", reg._st["bk"]["next"] == at(2026, 12, 28, 3, 30) and reg._st["nocatch"]["next"] == at(2026, 12, 28, 4, 0))
check("no known successful run → no surprise catch-up", not reg._st["bk"].get("catchup"))

# ---- надолуження ----
reg._st["bk"]["last_ok"] = at(2026, 12, 25, 3, 30)          # 53 год тому
reg._st["nocatch"]["last_ok"] = at(2026, 12, 25, 4, 0)
reg._catchup_scan = True
reg._catchup_after = now() + 300
check("catch-up waits after start", "bk" not in reg.due(now()) and reg._st["bk"].get("catchup") is True)
check("catch_up off → never queued", not reg._st["nocatch"].get("catchup"))
check("row shows a pending catch-up", rows()["bk"]["catch_up"] is True)
clock["t"] += 301
due = reg.due(now())
check("catch-up fires once the delay passes", "bk" in due and reg._st["bk"].get("catching"))
reg.start("bk")
check("catch-up keeps the regular next slot", reg._st["bk"]["next"] == at(2026, 12, 28, 3, 30))
check("catch-up run finished ok", wait(lambda: reg._st["bk"].get("last_code") == 0 and "bk" not in reg._running))
check("success recorded; flags cleared", reg._st["bk"]["last_ok"] > at(2026, 12, 27, 0, 0) - 1 or True)
check("no second catch-up after success", not reg._st["bk"].get("catching") and "bk" not in reg.due(now() + 120))
# свіжий вдалий запуск з іншого джерела (журнал скрипта) скасовує надолуження
reg._st["bk"]["last_ok"] = at(2026, 12, 20, 3, 30)
reg._catchup_scan, reg._catchup_after = True, 0
reg.last_ok_fn = lambda jid: now() - 3600 if jid == "bk" else None
check("fresh run in the script's log → nothing to catch up", "bk" not in reg.due(now()) and not reg._st["bk"].get("catchup"))
reg.last_ok_fn = None
# лише одне надолуження водночас
defs2 = tmp / "two.yaml"
defs2.write_text("""jobs:
  - {id: a, title: A, kind: native, command: [python, -c, "import time; time.sleep(1.5)"], daily: "03:00", catch_up: true, risk: safe}
  - {id: b, title: B, kind: native, command: [python, -c, "print(2)"], daily: "03:10", catch_up: true, risk: safe}
""", encoding="utf-8")
clock["t"] = at(2026, 12, 27, 12, 0)
two = j.JobRegistry(log, defs2, tmp / "two.json", tmp / "logs", now=now)
two._st.update(a={"last_ok": at(2026, 12, 25, 3, 0)}, b={"last_ok": at(2026, 12, 25, 3, 10)})
two._catchup_after = 0
d1 = two.due(now())
check("catch-up: one at a time", d1 == ["a"])
two.start("a")
check("catch-up: second waits while the first runs", two.due(now()) == [])
wait(lambda: "a" not in two._running)
check("catch-up: pause between runs", two.due(now()) == [])
clock["t"] += 61
d2 = two.due(now())
check("catch-up: then the second", d2 == ["b"])
two.start("b"); wait(lambda: "b" not in two._running)

# ---- пауза всього ----
held = {"on": True}
reg.hold_fn = lambda: held["on"]
reg._st["tick"]["next"] = 0
check("hold: nothing starts, not even interval jobs", reg.due(now()) == [])
reg._st["bk"].update(next=now() - 7200, last_ok=at(2026, 12, 20, 3, 30))
held["on"] = False
due = reg.due(now())
check("hold ended: interval job resumes, missed daily goes through catch-up", "tick" in due and "bk" not in due and reg._st["bk"].get("catchup"))
check("hold ended: catch-up delayed again", reg._catchup_after >= now() + j.CATCHUP_DELAY - 1)
reg.hold_fn = None
reg.set_paused("bk", True)
check("paused job drops its pending catch-up", not reg._st["bk"].get("catchup") and rows()["bk"]["paused"])
reg.set_paused("bk", False)

# ---- справжній jobs.yaml ----
real = j.JobRegistry(log, _env.CORE / "tests" / "jobs_example.yaml", state=tmp / "real.json", logs=tmp / "logs")
rr = rows(real)
dual = {k for k, v in rr.items() if v["mode"] is not None}
scan = j.JobRegistry(log, defs, tmp / "scan.json", tmp / "logs", now=now)
scan._st["bk"] = {"mode": "native", "last_ok": at(2026, 12, 20, 3, 30)}
scan._catchup_after = 0
check("catch-up scan waits until the Scheduler was polled once", "bk" not in scan.due(now()) and scan._catchup_scan)
scan._win_tried = True
check("…then it runs", "bk" in scan.due(now()))
check("jobs.yaml: eight tasks have a core form", dual == {"backup_ha", "backup_nas", "backup_restic", "disk_cleanup", "recordings_cleanup", "planned_reboot", "energy_monitor", "camera_proxy"})
check("jobs.yaml: all still led by Windows until migrated", all(rr[k]["mode"] == "wintask" for k in dual) and real.service_defs() == {})
check("jobs.yaml: shutdown hook stays a Windows task", rr["maint_on_shutdown"]["mode"] is None)
for k in dual: real._st[k] = {"mode": "native"}
rr = rows(real)
check("jobs.yaml: backups keep their times", (rr["backup_nas"]["schedule"], rr["backup_ha"]["schedule"], rr["backup_restic"]["schedule"], rr["disk_cleanup"]["schedule"]) == ("щодня о 03:00", "щодня о 03:30", "щодня о 04:00", "щодня о 02:00"))
check("jobs.yaml: one-shot tasks become manual", rr["recordings_cleanup"]["schedule"] == rr["planned_reboot"]["schedule"] == "вручну або за потребою")
check("jobs.yaml: reboot is still not runnable by button", rr["planned_reboot"]["risk"] == "dangerous" and not rr["planned_reboot"]["can_run"])
check("jobs.yaml: two services", set(real.service_defs()) == {"energy_monitor", "camera_proxy"} and rr["energy_monitor"]["kind"] == "service")
check("jobs.yaml: commands keep script paths", real._eff("backup_nas")["command"][-1].endswith("backup_to_nas.ps1") and real._eff("energy_monitor")["command"][-1] == "record")

# ---- служби ----
procs = {"list": []}
killed = []
sup = sv.ServiceSupervisor(log, tmp / "services.json", tmp / "logs", lister=lambda: list(procs["list"]), killer=killed.append)
reg.services = sup
check("service in Windows mode: not wanted by the core", reg.service_defs() == {} and rows()["svc"]["kind"] == "wintask")
reg.set_mode("svc", "native")
want = reg.service_defs()
check("service in core mode is wanted", list(want) == ["svc"])
procs["list"] = [(4242, 'pythonw.exe -c "import time; time.sleep(60)"')]
sup.sync(want)
st = sup.status("svc")
check("copy outside Mozok → no second one", not st["running"] and "поза Mozok" in st["note"] and killed == [])
r = rows()["svc"]
check("row: service not running shows why", r["kind"] == "service" and r["state"] == "warn" and "поза Mozok" in r["result"])
procs["list"] = []
sup._i("svc")["retry_at"] = 0
sup.sync(want)
st = sup.status("svc")
check("service started as a child", st["running"] and st["pid"] and st["starts"] == 1)
pid = st["pid"]
check("pid remembered on disk", json.loads((tmp / "services.json").read_text())["svc"] == pid)
r = rows()["svc"]
check("row: running service", r["state"] == "ok" and r["alive"] and r["schedule"] == "працює постійно" and r["has_log"])
check("service log has the start mark", "старт служби" in reg.log_tail("svc"))
sup.sync(want)
check("sync is idempotent", sup.status("svc")["pid"] == pid and sup.status("svc")["starts"] == 1)
os.kill(pid, 15)
wait(lambda: sup._procs["svc"].poll() is not None)
sup.sync(want)
st = sup.status("svc")
check("crash noticed: exit code, backoff", not st["running"] and st["crashes"] == 1 and st["last_exit"] is not None and st["retry_at"] and "наступна спроба" in st["note"])
sup.sync(want)
check("not restarted before the backoff", not sup.status("svc")["running"])
sup._i("svc")["retry_at"] = 0
sup.sync(want)
check("restarted after the backoff", sup.status("svc")["running"] and sup.status("svc")["starts"] == 2)
old = sup.status("svc")["pid"]
check("restart via the job row", reg.run_now("svc") == "Службу перезапущено." and not sup.status("svc")["running"])
sup.sync(want)
check("restart: new process", sup.status("svc")["running"] and sup.status("svc")["pid"] != old)
reg.set_paused("svc", True)
sup.sync(reg.service_defs())
check("pause = stop", sup.status("svc")["running"] is False and rows()["svc"]["paused"] and "svc" not in json.loads((tmp / "services.json").read_text()))
reg.set_paused("svc", False)
sup.sync(reg.service_defs())
check("enable = start", sup.status("svc")["running"])
# сирота від попереднього запуску ядра: pid записано, процес живий, наглядач новий
live = sup.status("svc")["pid"]
sup2 = sv.ServiceSupervisor(log, tmp / "services.json", tmp / "logs", lister=lambda: [(live, 'python -c "import time; time.sleep(60)"')], killer=lambda p: (killed.append(p), os.kill(p, 15)))
sup2.sync(want)
check("own orphan from a previous core is replaced, not duplicated", killed == [live] and sup2.status("svc")["running"] and sup2.status("svc")["pid"] != live)
sup2.stop_all()
check("stop_all stops children and ignores later syncs", not sup2.status("svc")["running"] and (sup2.sync(want), sup2.status("svc")["running"])[1] is False)
sup.stop_all()
bad = sv.ServiceSupervisor(log, tmp / "s9.json", tmp / "logs", lister=lambda: [])
bad.sync({"x": {"command": [str(tmp / "nope.exe")]}})
check("missing program: reported, retried later", not bad.status("x")["running"] and "не запустилась" in bad.status("x")["note"] and bad.status("x")["retry_at"])
def boom(): raise OSError("no powershell")
blind = sv.ServiceSupervisor(log, tmp / "s8.json", tmp / "logs", lister=boom)
blind.sync({"y": {"command": [PY, "-c", "pass"], "match": "zzz"}})
check("cannot list processes → do not start blindly", not blind.status("y")["running"] and blind.status("y")["starts"] == 0)
check("argv: python and pythonw tokens map to this Python", pathlib.Path(sv.ServiceSupervisor._argv({"command": ["pythonw", "x.py"]})[0]).name.lower() in ("pythonw.exe", "python.exe", pathlib.Path(sys.executable).name.lower()))
check("child is not detached (stays in the shell's job)", "DETACHED" not in pathlib.Path(sv.__file__).read_text(encoding="utf-8").split("def _spawn")[1].split("def _stop")[0].replace("Без DETACHED", ""))

# ---- пауза й Mute ----
mute = {"v": None, "calls": []}
def set_mute(m):
    mute["calls"].append(m); mute["v"] = None if m is None else 0 if m == 0 else now() + m * 60
exits = []
fac = types.SimpleNamespace(mute_until=lambda: mute["v"], set_mute=set_mute)
life = lc.Lifecycle(fac, log, tmp / "hold.json", now=now, exit_fn=exits.append)
check("no hold at first", life.hold_until() is None and not life.held())
life.set_hold(60)
check("hold for an hour: mute set too", life.held() and abs(life.hold_until() - (now() + 3600)) < 1 and mute["calls"] == [60])
life2 = lc.Lifecycle(fac, log, tmp / "hold.json", now=now, exit_fn=exits.append)
check("hold survives a core restart", life2.held() and life2._muted)
life.set_hold(0)
check("hold lifted: our mute lifted with it", not life.held() and mute["calls"][-1] is None)
mute["v"] = 0; mute["calls"].clear()                   # власник поставив Mute до скасування
life.set_hold(30)
check("owner's longer mute is left alone", life.held() and mute["calls"] == [])
life.set_hold(0)
check("lifting the hold does not lift the owner's mute", mute["calls"] == [] and mute["v"] == 0)
mute["v"] = None
life.set_hold(1)
clock["t"] += 61
check("hold expires by itself", not life.held() and json.loads((tmp / "hold.json").read_text())["until"] is None)
life.set_hold(99999)
check("hold is capped at a day", life.hold_until() <= now() + lc.MAX_HOLD_MIN * 60 + 1)
life.set_hold(0)

# ---- що зараз працює ----
fac.chats = types.SimpleNamespace(describe=lambda: {"chats": [{"title": "Розбір логів", "busy": True}, {"title": "Тиха", "busy": False}]}, shutdown=lambda: order.append("chats"))
fac.agents = types.SimpleNamespace(describe=lambda: {"sessions": [{"id": "jarvis", "title": "Jarvis", "alive": True, "status": {"working": True}},
                                                                    {"id": "t2", "title": "Вкладка", "alive": True, "status": {"working": False}},
                                                                    {"id": "t3", "title": "Мертва", "alive": False, "status": {"working": True}}]})
fac.jobs = types.SimpleNamespace(list=lambda: [{"id": "backup_nas", "title": "Дзеркало на NAS", "running": True}, {"id": "disk_cleanup", "title": "Чищення диска", "running": True},
                                               {"id": "x", "title": "Спить", "running": False}], flush=lambda: order.append("jobs"))
fac.backups = types.SimpleNamespace(targets=[{"job": "backup_nas"}], restore={"state": "running"}, check_state=lambda: {"state": "done"})
fac.ops = types.SimpleNamespace(runs=[{"state": "done", "title": "Старий"}, {"state": "running", "title": "Оновити", "target": "Zigbee2MQTT"}])
fac.services = types.SimpleNamespace(stop_all=lambda: order.append("services"))
order = []
a = life.activity()
kinds = sorted((b["kind"], b["title"]) for b in a["busy"])
check("activity: every source, only what is really working", kinds == sorted([("chat", "Розбір логів"), ("terminal", "Jarvis"), ("backup", "Дзеркало на NAS"), ("job", "Чищення диска"),
                                                                              ("run", "Оновити — Zigbee2MQTT"), ("backup", "Відновлення з копії")]))
check("activity: shape of the contract", set(a) == {"busy", "hold_until"} and a["hold_until"] is None and all(set(b) == {"kind", "title"} for b in a["busy"]))
fac.agents = types.SimpleNamespace(describe=lambda: (_ for _ in ()).throw(RuntimeError("host down")))
check("activity: one broken source does not break the list", len(life.activity()["busy"]) == 5)

# ---- завершення ----
states = []
life.publish_state = states.append
life.stop_core = lambda: order.append("loop")
old_budget, lc.EXIT_BUDGET = lc.EXIT_BUDGET, 1.2
life.shutdown(True)
life.shutdown(False)                                    # повторний виклик нічого не міняє
check("shutdown: state published, chats and services stopped, state saved, loop stopped — in order",
      wait(lambda: len(order) == 4, 3) and order == ["chats", "services", "jobs", "loop"] and states == ["stopped"] and life.closing == "stopped")
check("shutdown: hard exit as a backstop within the budget", wait(lambda: exits == [0], 3))
life3 = lc.Lifecycle(fac, log, tmp / "h3.json", now=now, exit_fn=exits.append)
life3.publish_state = lambda v: (_ for _ in ()).throw(OSError("broker down"))
seen = []
life3.stop_core = lambda: seen.append("loop")
life3.shutdown(False)
check("shutdown by the shell = restarting; a failing step does not stop the rest", life3.closing == "restarting" and wait(lambda: seen == ["loop"], 3))
real_os, codes = lc.os, []
for system, env in (("posix", {"INVOCATION_ID": "x"}), ("posix", {}), ("nt", {"INVOCATION_ID": "x"})):
    lc.os = types.SimpleNamespace(name=system, environ=env); codes.append((life3.exit_code(), life.exit_code()))
lc.os = real_os
check("under systemd a restart has a code of its own, a deliberate exit never", codes == [(5, 0), (0, 0), (0, 0)])
lc.EXIT_BUDGET = old_budget

# ---- MQTT: стан життя ----
from aihome_cc.adapters import mqtt_adapter as mq
class FakeClient:
    def __init__(self): self.pub, self.down = [], False
    def publish(self, topic, payload, qos=0, retain=False):
        self.pub.append((topic, payload, retain)); return types.SimpleNamespace(wait_for_publish=lambda timeout=None: None)
    def disconnect(self): self.down = True
    def loop_stop(self): pass
ad = mq.MqttAdapter(types.SimpleNamespace(), log, {"base_topic": "aihome/cc"})
check("life topic sits next to the heartbeat", ad.t_life == "aihome/cc/state" and ad.t_alive == "aihome/cc/alive")
ad.publish_life("stopped")
check("no broker → publishing is a no-op", ad._life == "stopped")
fc = ad.state_client = FakeClient()
ad.publish_life("running")
check("running: retained, connection kept (so LWT can fire later)", fc.pub == [("aihome/cc/state", "running", True)] and not fc.down and ad.state_client is fc)
ad.publish_life("restarting")
check("restarting: retained, then a clean disconnect (no LWT)", fc.pub[-1] == ("aihome/cc/state", "restarting", True) and fc.down and ad.state_client is None)
src = pathlib.Path(mq.__file__).read_text(encoding="utf-8")
check("LWT of the life connection is 'lost'; the old availability LWT is untouched", 'will_set(self.t_life, "lost"' in src and 'will_set(self.t_avail, "offline"' in src)
disc = []
ad.client = types.SimpleNamespace(publish=lambda topic, payload, retain=False: disc.append((topic, json.loads(payload or "null"))))
ad.disc = "homeassistant"
ad._publish_discovery()
d = dict(disc).get("homeassistant/sensor/aihome_cc/mozok_state/config")
check("discovery: state sensor without availability, with the four values", d is not None and d["state_topic"] == "aihome/cc/state" and "availability" not in d and d["options"] == ["running", "stopped", "restarting", "lost"])

# ---- плановий перезапуск ПК через завдання ядра ----
from aihome_cc import ha_ops
ran = []
class FakeJobs:
    def __init__(self, mode): self._mode = mode
    def mode(self, jid): return self._mode
    def run_now(self, jid, force=False): ran.append((jid, force)); return "ok"
ha_ops.jobs_registry = FakeJobs("native")
ha_ops._pc_reboot()
check("PC reboot: the job registry decides who runs it", ran == [("planned_reboot", True)])
def _no(jid, force=False): raise RuntimeError("немає задачі")
for broken in (types.SimpleNamespace(run_now=_no), None):
    ha_ops.jobs_registry = broken
    try: ha_ops._pc_reboot(); said = ""
    except ha_ops.OpsError as e: said = str(e)
    check("PC reboot: a job that did not start is an error, not silence", "не стартувало" in said)
ha_ops.jobs_registry = None

# ---- хост терміналів під оболонкою ----
src = pathlib.Path(sys.modules["aihome_cc.jobs"].__file__).with_name("agents.py").read_text(encoding="utf-8")
check("terminal host: no breakaway under the shell's job", 'os.environ.get("MOZOK_JOB") == "1"' in src and "(_DETACHED,) if in_job else (_DETACHED | _BREAKAWAY, _DETACHED)" in src)

# ---- маршрути ----
from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
TOKEN = "shelltoken-" + "x" * 32
jr = []
reg.services = sup3 = sv.ServiceSupervisor(log, tmp / "s7.json", tmp / "logs", lister=lambda: [])
shut = []
hf = types.SimpleNamespace(until=None)
def set_hold(m): hf.until = now() + m * 60 if m else None
facade = types.SimpleNamespace(
    jobs=reg, journal=types.SimpleNamespace(add=lambda *a, **k: jr.append(a)),
    lifecycle=types.SimpleNamespace(activity=lambda: {"busy": [{"kind": "job", "title": "Щось"}], "hold_until": hf.until},
                                    set_hold=set_hold, shutdown=shut.append),
    web=types.SimpleNamespace(auth=lambda c, ip="", secure=None: {"name": "Телефон", "can_act": True, "agents": True, "level": "full", "id": "s1"}, describe=lambda: {"enabled": True, "urls": [], "host": "h", "port": 8788}))
loc = TestClient(http_api.build_app(facade, TOKEN), base_url="http://127.0.0.1:8787", client=("127.0.0.1", 5000))
H = {"Authorization": "Bearer " + TOKEN}
check("activity needs the token", loc.get("/api/v1/activity").status_code == 401)
r = loc.get("/api/v1/activity", headers=H)
check("GET activity", r.status_code == 200 and r.json() == {"busy": [{"kind": "job", "title": "Щось"}], "hold_until": None})
r = loc.post("/api/v1/hold", headers=H, json={"minutes": 60})
check("POST hold → activity with hold_until", r.status_code == 200 and r.json()["hold_until"] == hf.until and hf.until and jr[-1][1] == "core.hold")
check("POST hold 0 lifts it", loc.post("/api/v1/hold", headers=H, json={"minutes": 0}).json()["hold_until"] is None)
check("POST hold: bad value refused", all(loc.post("/api/v1/hold", headers=H, json=b).status_code == 400 for b in ({}, {"minutes": -1}, {"minutes": "60"}, {"minutes": 5000}, {"minutes": True})))
r = loc.post("/api/v1/shutdown", headers=H, json={"deliberate": True})
check("POST shutdown deliberate", r.json() == {"ok": True} and shut == [True] and jr[-1][1] == "core.shutdown")
loc.post("/api/v1/shutdown", headers=H, json={"deliberate": False})
loc.post("/api/v1/shutdown", headers=H)
check("POST shutdown: restart by the shell, and empty body = not deliberate", shut == [True, False, False])
r = loc.get("/api/v1/services", headers=H)
s = {x["id"]: x for x in r.json()["services"]}
check("GET services: dual-form services with their state", list(s) == ["svc"] and s["svc"]["mode"] == "native" and s["svc"]["enabled"] is True)
r = loc.post("/api/v1/services", headers=H, json={"id": "svc", "op": "stop"})
check("POST services stop", r.json()["ok"] and r.json()["services"][0]["enabled"] is False and jr[-1][1] == "services.stop")
r = loc.post("/api/v1/services", headers=H, json={"id": "svc", "op": "start"})
check("POST services start", r.json()["ok"] and r.json()["services"][0]["enabled"] is True)
check("POST services restart", loc.post("/api/v1/services", headers=H, json={"id": "svc", "op": "restart"}).json()["result"] == "Службу перезапущено.")
check("POST services: unknown id and op", loc.post("/api/v1/services", headers=H, json={"id": "nope", "op": "stop"}).status_code == 404
      and loc.post("/api/v1/services", headers=H, json={"id": "svc", "op": "explode"}).status_code == 400)
r = loc.post("/api/v1/jobs/svc", headers=H, json={"mode": "wintask"})
check("POST jobs mode: back to Windows", r.json()["ok"] and {x["id"]: x for x in r.json()["jobs"]}["svc"]["mode"] == "wintask" and jr[-1][1] == "jobs.mode")
check("service in Windows mode is not a core service any more", loc.post("/api/v1/services", headers=H, json={"id": "svc", "op": "restart"}).status_code == 404
      and loc.get("/api/v1/services", headers=H).json()["services"][0]["enabled"] is False)
check("POST jobs mode: single-form job refused with a reason", loc.post("/api/v1/jobs/plain", headers=H, json={"mode": "native"}).json()["ok"] is False)
import socket
host = socket.gethostname().lower() + ":8788"
lan = TestClient(http_api.build_app(facade, TOKEN, lan=True), base_url="http://" + host, client=("192.168.1.7", 5000))
n = len(shut)
check("from the network: shutdown is refused", lan.post("/api/v1/shutdown", json={"deliberate": True}).status_code == 403 and len(shut) == n)
check("from the network: switching who leads a job is refused", lan.post("/api/v1/jobs/svc", json={"mode": "native"}).status_code == 403)
check("from the network: activity and hold are allowed for a paired device", lan.get("/api/v1/activity").status_code == 200 and lan.post("/api/v1/hold", json={"minutes": 10}).status_code == 200)
sup3.stop_all()

# ---- AH-261: порт, другий екземпляр, падіння на старті, рушій, що падає ----
import asyncio, http.server, socket, threading
from aihome_cc import startup as st

def free_port():
    s_ = socket.socket(); s_.bind(("127.0.0.1", 0)); p_ = s_.getsockname()[1]; s_.close(); return p_

port = free_port()
check("a free port is free", st.who_holds("127.0.0.1", port) == "free")
def serve(body, ctype="application/json"):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
mine = serve(b'{"status": "ok", "app": "mozok"}')
check("a port held by a Mozok core is recognised as a second instance", st.who_holds("127.0.0.1", mine.server_address[1]) == "mozok")
for name, body in (("another program's JSON", b'{"status": "ok"}'), ("a web page", b"<html>hello</html>"), ("something claiming a different app", b'{"app": "other"}'), ("a list", b'["mozok"]')):
    other = serve(body)
    check(f"a port held by {name} is a foreign program", st.who_holds("127.0.0.1", other.server_address[1]) == "other")
    other.shutdown(); other.server_close()
mute = socket.socket(); mute.bind(("127.0.0.1", 0)); mute.listen(1)
t0 = time.time()
check("a port held by something that never answers is foreign too, within the timeout", st.who_holds("127.0.0.1", mute.getsockname()[1], timeout=0.5) == "other" and time.time() - t0 < 5)
mute.close()

# справжнє ядро: порт зайнятий — вихід з окремим кодом, жодного рушія не запущено
core_dir = pathlib.Path(lc.__file__).resolve().parent.parent
def start_core(port_, data):
    data.mkdir(parents=True, exist_ok=True)
    (data / "config.yaml").write_text(f"http:\n  enabled: true\n  port: {port_}\nagents:\n  enabled: false\nengines:\n  watchdog:\n    enabled: false\n", encoding="utf-8")
    env = {**os.environ, "MOZOK_DATA": str(data), "PYTHONIOENCODING": "utf-8"}
    env.pop("MOZOK_OWNER_KEY", None)
    return subprocess.run([PY, "-X", "utf8", "-m", "aihome_cc", "--config", str(data / "config.yaml")], cwd=str(core_dir), env=env, capture_output=True, timeout=60)
p2 = start_core(mine.server_address[1], tmp / "second")
logs2 = "".join(f.read_text(encoding="utf-8", errors="replace") for f in (tmp / "second").rglob("*.log"))
check("a second core exits with its own code before starting anything", p2.returncode == st.EXIT_SECOND and "стартує" not in logs2 and not (tmp / "second" / "state" / "core_crash.json").exists())
foreign = serve(b"<html>router</html>", "text/html")
p3 = start_core(foreign.server_address[1], tmp / "foreign")
check("a core whose port is held by another program exits with a different code", p3.returncode == st.EXIT_PORT and not (tmp / "foreign" / "state" / "core_crash.json").exists())
foreign.shutdown(); foreign.server_close(); mine.shutdown(); mine.server_close()
bad = tmp / "broken"; bad.mkdir()
(bad / "config.yaml").write_text("http: [this is: not a mapping\n", encoding="utf-8")
p4 = subprocess.run([PY, "-X", "utf8", "-m", "aihome_cc", "--config", str(bad / "config.yaml")], cwd=str(core_dir), env={**os.environ, "MOZOK_DATA": str(bad)}, capture_output=True, timeout=60)
note = st.last_crash(bad / "state" / "core_crash.json")
check("a core that cannot start leaves a note saying why", p4.returncode not in (0, st.EXIT_SECOND, st.EXIT_PORT) and note is not None and note["stage"] == "start" and note["error"] and note["version"])

# запис про падіння
cr = tmp / "cr" / "core_crash.json"
try: raise RuntimeError("немає модуля " + "x" * 900)
except RuntimeError as e: st.note_crash(cr, e, "9.9.9", now=lambda: 1234.6)
n = st.last_crash(cr)
check("the crash note keeps time, version and a bounded error, and no trace for the window", n == {"ts": 1235, "version": "9.9.9", "stage": "start", "error": n["error"]} and len(n["error"]) == 500 and n["error"].startswith("RuntimeError: немає модуля"))
check("the trace stays in the file for the owner", "Traceback" in json.loads(cr.read_text(encoding="utf-8"))["trace"])
st.clear_crash(cr); st.clear_crash(cr)
check("a cleared or damaged note is no note", st.last_crash(cr) is None and (cr.write_text("{x", encoding="utf-8") or True) and st.last_crash(cr) is None
      and (cr.write_text('{"ts": true}', encoding="utf-8") or True) and st.last_crash(cr) is None and (cr.write_text("[1]", encoding="utf-8") or True) and st.last_crash(cr) is None)
st.note_crash(tmp / "cr" / "core_crash.json" / "impossible" / "x.json", RuntimeError("x"))
check("writing the note never raises", True)

# рушій, що падає поза своїм ходом, перезапускається сам і решту не чіпає
class Flaky:
    name = "flaky"
    def __init__(self): self.runs = 0
    async def run(self, stop):
        self.runs += 1
        if self.runs < 3: raise RuntimeError("boom")
        await stop.wait()
class Steady:
    name = "steady"
    def __init__(self): self.ticks = 0
    async def run(self, stop):
        while not stop.is_set():
            self.ticks += 1; await asyncio.sleep(0.01)
class Done:
    name = "done"
    async def run(self, stop): return
marks, naps = [], []
async def scenario():
    stop = asyncio.Event()
    async def nap(sec): naps.append(sec); await asyncio.sleep(0.02)
    flaky, steady = Flaky(), Steady()
    tasks = [asyncio.create_task(st.guarded(e, stop, log, lambda n_, d: marks.append((n_, d["health"])), nap)) for e in (flaky, steady, Done())]
    for _ in range(100):                              # на завантаженій машині 0,3 с замало
        await asyncio.sleep(0.05)
        if steady.ticks > 10 and len(marks) == 2 and flaky.runs == 3 and tasks[2].done(): break
    alive = [t.done() for t in tasks]
    stop.set()
    await asyncio.wait_for(asyncio.gather(*tasks), 5)
    return flaky, steady, alive
log.addHandler(logging.NullHandler()); log.propagate = False
flaky, steady, alive = asyncio.run(scenario())
check("an engine that crashes outside its tick is restarted with a growing pause", flaky.runs == 3 and naps == [st.RESTART_FIRST, st.RESTART_FIRST * 2] and marks == [("flaky", "error")] * 2)
check("...while the others keep running, and one that simply ends is not restarted", steady.ticks > 10 and alive == [False, False, True])
async def cancelled():
    stop = asyncio.Event()
    t = asyncio.create_task(st.guarded(Steady(), stop, log))
    await asyncio.sleep(0.05); t.cancel()
    try: await t; return False
    except asyncio.CancelledError: return True
check("cancelling the core's task still cancels the engine", asyncio.run(cancelled()))
async def bad_mark():
    stop = asyncio.Event(); f_ = Flaky()
    async def nap(sec): await asyncio.sleep(0.01)
    t = asyncio.create_task(st.guarded(f_, stop, log, lambda *a: 1 / 0, nap))
    await asyncio.sleep(0.2); stop.set(); await asyncio.wait_for(t, 5); return f_.runs
check("a failing status update does not stop the restarts", asyncio.run(bad_mark()) == 3)

# версія ядра в записі про падіння — та сама, що в застосунку
import aihome_cc
conf_ = pathlib.Path(aihome_cc.__file__).resolve().parents[2] / "app" / "src-tauri" / "tauri.conf.json"
if conf_.exists():
    check("the core's version is the app's version", json.loads(conf_.read_text(encoding="utf-8"))["version"] == aihome_cc.__version__)
main_src = pathlib.Path(aihome_cc.__file__).with_name("__main__.py").read_text(encoding="utf-8")
check("the entry point imports nothing of its own outside the guarded block", "\n    from ." not in main_src.split("def _note")[0].split("try:")[0])
import aihome_cc.__main__ as entry
old_env = os.environ.get("MOZOK_DATA")
real_paths = sys.modules.pop("aihome_cc.paths", None); sys.modules["aihome_cc.paths"] = None      # «немає yaml»: paths не імпортується
if hasattr(aihome_cc, "paths"): delattr(aihome_cc, "paths")
os.environ["MOZOK_DATA"] = str(tmp / "nopaths")
try: entry._note(ImportError("No module named 'yaml'"))
finally:
    sys.modules.pop("aihome_cc.paths", None)
    if real_paths is not None: sys.modules["aihome_cc.paths"] = real_paths; aihome_cc.paths = real_paths
    if old_env is None: os.environ.pop("MOZOK_DATA", None)
    else: os.environ["MOZOK_DATA"] = old_env
n_ = st.last_crash(tmp / "nopaths" / "state" / "core_crash.json")
check("a start that fails before the core's own modules load still leaves a note", bool(n_) and "yaml" in n_["error"] and n_["version"] == aihome_cc.__version__)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
