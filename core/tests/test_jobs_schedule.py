"""Тести розкладу власних завдань (AH-171): щотижневий запуск і «нове завдання стартує на паузі»."""
import os, sys, logging, pathlib, tempfile, time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import jobs as j, i18n as j_i18n

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
at = lambda *a: time.mktime((*a, 0, 0, 0, -1))
SAT = at(2026, 12, 26, 12, 0)                       # субота
check("weekly spec", j._weekly("sun 05:30") == (6, "05:30") and j._weekly("Mon 4:05") == (0, "04:05"))
for bad in ("sun", "funday 05:30", "sun 25:00", "sun 05:61"):
    try: j._weekly(bad); check("bad weekly " + bad, False)
    except ValueError: check("bad weekly " + bad, True)
check("next weekly: tomorrow", j._next_run({"weekly": "sun 05:30"}, SAT) == at(2026, 12, 27, 5, 30))
check("next weekly: same day later", j._next_run({"weekly": "sat 13:00"}, SAT) == at(2026, 12, 26, 13, 0))
check("next weekly: same day already passed → in a week", j._next_run({"weekly": "sat 11:00"}, SAT) == at(2027, 1, 2, 11, 0))
check("next daily unchanged", j._next_run({"daily": "04:00"}, SAT) == at(2026, 12, 27, 4, 0))

defs = tmp / "jobs.yaml"
defs.write_text("""jobs:
  - {id: w, title: W, kind: native, command: [python, -c, "print(1)"], weekly: "sun 05:30", start_paused: true, risk: confirm}
  - {id: d, title: D, kind: native, command: [python, -c, "print(1)"], daily: "04:00", risk: safe}
""", encoding="utf-8")
reg = j.JobRegistry(logging.getLogger("t"), defs, tmp / "state.json", tmp / "logs")
rows = {r["id"]: r for r in reg.list()}
check("weekly job listed with its schedule", rows["w"]["schedule"] == "щотижня, нд о 05:30")
check("start_paused: paused from the first read, never due", rows["w"]["paused"] and rows["w"]["next"] is None and "w" not in reg.due(time.time() + 30 * 86400))
check("daily job is not paused", not rows["d"]["paused"])
reg.set_paused("w", False)
check("unpaused → waits for its day, not run at once", reg.due(SAT) == [] and reg._st["w"]["next"] == at(2026, 12, 27, 5, 30) and reg.due(at(2026, 12, 27, 5, 31)) == ["w"])
reg2 = j.JobRegistry(logging.getLogger("t"), defs, tmp / "state.json", tmp / "logs")
check("the owner's choice survives a restart (not paused again)", not {r["id"]: r for r in reg2.list()}["w"]["paused"])
bad = tmp / "bad.yaml"
bad.write_text('jobs:\n  - {id: x, kind: native, command: [python], weekly: "someday"}\n', encoding="utf-8")
check("bad weekly spec does not crash the registry", j.JobRegistry(logging.getLogger("t"), bad, tmp / "s2.json", tmp / "logs").list() == [])
real = j.JobRegistry(logging.getLogger("t"), _env.CORE / "tests" / "jobs_example.yaml", state=tmp / "s3.json", logs=tmp / "logs")
rc = {r["id"]: r for r in real.list()}.get("restic_check")
check("jobs.yaml: restic_check is there, weekly, paused by default", rc is not None and rc["paused"] and rc["schedule"].startswith("щотижня") and rc["risk"] == "confirm")

# ---- AH-260: завдання, яке застав збій ядра ----
import json
s5 = tmp / "s5.json"
s5.write_text(json.dumps({"d": {"running_since": 1700000000.0, "runs": 3, "last_ok": 1600000000.0, "catching": True}}), encoding="utf-8")
reg5 = j.JobRegistry(logging.getLogger("t"), defs, s5, tmp / "logs")
row = {r["id"]: r for r in reg5.list()}["d"]
check("a job caught by a core crash is shown as unknown, with its start time, not as failed or fine",
      row["state"] == "warn" and "невідомий" in row["result"] and row["last"] == 1700000000.0 and row["fails"] == 0 and not row["running"])
check("it is handed to the journal once", reg5.interrupted() == [{"id": "d", "title": "D", "started": 1700000000.0}] and reg5.interrupted() == [])
check("the result has an English form", "unknown" in j_i18n.tr(row["result"], "en"))
def disk(p):
    """Що на диску. Файл саме замінюють — Windows його в цю мить не відкриває."""
    for _ in range(200):
        try: return json.loads(p.read_text(encoding="utf-8"))
        except PermissionError: time.sleep(0.01)
    return json.loads(p.read_text(encoding="utf-8"))
on5 = disk(s5)["d"]
check("recovery is saved at once, and a stale catch-up flag goes with it", "running_since" not in on5 and "catching" not in on5 and on5["last_unknown"] is True and not list(tmp.glob("*.tmp")))
check("the journal row keeps the start time in English", "(started at 03:00 31.12)" in j_i18n.tr("Завдання «D» (розпочато о 03:00 31.12): ядро перезапустилось під час запуску — невідомо, чи воно завершилось. Перевірте журнал завдання.", "en")
      and "Job " in j_i18n.tr("Завдання «D»: ядро перезапустилось під час запуску — невідомо, чи воно завершилось. Перевірте журнал завдання.", "en"))
reg5.start("d", manual=True)
on_disk = disk(s5)["d"]
check("a started job is marked on disk before it runs", isinstance(on_disk.get("running_since"), float))
for _ in range(300):
    if not {r["id"]: r for r in reg5.list()}["d"]["running"] and "running_since" not in disk(s5)["d"]: break   # запис стану йде слідом за процесом
    time.sleep(0.1)
after = disk(s5)["d"]
row = {r["id"]: r for r in reg5.list()}["d"]
check("a finished job clears the mark and the unknown state", "running_since" not in after and "last_unknown" not in after and row["state"] == "ok" and after["runs"] == 4)
check("a later start reports nothing", j.JobRegistry(logging.getLogger("t"), defs, s5, tmp / "logs").interrupted() == [])
s6 = tmp / "s6.json"; s6.write_text(json.dumps({"d": {"running_since": "давно"}, "w": {"running_since": True}}), encoding="utf-8")
check("a spoiled mark is dropped quietly", j.JobRegistry(logging.getLogger("t"), defs, s6, tmp / "logs").interrupted() == [])

# ---- AH-270: завдання переживає ядро ----
import subprocess
d9 = tmp / "d9.yaml"; go9, l9 = tmp / "go9", tmp / "l9"
d9.write_text(json.dumps({"jobs": [{"id": "long", "title": "Довге", "kind": "native", "category": "schedule", "risk": "safe", "every_sec": 1, "timeout_sec": 60,
              "command": ["python", "-c", f"import time, pathlib, sys; print('перша', flush=True); g = pathlib.Path({str(go9)!r})\nwhile not g.exists(): time.sleep(0.05)\nprint('остання'); sys.exit(3)"]}]}), encoding="utf-8")
core9 = f"""import sys, logging, pathlib, os, json, time; sys.path[:0] = {[str(_env.CORE), str(_env.CORE / 'tests')]!r}
import _env; from aihome_cc import jobs as j; p = pathlib.Path({str(tmp)!r})
r = j.JobRegistry(logging.getLogger('t'), p / 'd9.yaml', p / 's9.json', p / 'l9'); r.start('long')
end = time.time() + 20
def noted():
    try: return 'child' in json.loads((p / 's9.json').read_text(encoding='utf-8'))['long']
    except PermissionError: return False      # файл саме замінюють: Windows його тоді не відкриває
while time.time() < end and not (list((p / 'l9').glob('*.out')) and noted()): time.sleep(0.02)
os._exit(0)"""
subprocess.run([sys.executable, "-X", "utf8", "-c", core9], timeout=60, check=True)
r9 = j.JobRegistry(logging.getLogger("t"), d9, tmp / "s9.json", l9); row = r9.list()[0]
check("the core died, the job did not: it is still running, and a second one is not started", row["running"] and r9.interrupted() == [] and r9.due(time.time() + 10) == [] and (l9 / "long.log").exists() is False)
go9.write_text("x")
for _ in range(400):
    if not r9._running: break
    time.sleep(0.05)
with r9._lock: pass                        # підсумок лягає на диск під тим самим замком: далі файл підміняє вже тест
row = r9.list()[0]; log9 = r9.log_tail("long")
check("its real exit code and everything it said are there", row["state"] == "warn" and row["result"] == "код 3" and "перша" in log9 and "остання" in log9 and not list(l9.glob("*.out")) and "child" not in r9._st["long"]) if os.name == "nt" else None
(l9 / "long.55.out").write_text("половина", encoding="utf-8")
(tmp / "s9.json").write_text(json.dumps({"long": {"running_since": time.time() - 5, "child": {"pid": 4, "born": 1, "out": "long.55.out"}}}), encoding="utf-8")
r9 = j.JobRegistry(logging.getLogger("t"), d9, tmp / "s9.json", l9)
check("the job died too: the outcome is unknown, what it had said is kept", r9.interrupted()[0]["id"] == "long" and "половина" in r9.log_tail("long") and not r9._running)
(l9 / "long.log").unlink(); (tmp / "s9.json").write_text(json.dumps({"long": {"running_since": time.time() - 5, "child": {"pid": os.getpid(), "born": 1, "out": "..\\s9.json"}}}), encoding="utf-8")
r9 = j.JobRegistry(logging.getLogger("t"), d9, tmp / "s9.json", l9); check("another process with that number is not ours, a foreign file name is not read", not r9._running and not (l9 / "long.log").exists())

d8 = tmp / "d8.yaml"; l8 = tmp / "l8"; l8.mkdir(); job8 = lambda i, code, **k: {"id": i, "title": i, "kind": "native", "category": "schedule", "risk": "safe", "daily": "04:00", "timeout_sec": 60, "command": ["python", "-c", code], **k}      # noqa: E731
d8.write_text(json.dumps({"jobs": [job8("quick", "print(1)"), job8("noisy", "import time\nprint('x' * 5000, flush=True); time.sleep(40)")]}), encoding="utf-8")
(l8 / "gone.123.out").write_text("x"); os.utime(l8 / "gone.123.out", (1, 1)); (l8 / "gone.124.out").write_text("x")
r8 = j.JobRegistry(logging.getLogger("t"), d8, tmp / "s8.json", l8); check("old output nobody waits for is swept away, fresh is not", not (l8 / "gone.123.out").exists() and (l8 / "gone.124.out").exists())
def ends(r_, jid):
    for _ in range(300):
        if not r_._running.get(jid):
            with r_._lock: pass
            return {x["id"]: x for x in r_.list()}[jid]
        time.sleep(0.05)
write_ = j.jobs_state.write
def full(path, text):
    if path.name == "s8.json" and "last_end" in text: raise PermissionError("busy")
    return write_(path, text)
j.jobs_state.write = full; r8.start("quick"); row = ends(r8, "quick"); time.sleep(0.2); stale_ = disk(tmp / "s8.json")["quick"]; j.jobs_state.write = write_
check("the end of a job did not get to the disk: known here, and written as soon as it can be", row["state"] == "ok" and "running_since" in stale_ and r8._unsaved and (r8.retry(), disk(tmp / "s8.json")["quick"].get("last_code"))[1] == 0 and not r8._unsaved)
from aihome_cc import jobs_run as jr_
max_, jr_.MAX_OUT = jr_.MAX_OUT, 1000; t_ = time.time(); r8.start("noisy"); row = ends(r8, "noisy"); jr_.MAX_OUT = max_
check("a job that floods the disk is stopped", "понад 200 МБ" in row["result"] and time.time() - t_ < 15)

# a busy jobs.json is not an empty one: whose pause it holds is unknown, so nothing runs and nothing is written over it
s7 = tmp / "s7.json"; s7.write_text('{"d": {"paused": true}}', encoding="utf-8"); real_read = pathlib.Path.read_text
def held(p, *a, **k):
    if p == s7: raise PermissionError("busy")
    return real_read(p, *a, **k)
pathlib.Path.read_text = held; sleep, j.time.sleep = j.time.sleep, lambda s: None
try:
    blind = j.JobRegistry(logging.getLogger("t"), defs, s7, tmp / "logs"); later = time.time() + 30 * 86400
    def refuses(fn):
        try: fn()
        except j.JobError: return True
        return False
    check("a busy state: nothing is due, no service, no manual run, no pause", blind.due(later) == [] and blind.service_defs() == {} and refuses(lambda: blind.start("d")) and refuses(lambda: blind.set_paused("d", False)))
    blind.flush(); called = []; blind._schtasks = lambda *a: called.append(a); blind._defs["dual"] = {"id": "dual", "title": "D", "kind": "wintask", "task": "T", "category": "schedule", "risk": "safe", "native": {"command": ["x"], "daily": "04:00"}}
    check("whose job it is, is unknown too: Windows is not touched", refuses(lambda: blind.run_now("dual")) and refuses(lambda: blind.set_paused("dual", False)) and not called)
    blind._defs["win"] = {k: v for k, v in blind._defs["dual"].items() if k != "native"}; blind.refresh_windows = lambda force=False: None; blind.run_now("win")
    check("a plain Windows task does not depend on the file", called == [("/run", "/tn", "T")]); del blind._defs["win"]
    from aihome_cc import state as j_state
    seen = [(i["id"], i["state"]) for i in j_state.job_items(blind)]; check("the overview does not say all is well", seen == [("jobs:blind", "warn")])
    del blind._defs["dual"]; row = {r["id"]: r for r in blind.list()}["d"]
    check("and the list says so", row["state"] == "unknown" and "зайнятий" in row["result"] and "busy" in j_i18n.tr(row["result"], "en"))
    try: blind._save(); wrote = True
    except OSError: wrote = False
    check("nothing is written over it", not wrote)
finally: pathlib.Path.read_text, j.time.sleep = real_read, sleep
check("the pause on disk is untouched", s7.read_text(encoding="utf-8") == '{"d": {"paused": true}}')
check("free again: the pause holds", blind.due(later) == [] and blind._st["d"]["paused"] and blind._st["w"]["paused"])

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
