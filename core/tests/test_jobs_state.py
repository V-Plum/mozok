"""Зіпсований jobs.json (AH-311): паузи не зникають мовчки — ні з копією, ні без неї."""
import _env  # noqa: F401  перший
import json
import logging
import pathlib
import sys
import tempfile
import time
import types

from aihome_cc import i18n, jobs as J, jobs_state as S, state as ST

ok = fail = 0
logging.disable(logging.CRITICAL)
log = logging.getLogger("t")


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


root = pathlib.Path(tempfile.mkdtemp())
DEFS = root / "jobs.yaml"
DEFS.write_text("""jobs:
  - {id: d, title: D, kind: native, category: schedule, risk: safe, command: [x], daily: "04:00"}
  - {id: w, title: W, kind: native, category: schedule, risk: safe, command: [x], every_sec: 60}
  - {id: svc, title: S, kind: native, category: service, risk: safe, command: [x], service: true}
  - {id: dual, title: Двоїсте, kind: wintask, task: T, category: schedule, risk: safe, native: {command: [x], daily: "05:00"}}
  - {id: win, title: Windows, kind: wintask, task: P, category: schedule, risk: safe}
""", encoding="utf-8")
LATER = time.time() + 30 * 86400
n = 0


def place():
    global n
    n += 1
    d = root / str(n)
    d.mkdir()
    return d / "jobs.json"


def reg(p, **kw):
    r = J.JobRegistry(log, DEFS, p, p.parent / "logs", **kw)
    r.win = []
    r._schtasks, r.refresh_windows = lambda *a: r.win.append(a), lambda force=False: None
    return r


def paused(r): return {j for j, v in r._st.items() if v.get("paused")}
def broken(p): return sorted(p.parent.glob("jobs.broken-*.json"))


# є копія: усе, як було, без жодної дії людини
for what, junk in (("обрізаний", b'{"d": {"paus'), ("порожній", b""), ("нулі", b"\0" * 200), ("не UTF-8", b"\xff\xfe{}"), ("не словник", b"[1]"), ("рядки не ті", b'{"d": 5}')):
    p = place(); r = reg(p); r.set_paused("d", True); r.set_mode("dual", "native"); r.flush(); p.write_bytes(junk); r = reg(p)
    check(f"{what}: пауза й режим на місці", paused(r) == {"d"} and r.mode("dual") == "native" and not r.lost and "d" not in r.due(LATER))
    check(f"{what}: зіпсований збережено", len(broken(p)) == 1 and broken(p)[0].read_bytes() == junk)
    check(f"{what}: сказано раз", r.told() == [(True, S.RESTORED)] and r.told() == [] and json.loads(p.read_text(encoding="utf-8"))["d"]["paused"])
check("решта йде за розкладом", "w" in r.due(LATER))
check("і наступний старт спокійний", reg(p).told() == [] and len(broken(p)) == 1)

# копія не відстає від пауз, але й не пишеться щоразу
p = place(); t = [1e9]; r = reg(p, now=lambda: t[0]); last = p.with_name("jobs.last.json"); r.set_paused("w", True)
check("пауза одразу в копії", json.loads(last.read_text())["w"]["paused"]); r._s("w")["runs"] = 7; r.flush()
check("лічильники копію не переписують", "runs" not in json.loads(last.read_text())["w"]); t[0] += 3601; r.flush(); check("а раз на годину — так", json.loads(last.read_text())["w"]["runs"] == 7)
r._s("d").update(running_since=t[0], paused=True); r.flush(); check("у копії немає «виконується зараз»", "running_since" not in json.loads(last.read_text())["d"] and "running_since" in p.read_text())
old = place(); old.write_text('{"d": {"paused": true}}'); reg(old); check("стан від старої версії отримує копію на першому ж старті", json.loads(old.with_name("jobs.last.json").read_text())["d"]["paused"])

# копії немає: нічого не запускається, доки людина не перегляне
p = place(); p.write_bytes(b"{"); r = reg(p)
check("усе ядрове на паузі, задача Windows ні", paused(r) == {"d", "w", "svc", "dual"} and r.due(LATER) == [] and r.service_defs() == {} and r.lost and not r.win)
check("сказано, і файл збережено", r.told() == [(False, S.LOST)] and len(broken(p)) == 1)
r.add_defs("plug", [{"id": "p", "title": "P", "command": ["x"], "every_sec": 60}]); r.replace_defs("backup", [{"id": "b", "title": "B", "kind": "native", "category": "schedule", "risk": "safe", "command": ["x"], "daily": "03:00"}])
check("і ті, що приходять слідом", {"plug.p", "b"} <= paused(r))
r2 = reg(p); check("обрив одразу після цього пауз не знімає", {"d", "w", "svc", "dual", "plug.p", "b"} <= paused(r2) and r2.told() == [] and r2.lost)
row = {j["id"]: j for j in r.list()}; items = ST.job_items(r)
check("видно в переліку й на огляді", "зіпсовано" in row["d"]["result"] and row["d"]["paused"] and items[0]["id"] == "jobs:lost" and items[0]["state"] == "warn")
check("англійською теж", all(not any("а" <= c <= "я" for c in i18n.tr(x, "en")) for x in (S.RESTORED, S.LOST, row["d"]["result"], items[0]["title"], items[0]["detail"])))
r.set_paused("w", False); DEFS.touch(); r._defs_mtime = None; r.reload()
check("зняту людиною паузу не повертаємо", "w" in r.due(LATER) and "w" not in paused(r) and "w" not in paused(reg(p)))
for j in ("d", "svc", "plug.p", "b"): r.set_paused(j, True)
check("лишити на паузі — теж рішення", r.lost and r._st["dual"]["lost"]); r.set_paused("dual", False)
check("двоїсте: далі веде Windows", r.win == [("/change", "/tn", "T", "/enable")] and not r.lost and ST.job_items(r)[0]["id"] != "jobs:lost")
r._born -= J.STARTUP_GRACE + 1; r.replace_defs("backup", [{"id": "new", "title": "N", "kind": "native", "category": "schedule", "risk": "safe", "command": ["x"], "daily": "03:00"}])
check("нова копія, яку людина створила згодом, не на паузі", "new" not in paused(r))

# файла немає — це просто нове місце
p = place(); r = reg(p); check("немає файла — немає й тривоги", not r.lost and r.told() == [] and paused(r) == set())

# зіпсований, а копія зайнята чи зберегти його ніде: чекаємо, нічого не затираючи
real, real_w = pathlib.Path.read_text, pathlib.Path.write_bytes
def no(*a, **k): raise PermissionError("busy")
for what in ("копія зайнята", "диск не пише"):
    p = place(); r = reg(p); r.set_paused("d", True); p.write_bytes(b"{")
    if what == "копія зайнята": pathlib.Path.read_text = lambda f, *a, **k: no() if f.name == "jobs.last.json" else real(f, *a, **k)
    else: pathlib.Path.write_bytes = no
    r = reg(p); check(f"{what}: нічого не запускаємо", r.blind and r.due(LATER) == [] and p.read_bytes() == b"{")
    pathlib.Path.read_text, pathlib.Path.write_bytes = real, real_w
    check(f"{what}: звільнилось — пауза на місці", "d" not in r.due(LATER) and paused(r) == {"d"} and not r.blind)

# журнал: і тоді, коли файл прочитався вже після старту
rows = []; p = place(); p.write_text(json.dumps({"d": {"running_since": time.time() - 60}})); pathlib.Path.read_text = lambda f, *a, **k: no() if f == p else real(f, *a, **k)
r = reg(p); f = types.SimpleNamespace(jobs=r, journal=types.SimpleNamespace(add=lambda *a: rows.append(a)), errands=None)
S.tell(f, log); check("доки не прочитали — мовчимо", rows == []); pathlib.Path.read_text = real
from aihome_cc.engines.jobs_engine import JobsEngine
r.start = lambda jid: None; r.services = None; e = JobsEngine(f, log); e.tick(); e.tick()
check("перерване завдання дійшло до журналу один раз", [x[1] for x in rows] == ["jobs.interrupted"] and "«D»" in rows[0][3])

# зіпсованих зберігаємо небагато
p = place()
for k in range(8): (p.parent / f"jobs.broken-2026010{k}-000000.json").write_bytes(bytes([k]))
p.write_bytes(b"{"); reg(p); check("не більш як п'ять", len(broken(p)) == S.BROKEN_KEEP)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
