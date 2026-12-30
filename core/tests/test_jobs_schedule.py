"""Тести розкладу власних завдань (AH-171): щотижневий запуск і «нове завдання стартує на паузі»."""
import sys, logging, pathlib, tempfile, time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import jobs as j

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

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
