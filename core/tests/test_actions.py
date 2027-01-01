"""Реєстр дій: позначка «почато» на диску і чесний запис після збою ядра (AH-260)."""
import json, logging, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import actions as a, i18n

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp())
jr, marks = a.Journal(tmp / "journal.jsonl"), tmp / "running.json"
reg = a.ActionRegistry(jr, log, marks)
during = {}
def work(params):
    during.update(json.loads(marks.read_text(encoding="utf-8")))
    if params.get("boom"): raise a.ActionError("ні")
    return "готово"
reg.register(a.Action("x.work", "Робота", "safe", "щось зробить", work))
rec = reg.run("x.work", "ui", {"n": 1})
check("the mark is on disk while the action runs and gone after it", during["x.work"]["actor"] == "ui" and during["x.work"]["params"] == {"args": {"n": 1}} and json.loads(marks.read_text(encoding="utf-8")) == {})
check("an ordinary run is journalled as before", rec["ok"] is True and rec["result"] == "готово")
check("a refused run is a plain failure and leaves no mark", reg.run("x.work", "ui", {"boom": 1})["ok"] is False and json.loads(marks.read_text(encoding="utf-8")) == {})

# збій ядра посеред дії: позначка лишилась
marks.write_text(json.dumps({"x.work": {"id": "x.work", "actor": "mcp:Agent", "params": {"n": 2}, "started": 1.0}, "junk": 5, "bad": {"id": 7}}), encoding="utf-8")
n = len(jr.tail(100))
reg2 = a.ActionRegistry(jr, log, marks)
rows = jr.tail(100)[:len(jr.tail(100)) - n]
check("after a crash the action is journalled as unknown — not failed, not done — with who and what", len(rows) == 1 and rows[0]["ok"] is None and rows[0]["action"] == "x.work"
      and rows[0]["actor"] == "mcp:Agent" and rows[0]["params"] == {"args": {"n": 2}} and "невідомо" in rows[0]["result"])
check("the row says when the action had started", "(розпочато о " in rows[0]["result"] and "(started at " in i18n.tr(rows[0]["result"], "en")
      and a.interrupted(None) == a.INTERRUPTED and a.interrupted("x") == a.INTERRUPTED and a.interrupted(True) == a.INTERRUPTED and a.interrupted(10 ** 30) == a.INTERRUPTED)
check("the text has an English form", "unknown" in i18n.tr(rows[0]["result"], "en"))
ran = []
reg2.register(a.Action("x.work", "Робота", "safe", "щось зробить", lambda p: ran.append(1) or "ok"))
check("nothing is started again by itself, and a second start reports nothing new", ran == [] and json.loads(marks.read_text(encoding="utf-8")) == {}
      and (a.ActionRegistry(jr, log, marks), len(jr.tail(100)))[1] == n + 1)
marks.write_text("{broken", encoding="utf-8")
reg3 = a.ActionRegistry(jr, log, marks)
check("an unreadable mark file breaks nothing", len(jr.tail(100)) == n + 1 and json.loads(marks.read_text(encoding="utf-8")) == {})
check("without a mark file (tests, tools) the registry works as before", a.ActionRegistry(jr, log, None).list() == [])

# ---- рецензія AH-260: позначки не мають ані зупинити ядро, ані загубитись ----
import threading
MARK = {"x.work": {"id": "x.work", "actor": "ui", "params": {}, "started": 1700000000.0}}
class Flaky:
    """Шлях, який певну кількість разів «зайнятий» для читання."""
    def __init__(self, p, fails): self.p, self.fails = p, fails
    def read_text(self, **k):
        if self.fails > 0:
            self.fails -= 1
            raise PermissionError("зайнято")
        return self.p.read_text(**k)
    @property
    def parent(self): return self.p.parent
    def with_suffix(self, x): return self.p.with_suffix(x)
    def __fspath__(self): return str(self.p)
def rows_since(n): return jr.tail(1000)[:len(jr.tail(1000)) - n]
def new_work(r, got=None):
    r.register(a.Action("x.work", "Робота", "safe", "щось зробить", lambda p: "готово"))

a.time.sleep, real_sleep = (lambda s: None), a.time.sleep
m2 = tmp / "m2.json"; m2.write_text(json.dumps(MARK), encoding="utf-8"); n = len(jr.tail(1000))
r4 = a.ActionRegistry(jr, log, Flaky(m2, 3))
check("a file that is busy for a moment is read on a later try", len(rows_since(n)) == 1 and json.loads(m2.read_text(encoding="utf-8")) == {})

m3 = tmp / "m3.json"; m3.write_text(json.dumps(MARK), encoding="utf-8"); n = len(jr.tail(1000))
fl = Flaky(m3, 10 ** 6)
r5 = a.ActionRegistry(jr, log, fl); new_work(r5)
check("a file that cannot be read does not stop the core and is not wiped", rows_since(n) == [] and json.loads(m3.read_text(encoding="utf-8")) == MARK)
check("actions still run meanwhile, and the old marks stay", r5.run("x.work", "ui")["ok"] is True and json.loads(m3.read_text(encoding="utf-8")) == MARK)
fl.fails = 0; n = len(jr.tail(1000))
r5.run("x.work", "ui")
got = rows_since(n)
check("once it is readable again the old mark is reported — once — and the file is cleaned",
      [(x["ok"], x["action"]) for x in got] == [(True, "x.work"), (None, "x.work")] and json.loads(m3.read_text(encoding="utf-8")) == {})
n = len(jr.tail(1000)); r5.run("x.work", "ui")
check("and never again", [x["ok"] for x in rows_since(n)] == [True])

class BadJournal(a.Journal):
    broken = True
    def add(self, *a_, **k):
        if self.broken: raise OSError("диск повний")
        return super().add(*a_, **k)
bj = BadJournal(tmp / "j2.jsonl")
m4 = tmp / "m4.json"; m4.write_text(json.dumps(MARK), encoding="utf-8")
r6 = a.ActionRegistry(bj, log, m4)
check("a journal that cannot be written does not stop the core; the mark waits for the next start", list(json.loads(m4.read_text(encoding="utf-8"))) == ["~x.work"])
new_work(r6)
rec = r6.run("x.work", "ui", {"n": 7})
left = json.loads(m4.read_text(encoding="utf-8"))
key = [k for k in left if k.startswith("~x.work:")]
check("a run whose journal row failed still returns its result, is not stuck, and keeps the result on disk",
      rec["ok"] is True and rec["result"] == "готово" and len(key) == 1 and left[key[0]]["result"] == "готово" and left[key[0]]["ok"] is True
      and "x.work" not in left and not r6.list()[0]["running"])
bj.broken = False
r7 = a.ActionRegistry(bj, log, m4)
got = bj.tail(100)
check("the next start writes both: the old unknown one and the finished one with its real result",
      sorted((x["ok"] is None, x["result"].startswith("готово (запис дописано")) for x in got) == [(False, True), (True, False)] and json.loads(m4.read_text(encoding="utf-8")) == {})
check("a third start adds nothing", len(a.ActionRegistry(bj, log, m4).journal.tail(100)) == 2)

m5 = tmp / "m5.json"
r8 = a.ActionRegistry(a.Journal(tmp / "j3.jsonl"), log, m5); new_work(r8)
try: out = r8.run("x.work", "ui", {"bad": {1, 2}})          # параметри, які не лягають у JSON: позначка не запишеться
except TypeError: out = "journal"                           # журнал їх теж не запише — як і до AH-260
check("a mark that cannot be written neither blocks the action nor leaves it stuck", not r8.list()[0]["running"] and r8.run("x.work", "ui")["ok"] is True
      and json.loads(m5.read_text(encoding="utf-8")) == {})

m6 = tmp / "m6.json"
r9 = a.ActionRegistry(a.Journal(tmp / "j4.jsonl"), log, m6)
go, inside, seen = threading.Event(), threading.Event(), {}
def slow(p): inside.set(); go.wait(10); return "повільно"
def fast(p): seen.update(json.loads(m6.read_text(encoding="utf-8"))); return "швидко"
r9.register(a.Action("x.slow", "Повільна", "safe", "", slow)); r9.register(a.Action("x.fast", "Швидка", "safe", "", fast))
th = threading.Thread(target=lambda: r9.run("x.slow", "ui")); th.start(); inside.wait(10)
r9.run("x.fast", "ui")
mid = json.loads(m6.read_text(encoding="utf-8")); go.set(); th.join(10)
check("two actions at once: each has its own mark, and each removes only its own",
      sorted(seen) == ["x.fast", "x.slow"] and list(mid) == ["x.slow"] and json.loads(m6.read_text(encoding="utf-8")) == {})
a.time.sleep = real_sleep

# ---- AH-270 ----
from aihome_cc import unknowns as u
m7, j7 = tmp / "m7.json", a.Journal(tmp / "j7.jsonl"); box = u.Unknowns(log, tmp / "u.json"); j7.on_unknown = box.add
r10 = a.ActionRegistry(j7, log, m7)
with r10.begun("mcp.call", "mcp:A", {"title": "Пауза", "target": "світло"}): mid = json.loads(m7.read_text(encoding="utf-8"))
check("an action outside the registry is marked while it runs", [x["id"] for x in mid.values()] == ["mcp.call"] and json.loads(m7.read_text(encoding="utf-8")) == {})
m7.write_text(json.dumps(mid), encoding="utf-8"); r11 = a.ActionRegistry(j7, log, m7); row = j7.tail(1)[0]
check("after a crash its name is in the row, in both languages", row["ok"] is None and row["result"].startswith("Пауза — світло. Ядро") and "unknown" in i18n.tr(row["result"], "en") and r11.recovered == ["mcp.call"])
check("the unknown outcome waits in the inbox, also after a restart", [x["text"] for x in u.Unknowns(log, tmp / "u.json").rows()] == [row["result"]])
j7.add("ui", "profile.import", None, "скасовано"); j7.add("ui", "x", True, "ok"); check("a cancelled import and a success are not unknown", len(box.rows()) == 1)
rid = box.rows()[0]["id"]; check("checked by a person: gone for good", box.done("nope") is None and box.done(rid)["action"] == "mcp.call" and box.rows() == [] and u.Unknowns(log, tmp / "u.json").rows() == [])
from aihome_cc import state as st_
cut_ = st_.trim({"inbox": [{"id": "unknown:1", "kind": "unknown", "action": "mcp.call", "detail": "x"}, {"id": "unknown:2", "kind": "unknown", "action": "backups.restore", "detail": "y"}]}, "act")
check("a device without the full level sees unknown outcomes, but not those of agents", [i["id"] for i in cut_["inbox"]] == ["unknown:2"] and cut_["badges"]["inbox"]["n"] == 1)
(tmp / "u.json").write_text("{", encoding="utf-8"); check("a spoiled list is an empty one", u.Unknowns(log, tmp / "u.json").rows() == [])
(tmp / "u.json").write_text(json.dumps([{"id": "a", "action": "x", "text": "давнє", "ts": 1}]), encoding="utf-8"); read_ = pathlib.Path.read_text
def busy(p, *a_, **k_):
    if p.name == "u.json": raise PermissionError("busy")
    return read_(p, *a_, **k_)
pathlib.Path.read_text = busy
try: box = u.Unknowns(log, tmp / "u.json"); box.add({"ts": 2, "action": "x", "result": "нове"}); seen_ = [x["text"] for x in box.rows()]
finally: pathlib.Path.read_text = read_
check("the list is busy at the start: what is in it is not lost, what is new is added", seen_ == ["нове"] and [x["text"] for x in box.rows()] == ["давнє", "нове"] and [x["text"] for x in u.Unknowns(log, tmp / "u.json").rows()] == ["давнє", "нове"])
r11.register(a.Action("x.last", "Остання", "safe", "", lambda p: (seen.update(on=r11.running()), "ok")[1])); write_, late = r11._write_intents, []
def no_clear():
    if not r11._intents: raise PermissionError("busy")
    write_()
r11._write_intents = no_clear; r11._later = late.append; r11.run("x.last", "ui")
check("the running action has a name for the exit window", seen["on"] == ["Остання"] and r11.running() == [])
check("the mark could not be removed: it is tried again later", late == [0] and json.loads(m7.read_text(encoding="utf-8")) != {})
r11._write_intents = write_; r11._clean(1); check("…and then no false «unknown» is left", json.loads(m7.read_text(encoding="utf-8")) == {} and not r11._retry)

print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))
