"""AH-203: доручення агентам за розкладом — розмова з підказкою у свій час, під бюджетом, без самовільних запусків."""
import os, sys, json, time, pathlib, tempfile, logging, queue, threading
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chats as ch, errands as er, errand_form as ef, errand_allow as ea, errand_run as ern

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

class Pipe:
    def __init__(self): self.q = queue.Queue()
    def __iter__(self): return self
    def __next__(self):
        x = self.q.get()
        if x is None: raise StopIteration
        return x
    def put(self, o): self.q.put(json.dumps(o) + "\n")
    def end(self): self.q.put(None)
class Proc:
    def __init__(self, argv, cwd):
        self.argv, self.cwd, self.stdout, self.stderr, self.sent, self.code = argv, cwd, Pipe(), Pipe(), [], None
        self.stdin = self
    def write(self, s): self.sent.append(json.loads(s))
    def flush(self): pass
    def poll(self): return self.code
    def wait(self):
        while self.code is None: time.sleep(0.01)
        return self.code
    def kill(self): self.code = -9; self.stdout.end(); self.stderr.end()
procs = []
def spawn(argv, cwd):
    p = Proc(argv, cwd); procs.append(p); return p
def settle(cond, t=2.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return cond()
fin = lambda: {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5}

tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t")
# понеділок 04.01.2027 12:00 місцевого часу
clock = [time.mktime((2027, 1, 4, 12, 0, 0, 0, 0, -1))]
class Journal:
    rows = []
    def add(self, who, action, ok, text, params=None): self.rows.append((who, action, ok, text))
class Hold:
    on = False
    def held(self): return self.on
class F:
    journal = Journal(); lifecycle = Hold()
f = F()
f.chats = ch.ChatRegistry(log, state=tmp, exe=lambda: "claude.exe", spawn=spawn, reaper=False, now=lambda: clock[0])
f.chats.snapshot_fn = lambda: "<mozok-snapshot>\nтихо\n</mozok-snapshot>"
e = er.Errands(f, log, path=tmp / "errands.json", now=lambda: clock[0])
e._born -= ern.START_GRACE                      # ядро «працює вже давно»
def tick():
    """Крок розкладу; запуски йдуть окремими потоками — дочекатись їх."""
    n = e.tick()
    settle(lambda: not e._starting, 6)
    return n

def refused(raw):
    try: ef.clean(raw); return False
    except ef.ErrandError: return True
good = {"title": "  Ранковий   огляд ", "prompt": "Що сталося за ніч?", "daily": "7:05", "cwd": str(tmp)}
c = ef.clean(good)
check("a description is normalised and gets a default budget", c["title"] == "Ранковий огляд" and c["daily"] == "07:05" and c["budget"] == ef.DEFAULT_BUDGET
      and c["model"] == "" and "weekly" not in c)
check("weekly schedule is normalised", ef.clean({**good, "daily": None, "weekly": "Mon 9:00"})["weekly"] == "mon 09:00")
check("wrong descriptions are refused", all(refused(x) for x in (
    None, {**good, "title": " "}, {**good, "prompt": ""}, {**good, "prompt": "x" * 4001}, {**good, "daily": "25:00"}, {**good, "daily": None},
    {**good, "daily": None, "weekly": "someday 09:00"}, {**good, "daily": "07:5"}, {**good, "daily": 705}, {**good, "budget": {"minutes": 121}}, {**good, "budget": {"steps": 501}}, {**good, "cwd": str(tmp / "nope")}, {**good, "budget": {"steps": -1}})))
check("a budget without a time or step cap is refused: a share of the limit alone can be blind", refused({**good, "budget": {"limit": 80}}) and refused({**good, "budget": {}}))

row = e.save(good, "ui")
eid = row["id"]
nxt = time.mktime((2027, 1, 5, 7, 5, 0, 0, 0, -1))
check("saved with the next run at the next 07:05", row["next"] == nxt and e.describe()["items"][0]["title"] == "Ранковий огляд" and json.loads((tmp / "errands.json").read_text(encoding="utf-8"))[0]["id"] == eid)
check("before its time nothing runs", tick() == 0 and f.chats.chats == {})
clock[0] = nxt + 3
check("at its time the errand opens a chat", tick() == 1 and len(f.chats.chats) == 1)
chat = list(f.chats.chats.values())[0]
p0 = procs[-1]
check("the chat asks for permissions, has the budget and the errand's settings", chat.meta["mode"] == "manual" and chat.meta["budget"] == ef.DEFAULT_BUDGET
      and chat.meta["cwd"] == str(tmp) and chat.meta["title"].startswith("Ранковий огляд · 05.01") and chat.meta["errand"] == eid)
check("the agent gets the snapshot and the prompt", p0.sent[-1]["message"]["content"] == "<mozok-snapshot>\nтихо\n</mozok-snapshot>\n\nЩо сталося за ніч?")
d = e.describe()["items"][0]
check("the errand shows as running, with its chat and the next run a day later", d["running"] is True and d["chat"] == chat.meta["id"] and d["next"] == nxt + 86400
      and d["last"]["ok"] is True and Journal.rows[-1][1] == "errand.run" and Journal.rows[-1][2] is True)
check("the same tick does not run it twice", tick() == 0 and len(f.chats.chats) == 1)
clock[0] = nxt + 86400 + 1
keep_extra = ern.WAIT_EXTRA; ern.WAIT_EXTRA = 10 * 86400     # цей запуск «законно» довгий
check("while the previous run is still working there is no new one", tick() == 0 and len(f.chats.chats) == 1 and e.describe()["items"][0]["last"]["ok"] is None
      and e.describe()["items"][0]["last"]["chat"] == chat.meta["id"]
      and "ще працює" in e.describe()["items"][0]["last"]["note"] and e.problems() == [])
ern.WAIT_EXTRA = keep_extra
p0.stdout.put(fin()); settle(lambda: not chat.busy)
check("the finished run is news in the inbox", any(i["kind"] == "done" for i in f.chats.inbox()))
# три непрочитані підсумки — нового запуску немає; прочитані старі закриваються
for day in (2, 3):
    clock[0] = nxt + day * 86400 + 1; tick(); procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
check("up to three unread results are kept", len(f.chats.chats) == 3)
clock[0] = nxt + 4 * 86400 + 1; tick()
check("with three unread results there is no new run, and the errand says why", len(f.chats.chats) == 3 and "не прочитано" in e.describe()["items"][0]["last"]["note"]
      and e.problems() == [])
first, second = list(f.chats.chats.values())[:2]; first.mark_seen(first.seq)
clock[0] = nxt + 5 * 86400 + 1; tick()
check("a read run is closed and the next run happens", len(f.chats.chats) == 3 and first.meta["id"] not in f.chats.chats and e.describe()["items"][0]["running"] is True)
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
second.send("а детальніше?", "ui"); procs[-1].stdout.put(fin()); settle(lambda: not second.busy); second.mark_seen(second.seq)
clock[0] = nxt + 6 * 86400 + 1; tick()
check("a chat the owner continued is never closed: it is detached and stays an ordinary chat", second.meta["id"] in f.chats.chats and "errand" not in second.meta
      and second.meta["id"] not in json.loads((tmp / "errands.json").read_text(encoding="utf-8"))[0]["chats"] and len(f.chats.chats) == 4)
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
# пауза всього Mozok і пропущений час
Hold.on = True; clock[0] = nxt + 7 * 86400 + 1; n = len(procs)
check("while Mozok is on hold nothing starts and the run is not made up later", tick() == 0 and len(procs) == n and "на паузі" in e.describe()["items"][0]["last"]["note"])
Hold.on = False
check("after the hold the errand waits for its next time", tick() == 0 and len(procs) == n)
clock[0] = nxt + 9 * 86400 + ern.LATE_OK + 60
check("a run missed by many hours is skipped", tick() == 0 and len(procs) == n and "не працював" in e.describe()["items"][0]["last"]["note"]
      and e.describe()["items"][0]["next"] > clock[0])
# власна пауза, ручний запуск, помилки запуску
e.set_paused(eid, True); clock[0] += 5 * 86400
check("a paused errand does not run", tick() == 0 and e.describe()["items"][0]["paused"] is True)
e.set_paused(eid, False)
check("unpausing schedules the next run ahead, not at once", e.describe()["items"][0]["next"] > clock[0] and tick() == 0)
for cid in list(f.chats.chats): f.chats.close(cid)
got = e.run_now(eid, "ui")
check("run now opens a chat and returns it", got["chat"] in f.chats.chats and Journal.rows[-1][0] == "ui")
before = (dict(e.describe()["items"][0]["last"]), len(Journal.rows))
try: e.run_now(eid, "ui"); twice = False
except ef.ErrandError as x: twice = "ще працює" in str(x)
check("run now while it is running is refused with the reason, and the record of the real last run stays", twice
      and (e.describe()["items"][0]["last"], len(Journal.rows)) == before)
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
for cid in list(f.chats.chats): f.chats.close(cid)
f.chats.exe = lambda: ""
clock[0] = e.describe()["items"][0]["next"] + 1; tick()
d = e.describe()["items"][0]
check("a run that cannot start is recorded as failed and shown as a problem", d["last"]["ok"] is False and "Claude Code" in d["last"]["note"] and len(e.problems()) == 1
      and e.problems()[0]["id"] == "errand:" + eid and Journal.rows[-1][2] is False and f.chats.chats == {})
clock[0] += er.FAIL_SHOWN + 1
check("the problem does not hang for more than a day", e.problems() == [])
clock[0] -= er.FAIL_SHOWN + 1
f.chats.exe = lambda: "claude.exe"
def broken(argv, cwd):
    p = Proc(argv, cwd); p.write = lambda s: (_ for _ in ()).throw(OSError("pipe")); procs.append(p); return p
f.chats.spawn = broken
try: e.run_now(eid, "ui"); left = None
except ef.ErrandError: left = len(f.chats.chats)
check("a chat whose first message did not go through is not left behind empty", left == 0)
f.chats.spawn = spawn
e.run_now(eid, "ui")
check("a later good run clears the problem", e.problems() == [] and e.describe()["items"][0]["last"]["ok"] is True)
# черга, спільна стеля розмов, старт ядра, перезапуск посеред запуску
for cid in list(f.chats.chats): f.chats.close(cid)
ids = [e.save({**good, "title": f"Разом {i}"}, "ui")["id"] for i in range(4)]
e.set_paused(eid, True)
clock[0] = max(x["next"] for x in e.describe()["items"] if x["id"] in ids) + 1
n1 = tick()
check("of several errands due at once only two run, the rest keep their time and wait", n1 == ern.MAX_RUNNING and sum(c.busy for c in f.chats.chats.values()) == 2
      and sum(1 for x in e.describe()["items"] if x["id"] in ids and x["next"] <= clock[0]) == 2)
check("the waiting ones do not start while two are running", tick() == 0)
for p in procs[-2:]: p.stdout.put(fin())
settle(lambda: not any(c.busy for c in f.chats.chats.values()))
waiting = [x["id"] for x in e.describe()["items"] if x["id"] in ids and x["next"] <= clock[0]]
n2 = tick()
check("when the first two finish the next two start", n2 == 2 and len(f.chats.chats) == 4)
for p in procs[-2:]: p.stdout.put(fin())
settle(lambda: not any(c.busy for c in f.chats.chats.values()))
old_cap = ern.MAX_ERRAND_CHATS; ern.MAX_ERRAND_CHATS = 4
try: e.run_now(ids[0], "ui"); room = None
except ef.ErrandError as x: room = str(x)
check("errand chats never take more than their share of chat slots, and that is a skip, not a failure", room and "Забагато відкритих розмов" in room
      and len(f.chats.chats) == 4 and e.problems() == [])
ern.MAX_ERRAND_CHATS = old_cap
got = e.run_now(ids[0], "ui"); mid = f.chats.chats[got["chat"]]
f.chats.shutdown()                              # ядро перезапускають посеред ходу
e3 = er.Errands(f, log, path=tmp / "errands.json", now=lambda: clock[0])
check("right after a core start nothing runs yet", e3.tick() == 0)
e3._born -= ern.START_GRACE; e3.tick(); settle(lambda: not e3._starting, 6)
check("a run cut off by a restart leaves an error in its chat, so it reaches the inbox", mid.events[-1]["kind"] == "error" and "перезапуском" in mid.events[-1]["text"]
      and any(i["kind"] == "failed" and i["chat"] == mid.meta["id"] for i in f.chats.inbox()))
n_ev = len(mid.events); e3._recovered = False; e3.tick()
check("and only once", len(mid.events) == n_ev)
for i in ids: e.remove(i)
for cid in list(f.chats.chats): f.chats.close(cid)
e.set_paused(eid, False)
# два одночасні ручні запуски: одна розмова
import concurrent.futures as cf
def one(_):
    try: return e.run_now(eid, "ui")["chat"]
    except ef.ErrandError: return None
with cf.ThreadPoolExecutor(6) as ex: outs = list(ex.map(one, range(6)))
check("several run-now clicks at once open one chat", sum(1 for x in outs if x) == 1 and len(f.chats.chats) == 1)
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
# день переведення годинника: щоденний запуск — раз на календарний день
from aihome_cc import jobs as jb
day = time.mktime((2027, 10, 30, 7, 0, 0, 0, 0, -1))
seq = [day]
for _ in range(3): seq.append(jb._next_daily("07:00", seq[-1] + 1))
check("next daily run goes by the calendar, also across a clock change", [time.localtime(x)[2:5] for x in seq] == [(30, 7, 0), (31, 7, 0), (1, 7, 0), (2, 7, 0)])
# правка, межа кількості, видалення, перезапуск
row2 = e.save({**good, "id": eid, "title": "Огляд", "daily": None, "weekly": "sun 04:30", "budget": {"minutes": 5}}, "ui")
check("editing changes the schedule and recomputes the next run", row2["weekly"] == "sun 04:30" and "daily" not in row2 and time.localtime(row2["next"]).tm_wday == 6
      and row2["budget"] == {"minutes": 5} and len(e.describe()["items"]) == 1)
try: e.save({**good, "id": "nope"}, "ui"); unknown = False
except ef.ErrandError: unknown = True
check("editing an unknown errand is refused", unknown)
for i in range(er.MAX_ERRANDS - 1): e.save({**good, "title": f"Д{i}"}, "ui")
try: e.save(good, "ui"); over = False
except ef.ErrandError: over = True
check("the number of errands is capped", over and len(e.describe()["items"]) == er.MAX_ERRANDS)
e2 = er.Errands(f, log, path=tmp / "errands.json", now=lambda: clock[0])
check("errands survive a restart", len(e2.describe()["items"]) == er.MAX_ERRANDS and e2.describe()["items"][0]["weekly"] == "sun 04:30")
check("removing returns the title and forgets the errand", e.remove(eid) == "Огляд" and all(x["id"] != eid for x in e.describe()["items"]))
(tmp / "bad.json").write_text("{not json", encoding="utf-8")
check("a broken file means no errands, not a crash, and a copy is kept", er.Errands(f, log, path=tmp / "bad.json").describe()["items"] == []
      and [p.read_text(encoding="utf-8") for p in tmp.glob("bad.*.bad")] == ["{not json"])
(tmp / "part.json").write_text(json.dumps([{"id": "a1", "prompt": "p"}, {"id": "a2", "title": "Без розкладу", "prompt": "p"}, "junk",
    {"id": "a3", "title": "Ціле", "prompt": "p", "daily": "08:00", "cwd": str(tmp / "gone"), "budget": {"steps": 5}, "chats": "x"}]), encoding="utf-8")
e4 = er.Errands(f, log, path=tmp / "part.json", now=lambda: clock[0]); e4._born -= ern.START_GRACE
check("broken rows are dropped, good ones kept, and the schedule and state still work", [x["id"] for x in e4.describe()["items"]] == ["a3"] and e4.tick() == 0 and e4.problems() == []
      and len(list(tmp.glob("part.*.bad"))) == 1)
(tmp / "odd.json").write_text(json.dumps([{"id": "m1", "title": "Стара модель", "prompt": "p", "daily": "08:00", "model": "gone", "effort": "ultra",
    "last": "x", "next": float("nan"), "paused": "yes"}, {"id": "m1", "title": "Двійник", "prompt": "p", "daily": "09:00"}]), encoding="utf-8")
e5 = er.Errands(f, log, path=tmp / "odd.json", now=lambda: clock[0]); e5._born -= ern.START_GRACE
d5 = e5.describe()["items"]
check("an errand with a model that no longer exists stays, on defaults; odd fields and a duplicate id do not break the schedule",
      len(d5) == 1 and d5[0]["model"] == "" and d5[0]["effort"] == "" and d5[0]["last"] is None and e5.tick() == 0
      and e5.problems() == [] and isinstance(e5.describe()["items"][0]["next"], (int, float)))
# запис на диск не вдався: доручення не лишається «зайнятим» назавжди
for cid in list(f.chats.chats): f.chats.close(cid)
e6 = er.Errands(f, log, path=tmp / "disk.json", now=lambda: clock[0]); e6._born -= ern.START_GRACE
i6 = e6.save({**good, "title": "Диск"}, "ui")["id"]
real_save = e6._save
def broken(): raise OSError("диск повний")
e6._save = broken
clock[0] = e6.describe()["items"][0]["next"] + 1
n6 = e6.tick(); settle(lambda: not e6._starting, 6)
check("a failed write to disk neither stops the run nor leaves the errand claimed", n6 == 1 and not e6._starting and len(f.chats.chats) == 1)
e6._save = real_save
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
# запуск, що висить довше за бюджет часу з запасом, зупиняється з записом у розмові
got6 = e6.run_now(i6, "ui"); hung = f.chats.chats[got6["chat"]]
clock[0] += ef.DEFAULT_BUDGET["minutes"] * 60 + ern.WAIT_EXTRA - 60; e6.tick()
check("a long run within the allowance is left alone", hung.busy)
clock[0] += 120; e6.tick()
check("a run hanging past its time budget plus the allowance is stopped and reported", not hung.busy and hung.events[-1]["kind"] == "error"
      and "надто довго" in hung.events[-1]["text"] and any(i["kind"] == "failed" and i["chat"] == hung.meta["id"] for i in f.chats.inbox()))
# власник розмовляє у вчорашньому підсумку — це не «запуск триває»
old6 = [c for c in f.chats.chats.values() if c is not hung][0]
old6.send("розкажи докладніше", "ui")
clock[0] = e6.describe()["items"][0]["next"] + 1
n6 = e6.tick(); settle(lambda: not e6._starting, 6)
check("the owner talking in an old result chat does not block today's run", n6 == 1 and "errand" not in old6.meta and old6.busy)
procs[-2].stdout.put(fin()); procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
# пауза, поки запуск чекав свого потоку
e6.set_paused(i6, False); r6 = e6._get(i6)
with e6._lock: e6._starting.add(i6)
e6.set_paused(i6, True); n_chats = len(f.chats.chats); e6._run_quiet(r6)
check("an errand paused while its run was waiting to start does not run", len(f.chats.chats) == n_chats and not e6._starting)
e6.remove(i6)

# маршрути: уся дорога від запиту вікна до відповіді (жива перевірка 30.12 знайшла тут 500 на збереженні)
from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
for cid in list(f.chats.chats): f.chats.close(cid)
f.web = None; f.agents = None; f.errands = e6
api = TestClient(http_api.build_app(f, "T" * 40), base_url="http://127.0.0.1:8787"); H = {"Authorization": "Bearer " + "T" * 40}
post = lambda body: api.post("/api/v1/errands", json=body, headers=H)
check("route needs the token", api.get("/api/v1/errands").status_code == 401 and api.post("/api/v1/errands", json={"save": good}).status_code == 401)
r1 = post({"save": {**good, "title": "Через вікно"}}); r2 = post({"save": {**good, "title": "Щотижневе", "daily": None, "weekly": "mon 09:00"}})
ids = {x["title"]: x["id"] for x in r2.json().get("items", [])}
check("route: saving a daily and a weekly errand answers with the list and writes the schedule in words to the journal",
      r1.status_code == 200 and r2.status_code == 200 and set(ids) == {"Через вікно", "Щотижневе"}
      and "щодня о 07:05" in Journal.rows[-2][3] and "щотижня, пн о 09:00" in Journal.rows[-1][3])
check("route: a bad errand and an unknown action are 400 with a reason", post({"save": {**good, "budget": {"minutes": 0, "steps": 0}}}).status_code == 400
      and post({"nope": 1}).status_code == 400 and post({"run": "missing"}).status_code == 400 and post({"pause": {"id": "missing", "paused": True}}).status_code == 400)
rp = post({"pause": {"id": ids["Щотижневе"], "paused": True}})
check("route: pause", rp.status_code == 200 and [x["paused"] for x in rp.json()["items"] if x["id"] == ids["Щотижневе"]] == [True] and Journal.rows[-1][1] == "errand.pause")
rr = post({"run": ids["Через вікно"]})
check("route: run now opens the chat and names it", rr.status_code == 200 and rr.json()["opened"] in f.chats.chats and post({"run": ids["Через вікно"]}).status_code == 400)
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
rm = post({"remove": ids["Через вікно"]})
check("route: remove", rm.status_code == 200 and [x["title"] for x in rm.json()["items"]] == ["Щотижневе"] and api.get("/api/v1/errands", headers=H).json()["keep"] == ern.KEEP_CHATS)

# «Спитати агента про це» (AH-212): маршрут відкриває розмову з довідкою й одразу надсилає питання. Блок останній у файлі: підміняє стан і журнал.
from aihome_cc import ask_about
Journal.tail = lambda self, n=100: [{"ts": 5.5, "actor": "ui", "action": "jobs.run", "ok": False, "result": "копія не вдалась"}][:n]
ask_about.state_mod.build = lambda fac: {"groups": [{"id": "ha", "title": "Home Assistant", "state": "crit", "items": [
    {"id": "ha:z2m", "title": "Zigbee2MQTT не відповідає", "state": "crit", "detail": ""}, {"id": "ha:mqtt", "title": "MQTT мовчить", "state": "warn", "detail": ""}]}]}
f.chats.snapshot_fn = lambda: "<mozok-snapshot>\nзнімок\n</mozok-snapshot>"
about = lambda body, **kw: api.post("/api/v1/chats/about", json=body, headers=kw.get("headers", H))
n_procs = len(procs)
check("about: needs the token", about({"kind": "alert", "id": "ha:z2m"}, headers={}).status_code == 401)
n_j = len(Journal.rows)
ra = about({"kind": "alert", "id": "ha:z2m"})
ca = f.chats.chats.get(ra.json().get("opened", ""))
check("about: a problem opens a chat named after it, in manual mode with the home snapshot", ra.status_code == 200 and ca is not None and ca.meta["title"] == "Про: Zigbee2MQTT не відповідає"
      and ca.meta["mode"] == "manual" and ca.meta.get("snapshot") is True and ca.meta.get("about") == "alert:ha:z2m" and Journal.rows[-1][1] == "chats.about")
settle(lambda: len(procs) > n_procs and procs[-1].sent)
said = procs[-1].sent[-1]["message"]["content"] if len(procs) > n_procs else ""
check("about: the agent gets the snapshot, then the framed briefing, then the owner's ask", isinstance(said, str)
      and -1 < said.find("<mozok-snapshot>") < said.find("<mozok-context>") < said.find("Zigbee2MQTT не відповідає") < said.find("</mozok-context>\n\nВласник натиснув"))
ue = [e for e in ca.view(0)["events"] if e["kind"] == "user"]
check("about: in the feed the person's bubble is only the ask; the briefing is a separate field set by the core", len(ue) == 1 and ue[0]["text"].startswith("Власник натиснув")
      and "mozok-context" not in ue[0]["text"] and ue[0]["context"].startswith("<mozok-context>") and ue[0]["by"] == "ui")
n_sent = len(procs[-1].sent); n_c = len(f.chats.chats)
rb = about({"kind": "alert", "id": "ha:z2m"})
check("about: asking about the same problem again opens the same chat — no new chat, no second question, no journal row", rb.status_code == 200 and rb.json()["opened"] == ca.meta["id"]
      and len(f.chats.chats) == n_c and len(procs[-1].sent) == n_sent and len(Journal.rows) == n_j + 1)
procs[-1].stdout.put(fin()); settle(lambda: not ca.busy)
ca.send("звичайне повідомлення <mozok-context>не довідка</mozok-context>", "web:Планшет")
check("about: an ordinary message never gets the briefing field, whatever its text", "context" not in [e for e in ca.view(0)["events"] if e["kind"] == "user"][-1])
procs[-1].stdout.put(fin()); settle(lambda: not ca.busy)
rj = about({"kind": "journal", "id": "5.5"})
check("about: a journal entry works by its time", rj.status_code == 200 and f.chats.chats[rj.json()["opened"]].meta["title"] == "Про: копія не вдалась")
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
re_ = api.post("/api/v1/chats/about?lang=en", json={"kind": "alert", "id": "ha:mqtt"}, headers=H)
settle(lambda: procs[-1].sent)
check("about: with the English interface the ask is English", re_.status_code == 200 and "The owner pressed" in procs[-1].sent[-1]["message"]["content"])
procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f.chats.chats.values()))
n_chats = len(f.chats.chats)
check("about: a problem that is gone, an unknown kind and junk are a plain 400 and open nothing", all(about(b).status_code == 400 for b in
      ({"kind": "alert", "id": "ha:gone"}, {"kind": "exec", "id": "x"}, {"kind": "group", "id": "ha"}, {"kind": "journal", "id": "x"}, {"kind": ["alert"], "id": "ha:z2m"}, {"kind": "alert", "id": {"a": 1}}, {"kind": "alert", "id": True}, {}))
      and api.post("/api/v1/chats/about", content=b"[1]", headers=H).status_code == 400
      and api.post("/api/v1/chats/about", content=b'{"kind":"journal","id":1e999}', headers=H).status_code == 400 and len(f.chats.chats) == n_chats)
for cid in [c for c, x in f.chats.chats.items() if x.meta.get("about") == "alert:ha:z2m"]: f.chats.close(cid)
n_chats = len(f.chats.chats)
real_send = ch.Chat.send
def no_send(self, *a, **k): raise ch.ChatError("не вийшло")
ch.Chat.send = no_send
check("about: if the question cannot be sent, no empty chat is left behind", about({"kind": "alert", "id": "ha:z2m"}).status_code == 400 and len(f.chats.chats) == n_chats)
ch.Chat.send = real_send
real_exe = f.chats.exe; f.chats.exe = lambda: None
check("about: without Claude Code it is a refusal with a reason and no chat", about({"kind": "alert", "id": "ha:z2m"}).status_code == 400 and len(f.chats.chats) == n_chats)
f.chats.exe = real_exe
old_max = ch.MAX_CHATS; ch.MAX_CHATS = n_chats + 1
check("about: the last free chat slot is left for scheduled errands", about({"kind": "alert", "id": "ha:z2m"}).status_code == 400 and len(f.chats.chats) == n_chats)
ch.MAX_CHATS = old_max
p0 = ch.Chat(f.chats, {"id": "00000000-0000-0000-0000-000000000000", "title": 'x" & calc & "y', "cwd": ".", "mode": "manual"})
try: nm = p0.argv(); nm = nm[nm.index("--name") + 1]
except Exception as e: nm = '"' + repr(e)
check("a chat name goes to the command line without shell characters", not set(nm) & set('"&|^%!<>`') and "calc" in nm)

# ---- AH-295: дозвіл, даний у розмові доручення, діє в наступних запусках ----
tmp7 = pathlib.Path(tempfile.mkdtemp())
class Conf:
    def __init__(self): self.d = {}
    def get(self, k, d=None): return self.d.get(k, d)
    def set(self, k, v): self.d[k] = v
class F7:
    journal = Journal(); lifecycle = Hold(); config = Conf()
f7 = F7()
f7.chats = ch.ChatRegistry(log, state=tmp7, exe=lambda: "claude.exe", spawn=spawn, reaper=False, now=lambda: clock[0])
f7.chats.snapshot_fn = lambda: ""
e7 = er.Errands(f7, log, path=tmp7 / "errands.json", now=lambda: clock[0]); e7._born -= ern.START_GRACE
f7.chats.on_rule = e7.rule_changed
def run7(eid):
    for old in list(f7.chats.chats.values()): old.mark_seen(old.seq)      # прочитано: місце для нового запуску
    c = f7.chats.chats[e7.run_now(eid, "ui")["chat"]]
    return c
def done7():
    procs[-1].stdout.put(fin()); settle(lambda: not any(c.busy for c in f7.chats.chats.values()))
a7 = e7.save({**good, "title": "A", "cwd": str(tmp7)}, "ui")["id"]; b7 = e7.save({**good, "title": "B", "cwd": str(tmp7)}, "ui")["id"]
c1 = run7(a7)
check("a new errand starts its run with no permissions", not c1.meta.get("allow") and e7.describe()["allow_policy"] == "errand")
with c1.lock: c1.meta["allow"] = ["Bash: x"]
f7.chats.rule_changed(c1, "Bash: x", True)       # те, що робить розмова, коли власник натиснув «Завжди дозволяти»
row = lambda i: next(x for x in e7.describe()["items"] if x["id"] == i)
check("«always allow» in an errand chat is remembered in the errand itself, with a journal line", row(a7)["allow"] == ["Bash: x"] and Journal.rows[-1][1] == "errand.allow" and row(b7)["allow"] == [])
done7(); c2 = run7(a7)
check("the next run of that errand starts with it", c2.meta.get("allow") == ["Bash: x"])
done7(); cb = run7(b7)
check("…and another errand does not get it", not cb.meta.get("allow"))
done7()
e8 = er.Errands(f7, log, path=tmp7 / "errands.json", now=lambda: clock[0])
check("the permission survives a restart of the core", next(x for x in e8.describe()["items"] if x["id"] == a7)["allow"] == ["Bash: x"])
c2.forget("Bash: x")
check("removing the rule in the chat header removes it from the errand too", row(a7)["allow"] == [])
with c2.lock: c2.meta["allow"] = ["Bash: x", "Edit"]
f7.chats.rule_changed(c2, "Bash: x", True); f7.chats.rule_changed(c2, "Edit", True)
title = e7.forget(a7, "Bash: x")
check("removing it on the errand card removes it from the errand and from its live chats", title == "A" and row(a7)["allow"] == ["Edit"] and c2.meta.get("allow") == ["Edit"])
try: e7.forget(a7, "Bash: x"); nope = False
except ef.ErrandError: nope = True
check("…a permission that is not there cannot be removed", nope)
same = e7.save({**good, "id": a7, "title": "A2", "cwd": str(tmp7), "daily": "08:00"}, "ui")
check("renaming or rescheduling keeps the permissions", row(a7)["allow"] == ["Edit"] and "allow_reset" not in same)
other = e7.save({**good, "id": a7, "title": "A2", "cwd": str(tmp7), "prompt": "Зроби щось зовсім інше"}, "ui")
check("another task is another errand: the permissions start anew", row(a7)["allow"] == [] and other.get("allow_reset") is True)
# розмова, від'єднана від доручення, на нього не впливає
c2.meta.pop("errand", None); f7.chats.rule_changed(c2, "Write", True)
check("a chat detached from the errand no longer changes it", row(a7)["allow"] == [])
# «лише в цьому запуску»
try: e7.set_policy("anything"); badp = False
except ef.ErrandError: badp = True
check("an unknown policy value is refused", badp)
e7.set_policy("run")
for cid in list(f7.chats.chats): f7.chats.close(cid)
cr = run7(b7); f7.chats.rule_changed(cr, "Bash: x", True)
check("policy «this run only»: nothing is remembered", row(b7)["allow"] == [] and e7.describe()["allow_policy"] == "run")
e7._get(b7)["allow"] = ["Bash: x"]; e7.set_policy("run")
check("switching to «this run only» drops what was remembered", row(b7)["allow"] == [])
e7._get(b7)["allow"] = ["Bash: x"]; done7(); cr2 = run7(b7)
check("…and what was remembered before is not handed to a new run", not cr2.meta.get("allow"))
done7(); e7._get(b7)["allow"] = []; e7.set_policy("errand")

# справжній шлях: запит агента -> відповідь власника -> запис у дорученні -> наступний запуск не питає
def ask7(c, tool, inp, **answer):
    got = {}
    th = threading.Thread(target=lambda: got.update(c.ask(tool, inp, None)), daemon=True); th.start()
    settle(lambda: c.pending or not th.is_alive())
    if answer and c.pending:
        c.answer(next(k for k, p in c.pending.items() if not p["done"]), True, "", "web:Телефон", **answer)
    th.join(6)
    return got
cn = run7(b7)
ask7(cn, "PowerShell", {"command": "x"}, minutes=60)
check("«for an hour» stays in the chat", "PowerShell" in cn.meta["allow_until"] and row(b7)["allow"] == [])
ask7(cn, "Bash", {"command": "x"}, always=True)
check("the owner's real answer «always» lands in the errand, signed by the device that gave it", row(b7)["allow"] == ["Bash: x"] and Journal.rows[-1][:2] == ("web:Телефон", "errand.allow"))
done7(); cm = run7(b7)
check("…but another command does", ask7(cm, "Bash", {"command": "y"}, minutes=1).get("allow") is True and cm.meta["allow_until"].pop("Bash", None))
check("the next run does not ask for it", ask7(cm, "Bash", {"command": "x"}).get("allow") is True and not cm.pending)
cm.meta["allow_until"] = {"Edit": clock[0] + 600}; e7._get(b7)["allow"] = ["Bash: x", "Edit"]
cm.forget("Edit")
check("removing an hourly permission leaves the errand's own one", row(b7)["allow"] == ["Bash: x", "Edit"])
e7._get(b7)["allow"] = ["Bash: x"]
e7.save({**good, "id": b7, "title": "B", "cwd": (str(tmp7).upper() if os.name == "nt" else str(tmp7)) + "/"}, "ui")
check("the same folder spelled differently is the same task", row(b7)["allow"] == ["Bash: x"])
e7.save({**good, "id": b7, "title": "B", "cwd": str(tmp7), "prompt": "Інше"}, "ui")
f7.chats.rule_changed(cm, "Bash: x", True)
check("a run of the old task cannot give permissions to the new one", row(b7)["allow"] == [])
done7(); co = run7(b7); done7()
co.send("а ще ось це", "ui"); f7.chats.rule_changed(co, "WebFetch", True)
check("once the owner wrote in the chat it no longer feeds the errand, without waiting for the schedule", co.meta.get("errand") == b7 and row(b7)["allow"] == [])
done7(); cq = run7(b7)
real_save = e7._save
def broken(): raise OSError("disk full")
e7._save = broken; f7.chats.rule_changed(cq, "Bash: x", True); e7._save = real_save
check("a permission that could not be saved is not promised", row(b7)["allow"] == [] and Journal.rows[-1][2] is False)
for i in range(ea.MAX_ALLOW + 5): f7.chats.rule_changed(cq, f"T{i:02}", True)
check("the list is capped, and the journal says it is full", len(row(b7)["allow"]) == ea.MAX_ALLOW and Journal.rows[-1][2] is False and "повний" in Journal.rows[-1][3])
done7()

# печатка: дозвіл, дописаний у файл не через Mozok, не діє
from aihome_cc import seal as sl
class Vault:
    def __init__(self): self.d = {}; self.down = False
    def get_password(self, s, u):
        if self.down: raise RuntimeError("down")
        return self.d.get((s, u))
    def set_password(self, s, u, v): self.d[(s, u)] = v
vault = Vault(); sf = tmp7 / "sealed.json"
def se(): return er.Errands(f7, log, path=sf, now=lambda: clock[0], seal=sl.Seal(None, lambda: vault, "T", home="h"))
s1 = se(); sid = s1.save({**good, "title": "S", "cwd": str(tmp7)}, "ui")["id"]
allow_of = lambda e: next(x for x in e.describe()["items"] if x["id"] == sid)["allow"]
def edit_file(fn):
    d = json.loads(sf.read_text(encoding="utf-8")); fn(d[0]); sf.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
edit_file(lambda r: r.update(allow=["Bash: x"])); s2 = se()
check("a permission written into the file behind Mozok's back is dropped, with a journal line", allow_of(s2) == [] and s2.notes and s2.notes[0][:2] == ("errand.allow.unsigned", False))
s3 = se(); check("…once: the next start is quiet", not s3.notes and allow_of(s3) == [])
s3._get(sid)["allow"] = ["Bash: x"]; s3._save(); s4 = se()
check("a permission saved by Mozok survives a restart", allow_of(s4) == ["Bash: x"] and not s4.notes)
edit_file(lambda r: r.update(prompt="зроби інше")); s5 = se()
check("a swapped prompt loses the permission given to the old one", allow_of(s5) == [] and s5.notes)
s5._get(sid)["allow"] = ["Bash: x"]; vault.down = True
try: s5._save(); down = False
except ef.ErrandError: down = True
vault.down = False
check("the password store gone in the middle: nothing is written", down and "Bash: x" not in sf.read_text(encoding="utf-8"))
# сховище мовчить на старті: підкладене не отримає печатки, коли воно повернеться
s5._save(); edit_file(lambda r: r.update(allow=["Bash: x", "PowerShell"])); vault.down = True; sd = se(); vault.down = False
sd.set_paused(sid, True)
check("a list nobody could check at start is checked before its first seal", allow_of(sd) == [] and Journal.rows[-1][1] == "errand.allow.unsigned" and allow_of(se()) == [])
edit_file(lambda r: r.update(allow=["PowerShell"])); vault.down = True; sf2 = se(); vault.down = False
sf2.path = tmp7 / "nodir2.json"; sf2.path.mkdir()
try: sf2.set_paused(sid, False); lost = False
except ef.ErrandError: lost = True
check("…and a failed write does not bring the dropped list back", lost and allow_of(sf2) == [])
sf2.set_policy("run"); check("with nothing to drop, a broken disk does not keep the looser policy", sf2.policy() == "run"); sf2.set_policy("errand")
sd._get(sid)["allow"] = ["Bash: x"]; sd._sealed = None; sd._save(); vault.down = True; sk = se(); vault.down = False; sk.set_paused(sid, False)
check("…and a genuine one stays", allow_of(sk) == ["Bash: x"] and allow_of(se()) == ["Bash: x"])
# невдалий запис: зміни або немає зовсім, або про це сказано
vault.down = True
def fails(fn):
    try: fn(); return False
    except ef.ErrandError: return True
check("«this run only» that could not be saved changes nothing", fails(lambda: sk.set_policy("run")) and allow_of(sk) == ["Bash: x"] and sk.policy() == "errand")
check("…neither does a new task or a removal", fails(lambda: sk.save({**good, "id": sid, "title": "S", "cwd": str(tmp7), "prompt": "X"}, "ui")) and fails(lambda: sk.remove(sid))
      and allow_of(sk) == ["Bash: x"] and sk._get(sid)["prompt"] != "X")
class Talk: meta = {"errand": sid, "id": "t"}; events = []
sk.rule_changed(Talk(), "Bash: x", False)
check("a removed permission stops at once, and the journal says it was not written", allow_of(sk) == [] and Journal.rows[-1][2] is False)
vault.down = False; sk._save()
sk._get(sid)["allow"] = ["Bash: x"]; sk._save(); real_path = sk.path
sk.path = tmp7 / "nodir.json"; (tmp7 / "nodir.json").mkdir()
check("a disk error is an error with words, and the seal still knows the old content", fails(lambda: sk.forget(sid, "Bash: x")) and allow_of(sk) == ["Bash: x"] and allow_of(se()) == ["Bash: x"])
sk.path = real_path
# AH-324: загальний дозвіл на командний рядок, даний і запечатаний попередньою версією, після оновлення не діє; решта лишається
s2w = se(); s2w._get(sid)["allow"] = ["Bash", "Edit", "PowerShell: ls"]; s2w._save(); sw = se()
check("a whole-shell permission of the previous version is dropped, the others stay, the journal says so", allow_of(sw) == ["Edit", "PowerShell: ls"]
      and [n[:2] for n in sw.notes] == [("errand.allow", True)] and "будь-яку команду" in sw.notes[0][2])
quiet = se(); check("…once: the next start is quiet and the seal fits", not quiet.notes and allow_of(quiet) == ["Edit", "PowerShell: ls"])
quiet._get(sid)["allow"] = ["Bash", "Edit"]; quiet._save(); vault.down = True; dark = se(); vault.down = False
check("the password store silent at start: the wide one is off at once", allow_of(dark) == ["Edit"]); after = se()
check("…and the file still fits its seal", allow_of(after) == ["Edit"] and [n[0] for n in after.notes] == ["errand.allow"])
edit_file(lambda r: r.update(allow=["Bash: evil"])); vault.down = True; late = se(); vault.down = False
got_chat = f7.chats.chats[late.run_now(sid, "ui")["chat"]]
check("a permission nobody signed does not reach a run when the store was silent only at start", not got_chat.meta.get("allow") and allow_of(late) == [])
done7()
edit_file(lambda r: r.update(allow="Bash: x")); s6 = se()
check("a malformed list is no list", allow_of(s6) == [])
from aihome_cc import i18n
for uk in (ea.ALLOW_CHANGED, "Доручення «A»: дозвіл на Bash не запам'ятався, наступний запуск спитає знову", "Доручення «A»: дозвіл на Bash знято, але не записано; після перезапуску Mozok перевірте його на картці доручення", "Доручення: дозвіл, даний у розмові, діє лише в цьому запуску; запам'ятані дозволи скинуто"):
    check("English for: " + uk[:30], i18n.tr(uk, "en") != uk)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
