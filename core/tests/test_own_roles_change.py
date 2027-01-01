"""Власну роль змінюють, поки нею користуються (AH-302): гонка із запуском, сталі дозволи, знімок дому, зіпсований і зайнятий файл, рівні доступу."""
import json, logging, pathlib, tempfile, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_guard as g, agent_roles as ro, chats as ch, errands as er, i18n, own_roles as own, role_store as rs, seal as sl, web_access as wa

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)
def refused(fn, *a, part="", **k):
    try: fn(*a, **k); return False
    except (rs.AgentError, ValueError) as e: return part in str(e)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp, cwd = pathlib.Path(tempfile.mkdtemp()), tempfile.mkdtemp()
class Journal:
    def __init__(s): s.rows = []
    def add(s, who, action, good, text, params=None): s.rows.append((action, good, text, params))
    def tail(s, n=100): return [{"ts": 1, "actor": "ui", "action": a, "ok": o, "result": t, "params": p or {}} for a, o, t, p in s.rows][::-1]
def facade(): return types.SimpleNamespace(journal=Journal(), chats=None, errands=None, agents_on=True, web=None, agents=None, lifecycle=types.SimpleNamespace(closing=None),
                                           telegram=None, config=types.SimpleNamespace(get=lambda k, d=None: d, set=lambda k, v: None))
BASE = {"title": "Світло", "note": "", "text": "", "areas": {"home": "act"}, "cli": ["files", "shell"], "ask": False}
LESS = {**BASE, "areas": {"network": "read"}, "cli": ["files"]}
class Proc:
    pid = 1
    def __init__(s): s.sent, s.dead = [], None; s.stdin = types.SimpleNamespace(write=s.sent.append, flush=lambda: None, close=lambda: None); s.stdout, s.stderr = s.silent(), iter(())
    def silent(s):
        while s.dead is None: time.sleep(0.01)
        yield from ()
    def poll(s): return s.dead
    def kill(s): s.dead = 0
    terminate = kill
    def wait(s, timeout=None): return 0
f = facade(); S = f.roles = rs.RoleStore(f, log, path=tmp / "a.json"); R = S.save(BASE)["id"]
procs, during = [], []
def spawn(argv, cwd):
    for fn in during: fn()
    procs.append(Proc()); return procs[-1]
reg = f.chats = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude"); reg.spawn = spawn
e = f.errands = er.Errands(f, log, path=tmp / "e.json"); e.save({"title": "Ніч", "prompt": "п", "daily": "07:00", "cwd": cwd, "role": R}, "ui")

# ---- гонка із запуском ----
c = reg.create("Огляд", cwd, role=R)
during[:] = [lambda: S.save({**LESS, "id": R})]
check("the role changed while the agent was starting: it does not go on with the old one", refused(c.send, "привіт", "ui") and procs[-1].dead is not None and not c.alive() and not c.busy)
S.save({**BASE, "id": R}); during[:] = [lambda: S.save({**BASE, "id": R, "text": "інші слова"})]
check("…nor with the old words", refused(c.send, "привіт", "ui") and not c.alive()); during.clear()
idle, S._idle = S._idle, lambda rid: None; c.send("привіт", "ui"); busy = c.busy and c.alive(); S.save({**LESS, "id": R}); S._idle = idle
check("a turn that began in between is stopped, and the chat says why", busy and not c.alive() and any("хід зупинено" in str(x.get("text")) for x in c.events))
c.send("ще", "ui"); c.busy = False; S.save({**BASE, "id": R}); check("an idle chat says so too", not c.alive() and c.events[-1]["kind"] == "note" and "продовжить із новою" in c.events[-1]["text"])

# ---- сталі дозволи ----
def give(): c.meta.update(allow=["Bash(git pull)"], allow_until={"Edit": time.time() + 600}); e._items[0]["allow"] = ["Bash(git pull)"]
have = lambda: [bool(c.meta.get("allow")), bool(c.meta.get("allow_until")), bool(e._items[0].get("allow"))]      # noqa: E731
give(); S.save({**BASE, "id": R, "title": "Лампи", "text": "слова"}); check("another name or other words keep the permissions", have() == [True] * 3)
for name, change in {"areas": {"areas": {"home": "read"}}, "tools": {"cli": ["files"]}, "asking": {"ask": True}}.items():
    S.save({**BASE, "id": R}); give(); S.save({**BASE, "id": R, **change}); gone = have() == [False] * 3; S.save({**BASE, "id": R})
    check(f"other {name}: the permissions are gone and do not come back", gone and have() == [False] * 3)
check("…on the disk as well", "git pull" not in reg.file.read_text(encoding="utf-8") and "git pull" not in e.path.read_text(encoding="utf-8"))
give(); keep = e._save
def broken(*a, **k): raise OSError("диск")
e._save = broken; said = refused(S.save, {**LESS, "id": R}, part="не знято"); e._save = keep
check("they could not be removed: the role stays as it was", said and own.find(R)["cli"] == BASE["cli"] and have()[:2] == [True] * 2)

# ---- знімок дому ----
reg.snapshot_fn = lambda: "СТАН ДОМУ"; n = reg.create("Знімок", cwd, role=R, snapshot=True); S.save({**LESS, "id": R}); n.send("що вдома", "ui")
check("the home was taken from the role before the first message: no snapshot of it", "СТАН ДОМУ" not in "".join(procs[-1].sent) and procs[-1].sent); n.stop()
S.save({**BASE, "id": R}); n = reg.create("Знімок", cwd, role=R, snapshot=True); n.send("що вдома", "ui"); check("…and with the home it is there", "СТАН ДОМУ" in "".join(procs[-1].sent)); n.stop()

# ---- що роль має ----
can = lambda areas, tool: own.has_tool({**BASE, "areas": areas}, tool, False)      # noqa: E731
check("looking is reading, though the owner is asked about every picture", can({"home": "read"}, "camera_look") and can({"home": "read"}, "dashboard_look") and not can({"home": "read"}, "ha_call") and not can({"network": "act"}, "camera_look"))
check("pausing checks belongs to Mozok", can({"mozok": "act"}, "check_set") and not can({"home": "act"}, "check_set"))
S.save({**BASE, "id": R, "ask": True}); check("reading the output of an allowed command is not asked about", ro.cli_asks(R, "Bash") and not any(ro.cli_asks(R, t) for t in ("BashOutput", "TaskOutput", "TaskStop", "KillShell")))

# ---- ролі немає ----
S.remove(S.save({**BASE, "title": "Зайва"})["id"]); own.publish([]); check("a missing role of one's own is explained as such, in a chat and in an errand", refused(c.send, "привіт", "ui", part="Агенти → Ролі") and any("Агенти → Ролі" in x["detail"] for x in e.problems()))
S.verify(True); own.publish(S._rows)
listed = i18n.localize({"roles": [{"id": R, "title": "Дошка", "note": "Мережа", "own": True, "cli": [], "snapshot": True}, {"id": "maker", "title": "Майстер", "note": "", "snapshot": True}]}, "en")["roles"]
check("the owner's words are not translated in the lists", listed[0]["title"] == "Дошка" and listed[0]["note"] == "Мережа" and listed[1]["title"] == "Maker")

# ---- файл ----
class Ring:
    d = {}
    def get_password(s, a, b): return s.d.get((a, b))
    def set_password(s, a, b, v): s.d[(a, b)] = v
ring, d = Ring(), tmp / "s"; d.mkdir(); seal = lambda: sl.Seal(None, lambda: ring, "T", home=str(d)); path = d / "r.json"      # noqa: E731
start = lambda: rs.RoleStore(facade(), log, path=path, seal=seal())      # noqa: E731
A = start(); rid = A.save(BASE)["id"]; good = path.read_text(encoding="utf-8")
real, pathlib.Path.read_text = pathlib.Path.read_text, lambda s, *a, **k: broken() if s == path else real(s, *a, **k)
slow, rs.EVERY = rs.EVERY, 0.05
try: B = start(); info = B.describe(); stuck = refused(B.save, {**BASE, "title": "Інша"}, part="не читається"); B.accept()
finally: pathlib.Path.read_text = real
check("a file that is busy is not a changed one: nothing works, nothing is wiped", info["detail"] == rs.BUSY and not info["changed"] and stuck and path.read_text(encoding="utf-8") == good)
for _ in range(100):
    if own.known(rid): break
    time.sleep(0.05)
check("…and it is read again by itself", own.known(rid) and not B.problem); rs.EVERY = slow
for bad in ('[{"title":"\\ud800"}]', "[" * 50000, '{"a":1}', "null", json.dumps([{k: v for k, v in json.loads(good)[0].items() if k != "text"}])):
    path.write_text(bad, encoding="utf-8"); B = start(); check(f"a spoilt file does not stop the core: {bad[:25]}", B.describe()["changed"] and not own.listed())
B.accept(); check("what was thrown away stays next to it", path.with_suffix(".bad").exists() and json.loads(path.read_text(encoding="utf-8")) == [])
B = start(); rid = B.save(BASE)["id"]; write, pathlib.Path.replace = pathlib.Path.replace, broken
try: said = refused(B.save, {**BASE, "id": rid, "title": "Не запишеться"}, part="не записалась")
finally: pathlib.Path.replace = write
check("a failed write gives the seal back: the old file is still trusted", said and own.find(rid)["title"] == "Світло" and start().describe()["own_roles"][0]["title"] == "Світло")
check("the hook's file cannot be edited by an agent", any(x.endswith("/own_roles.py") for x in g._SELF))

# ---- окремий користувач агентів (Linux) ----
from aihome_cc.agent_place import helper
keep, helper.guard_works = helper.guard_works, lambda: None
try: helper.guard("c1", "", ro.wire(rid)); passed = True
except ValueError: passed = False
check("the agents' own user takes a role by its definition, not an unknown one", passed and refused(helper.guard, "c1", "", "own-00000000", part="роль")); helper.guard_works = keep

# ---- рівні ----
from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
f = facade(); f.roles = rs.RoleStore(f, log, path=tmp / "h.json"); w = f.web = wa.WebAccess(log, tmp / "w.json", tmp / "ws.json"); w.configure(True)
app = http_api.build_app(f, "SHELLTOKEN" * 4, lan=True); got = {}
for level in ("view", "act", "full"):
    c = TestClient(app, base_url="http://192.168.1.2:8790", client=("192.168.1.50", 5555)); c.post("/api/v1/web/pair", json={"code": w.new_code(level)["code"], "name": level})
    got[level] = c.get("/api/v1/roles").status_code, c.post("/api/v1/roles", json={"save": {**BASE, "title": level}}).status_code
    if level == "full": full = c.post("/api/v1/roles", json={"save": {**LESS, "id": own.listed()[0]["id"]}}); rows = c.get("/api/v1/journal").json()["entries"]
    else: f.journal.add("ui", "roles.save", True, "Роль агентів «Х»: збережено"); hidden = not [x for x in c.get("/api/v1/journal").json()["entries"] if x["action"].startswith("roles.")]; got[level] += (hidden,); f.journal.rows.clear()
check("only a device with the full level sees and changes roles, or reads about them", got["view"] == got["act"] == (403, 403, True) and got["full"] == (200, 200) or print(got))
check("the journal says what the role could before and can now", rows[0]["params"] == {"was": "home:act files shell", "now": "network:read files"} or print(rows[0]))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
