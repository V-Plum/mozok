"""Сховище паролів мовчало на старті, а потім ожило (AH-332): підкинуте у файл не діє й не дістає печатки, своє — лишається."""
import json, logging, pathlib, tempfile, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import adapt, file_seal, seal as sl, standing_rules as sr, web_access as wa, web_tls as wt
from aihome_cc import plugins as pl, protect as pr, tg_approve as tg

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp())


class Ring:
    def __init__(s): s.d, s.down, s.asked = {}, False, 0
    def get_password(s, a, b):
        s.asked += 1
        if s.down: raise RuntimeError("down")
        return s.d.get((a, b))
    def set_password(s, a, b, v):
        if s.down: raise RuntimeError("down")
        s.d[(a, b)] = v


class Journal:
    def __init__(s): s.rows = []
    def add(s, who, action, good, text, *_a, **_k): s.rows.append((action, good))
    def said(s, action, good=False): return (action, good) in s.rows


class Home:
    """Одна тека даних: сховище й файл; seal() — новий запуск ядра."""
    def __init__(s, name): s.ring, s.dir = Ring(), tmp / name; s.dir.mkdir()
    def seal(s): return sl.Seal(None, lambda: s.ring, "T", home=str(s.dir))


def facade(): return types.SimpleNamespace(journal=Journal(), config=types.SimpleNamespace(get=lambda k, d=None: d, set=lambda k, v: None))
def rows(p): return json.loads(p.read_text(encoding="utf-8"))
def put(p, v): p.write_text(json.dumps(v), encoding="utf-8")

# ---- сама печатка файла ----
h, t = Home("unit"), [100.0]
s = h.seal(); s.stamp("x", b"1"); h.ring.down = True
f = file_seal.FileSeal(h.seal(), "x", clock=lambda: t[0])
check("the store is silent: the answer is off and the question stays open", f.check(b"1") == "off" and f.waiting and f.again(True) is None and f.stamp(b"2") is None)
h.ring.down = False; n = h.ring.asked
check("reading does not bother the store more often than once in a while", f.again() is None and h.ring.asked == n)
t[0] += file_seal.EVERY
check("then it answers, exactly once", f.again() == "ok" and not f.waiting and f.again(True) is None)
check("and from now on a seal is a seal", f.stamp(b"2") and h.seal().check("x", b"2") == "ok")
h.ring.down = True; s = h.seal(); f = file_seal.FileSeal(s, "x"); f.check(b"evil"); h.ring.down = False; s.macs()
try: f.stamp(b"evil"); said = False
except sl.SealDown: said = True
check("the store woke up for somebody else: what nobody checked gets no seal, and no file without one", said and h.seal().check("x", b"2") == "ok")
h.ring.down = True; check("a missing file and a silent store: not known, not «never existed»", h.seal().missing("x") is None)
h.ring.down = False; check("…and known when it answers", h.seal().missing("x") is True and h.seal().missing("y") is False)
h = Home("unit2"); h.seal().stamp("x", b"1"); h.ring.down = True; t[0] = 0.0
f = file_seal.FileSeal(h.seal(), "x", clock=lambda: t[0]); f.check(b"1"); h.ring.down = False; f.owe(); f._ask = None
check("a write that failed is asked for again, once, not at once", f.waiting and f.again() is None and (t.__setitem__(0, 99.0) or f.again()) == file_seal.REDO and f.again(True) is None)
real_run = file_seal.Background._run
file_seal.Background._run = lambda _s, work: work()      # фонова звірка — тут-таки; справжній потік перевірено окремо нижче
file_seal.EVERY = 0                        # далі кожне читання питає сховище

# ---- сталі дозволи агентів ----
RULE, OWN = ({"key": k, "title": "Д", "target": "ц"} for k in ("action:a", "action:own"))
EVIL = {"key": "ha:call:lock.unlock:lock.front", "title": "x", "target": "y", "by": "ui", "created": 1}
def rules_home(name, tamper=True):
    h = Home(name); h.f = h.dir / "r.json"; h.start = lambda: sr.Rules(h.f, seal=h.seal())
    h.start().add(RULE, "ui")
    if tamper: put(h.f, rows(h.f) + [EVIL])
    h.ring.down = True
    return h
h = rules_home("r1"); r = h.start()
check("rules: with a silent store the file is taken as before", r.has(EVIL["key"]) and not r.changed)
h.ring.down = False; r.add(OWN, "ui")
check("rules: the store is back, the owner's grant does not seal the planted one", [x["key"] for x in r.list()] == ["action:own"] and [x[0] for x in r.notes] == ["mcp.rules.unsigned"])
n = h.start(); check("rules: nor does it come back after a restart", not n.changed and [x["key"] for x in n.list()] == ["action:own"])
h = rules_home("r2"); r = h.start(); r.tell = lambda *a: told.append(a[0]); told = []; r.add(OWN, "ui"); h.ring.down = False
check("rules: a mere question is enough to notice, what the owner gave meanwhile stays", not r.has(EVIL["key"]) and r.has("action:own") and r.changed and told == ["mcp.rules.unsigned"]
      and not h.start().changed)
h = rules_home("r3"); r = h.start(); h.ring.down = False
check("rules: nothing of the owner's: the changed file is left as it is, every start says so", r.list() == [] and r.changed and h.start().changed)
h = rules_home("r4", tamper=False); r = h.start(); r.add(OWN, "ui"); h.ring.down = False
check("rules: an honest file changed while the store was silent gets its seal", r.has("action:a") and not r.changed and r.notes == [] and [x["key"] for x in h.start().list()] == ["action:a", "action:own"])
h = Home("r5"); h.f = h.dir / "r.json"; put(h.f, [EVIL | {"key": "action:old"}]); h.ring.down = True; r = sr.Rules(h.f, seal=h.seal()); h.ring.down = False
check("rules: a file from a version without the seal is adopted late, with a journal row", r.has("action:old") and [x[0] for x in r.notes] == ["mcp.rules.seal"] and not sr.Rules(h.f, seal=h.seal()).changed)
h = Home("r6"); h.f = h.dir / "r.json"; h.ring.down = True; r = sr.Rules(h.f, seal=h.seal()); h.ring.down = False; r.list(); put(h.f, [EVIL])
check("rules: a new home is sealed late as empty, a planted file is then a change", sr.Rules(h.f, seal=h.seal()).changed)
h = rules_home("r7"); r = h.start(); h.ring.down = False
try: r.remove(EVIL["key"]); gone = False
except KeyError: gone = True
check("rules: revoking the planted one finds nothing left to revoke", gone and r.list() == [])

h = rules_home("r8"); r = h.start(); h.ring.down = False; r.add(OWN, "ui")
check("rules: the change that uncovered it does not hide the warning", r.changed and not (r.add({"key": "action:z", "title": "", "target": ""}, "ui") and r.changed))
h = rules_home("r9", tamper=False); put(h.f, rows(h.f) + [{"key": ["x"], "title": "x"}, {"key": {}, "until": 5}])
check("rules: a row that makes no sense stops nobody from starting", h.start().list() and h.ring.__setattr__("down", False) is None and h.start().changed)
def deaf(p, n=1):
    """n наступних записів цього файла не вдаються."""
    real, left = pathlib.Path.replace, [n]
    def replace(s, to):
        if pathlib.Path(to) == p and left[0] > 0: left[0] -= 1; raise PermissionError("busy")
        return real(s, to)
    pathlib.Path.replace = replace
    return lambda: setattr(pathlib.Path, "replace", real)
h = rules_home("r10"); r = h.start(); r.add(OWN, "ui"); h.ring.down = False; back = deaf(h.f); r.has("x"); said = [x[0] for x in r.notes]; r.has("x"); back()
check("rules: the file was busy when the answer came: said at once, written at the next reading", said == ["mcp.rules.unsigned"] and not (n := h.start()).changed and [x["key"] for x in n.list()] == ["action:own"] and r.changed)

# ---- доступ із мережі ----
now = [1_800_000_000.0]
def web_home(name):
    h = Home(name); h.s, h.ss = h.dir / "s.json", h.dir / "ss.json"
    h.start = lambda: wa.WebAccess(log, h.s, h.ss, clock=lambda: now[0], seal=h.seal())
    w = h.start(); w.configure(enabled=True); h.tok = w.pair(w.new_code("view")["code"], "Свій", "192.168.1.9")[0]
    return h
def plant(h): put(h.ss, rows(h.ss) + [{"id": "evil01", "hash": wa._hash("evil"), "name": "x", "created": now[0], "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True}])
h = web_home("w1"); plant(h); h.ring.down = True; w = h.start()
check("web: with a silent store the file is taken as before", w.auth("evil") is not None)
h.ring.down = False
check("web: the store is back: the planted device is out at its next request", w.auth("evil") is None and w.auth(h.tok) is None and w.changed == ["sessions"] and w.enabled)
check("web: the owner is told", [x[:2] for x in w.notes] == [("web.unsigned", False)])
h = web_home("w2"); plant(h); h.ring.down = True; w = h.start(); new = w.pair(w.new_code("view")["code"], "Новий", "192.168.1.9")[0]; h.ring.down = False
w.set_level(next(x["id"] for x in w.describe()["sessions"] if x["name"] == "Новий"), "act")
check("web: a device paired meanwhile stays, and only it", [x["name"] for x in w.describe()["sessions"]] == ["Новий"] and w.auth(new)["level"] == "act" and h.start().auth(new) is not None and h.start().auth("evil") is None)
h = web_home("w3"); plant(h); h.ring.down = True; w = h.start(); h.ring.down = False; w.pair(w.new_code("view")["code"], "Ще", "192.168.1.9")
check("web: pairing does not seal the planted one", [x["name"] for x in h.start().describe()["sessions"]] == ["Ще"])
h = web_home("w4"); w = h.start(); w.configure(enabled=False); put(h.s, rows(h.s) | {"enabled": True, "default_level": "full"}); h.ring.down = True; w = h.start(); was = w.enabled; h.ring.down = False
check("web: access switched on in the file closes by itself", was and not w.enabled and w.changed == ["settings"] and w.describe()["default_level"] == "view" and not h.start().enabled)
h = web_home("w5"); h.ring.down = True; w = h.start(); w.configure(port=8799); w.pair(w.new_code("act")["code"], "Ще", "192.168.1.9"); h.ring.down = False
check("web: honest files changed while the store was silent get their seals", w.auth(h.tok) is not None and w.changed == [] and w.notes == []
      and (n := h.start()).changed == [] and n.port == 8799 and len(n.describe()["sessions"]) == 2)
h = web_home("w6"); h.ring.down = True; w = h.start(); seal = w.seal; h.ring.down = False; seal.macs(); h.ring.down = True
try: w.configure(port=8800); wrote = True
except wa.WebAccessError: wrote = False
h.ring.down = False
check("web: the store blinked for others only: the change is refused rather than written without a seal", not wrote and w.port != 8800 and h.start().changed == [])

def busy(*_a): raise PermissionError("the journal is held")
h = web_home("w7"); plant(h); h.ring.down = True; w = h.start(); w.tell = busy; h.ring.down = False
check("web: a journal that cannot be written does not keep the planted device in", w.auth("evil") is None and w.changed == ["sessions"] and w.pair(w.new_code("view")["code"], "Ще", "192.168.1.9") and h.start().auth("evil") is None)
h = web_home("w8"); w = h.start(); w.configure(enabled=False); put(h.s, rows(h.s) | {"enabled": True}); h.ring.down = True; w = h.start(); w.tell = busy; h.ring.down = False
check("web: nor the planted «switched on»", not w.enabled and w.configure(port=8799) is None and not h.start().enabled)
h = web_home("w9"); w = h.start(); w.configure(enabled=False); put(h.s, rows(h.s) | {"enabled": True, "default_level": "full"}); h.ring.down = True; w = h.start(); c = w.new_code()["code"]; h.ring.down = False
try: w.pair(c, "Чужий", "192.168.1.9"); entered = True
except wa.WebAccessError: entered = False
check("web: a code given out under a planted setting lets nobody in", not entered and rows(h.ss)[0]["name"] == "Свій" and len(rows(h.ss)) == 1)
h = web_home("w10"); put(h.s, rows(h.s) | {"default_level": "full"}); h.ring.down = True; w = h.start(); h.ring.down = False; w.configure(port=8799)
check("web: the change that uncovered it does not hide the warning", w.changed == ["settings"] and w.port == 8799 and (w.configure(port=8800) or w.changed == []))
h = web_home("w11"); put(h.ss, rows(h.ss) + [{"id": ["x"], "hash": "h"}, {"id": "a", "hash": 5}, {"id": "b", "hash": "h", "seen": "x"}, 7,
      *({"id": f"n{i}", "hash": "h", k: v} for i, (k, v) in enumerate([("seen", float("inf")), ("seen", float("nan")), ("created", float("-inf")), ("seen", 10 ** 400)]))])
ok_up = h.start().changed == ["sessions"]; h.ring.down = True; w = h.start()
check("web: rows that make no sense stop nobody from starting or coming in", ok_up and w.auth(h.tok) is not None and len(w.describe()["sessions"]) == 1)
h = web_home("w15"); w = h.start(); w.configure(enabled=False); put(h.s, rows(h.s) | {"enabled": True}); h.ring.down = True; w = h.start(); h.ring.down = False
told = [w.owners() and ""]                       # консоль спершу питає стан: зміну виявлено вже тоді
for _ in range(2):
    try: w.verify_first(); told.append("")
    except wa.WebAccessError as e: told.append(str(e))
check("web: a command of several steps says it first and does nothing, the next one goes through", told == [[], wa.CONSOLE_CHANGED["settings"], ""] and w.changed == ["settings"] and not w._enabled)
h = web_home("w12"); h.ring.down = True; w = h.start(); h.ring.down = False; w.seal.macs(); w.revoke_token(h.tok)
check("web: leaving works at the moment the store wakes up", w.auth(h.tok) is None and h.start().describe()["sessions"] == [] and w.changed == [])
h = web_home("w13"); h.ring.down = True; w = h.start(); w.configure(port=8799); h.ring.down = False; back = deaf(h.s); w.enabled; w.enabled; back()
check("web: an honest file that could not be written is written later", (n := h.start()).changed == [] and n.port == 8799)
h = web_home("w14"); plant(h); h.ring.down = True; w = h.start(); gate, real_get = threading.Event(), h.ring.get_password; h.ring.down = False
h.ring.get_password = lambda a, b: (gate.wait(30), real_get(a, b))[1]; file_seal.Background._run = real_run
t0 = time.monotonic(); first = w.auth(h.tok), w.enabled, w.describe(), w.auth("evil"); took = time.monotonic() - t0; gate.set(); w._later._thread.join(20)
check("web: a store that only keeps silent holds no request up; the answer counts when it comes", took < 2.5 and all(first)      # сховище мовчить 30 с: чекати на нього не можна й трохи
      and w.auth("evil") is None and w.changed == ["sessions"])
h.ring.get_password = real_get; file_seal.Background._run = lambda _s, work: work()

# ---- дозвіл на з'єднання без шифрування ----
def tls(h): return wt.Tls(log, False, path=h.dir / "t.json", seal=h.seal(), vault=lambda: h.ring, clock=lambda: now[0], host=lambda: ("pc", "pc.lan"), addresses=lambda: ["192.168.1.2"])
h = Home("t1"); x = tls(h); x.ensure(); put(h.dir / "t.json", rows(h.dir / "t.json") | {"plain": True}); h.ring.down = True; x = tls(h); was = x.plain; h.ring.down = False
check("tls: plain connections allowed in the file close when the store is back", was and not x.plain and x.changed and [n[0] for n in x.notes] == ["web.unsigned"])
h = Home("t2"); x = tls(h); x.ensure(); put(h.dir / "t.json", rows(h.dir / "t.json") | {"plain": True}); h.ring.down = True; x = tls(h); h.ring.down = False
check("tls: preparing a certificate does not seal that permission either", x.ensure() and not x.plain and x.changed and not tls(h).plain)
h = Home("t3"); x = tls(h); x.ensure(); x.set_plain(True); h.ring.down = True; x = tls(h); h.ring.down = False
check("tls: the owner's own permission stays", x.plain and not x.changed and x.ensure() and not tls(h).changed and tls(h).plain)

h = Home("t4"); x = tls(h); x.ensure(); put(h.dir / "t.json", rows(h.dir / "t.json") | {"plain": True}); h.ring.down = True; x = tls(h); h.ring.down = False; x.set_plain(True)
check("tls: the change that uncovered it does not hide the warning", x.changed and x.plain and (x.set_plain(True) or not x.changed))

# ---- список захищеного ----
def prot(h): f = facade(); return f, pr.Protect(f, log, h.dir / "p.json", states=lambda: [], seal=h.seal())
def prot_home(name):
    h = Home(name); prot(h)[1].save(["switch.gate_relay", "switch.lamp"], [], "ui"); return h
h = prot_home("p1"); put(h.dir / "p.json", rows(h.dir / "p.json") | {"patterns": ["switch.lamp"]}); h.ring.down = True; f, p = prot(h); was = p.patterns(); h.ring.down = False
check("protect: an entry struck out of the file: everything closes when the store is back", was == ["switch.lamp"] and "switch.*" in p.patterns() and p.unsigned and f.journal.said("protect.unsigned"))
h = prot_home("p2"); put(h.dir / "p.json", rows(h.dir / "p.json") | {"patterns": ["switch.lamp"]}); h.ring.down = True; f, p = prot(h); h.ring.down = False
try: p.save(["switch.other"], [], "ui"); wrote = True
except pr.ProtectError: wrote = False
check("protect: a save does not seal the shortened list", not wrote and p.unsigned and prot(h)[1].unsigned)
h = prot_home("p3"); (h.dir / "p.json").unlink(); h.ring.down = True; f, p = prot(h); was = p.patterns(); h.ring.down = False
check("protect: a deleted file is noticed when the store is back", was == [] and "switch.*" in p.patterns() and p.unsigned)
h = prot_home("p4"); h.ring.down = True; f, p = prot(h); p.save(["switch.other"], [], "ui"); h.ring.down = False; p.patterns()
check("protect: an honest list changed meanwhile gets its seal", not p.unsigned and p.describe()["sealed"] and not (n := prot(h)[1]).unsigned and len(n.patterns()) == 3)
h = prot_home("p5"); put(h.dir / "p.json", rows(h.dir / "p.json") | {"patterns": ["switch.lamp"]}); f, p = prot(h); h.ring.down = True; p._heal(force=True)
check("protect: a change already noticed is not forgiven when the store goes silent", p.unsigned and "switch.*" in p.patterns() and not f.journal.said("protect.unsigned", True))

h = prot_home("p6"); h.ring.down = True; f, p = prot(h); p.save(["switch.other"], [], "ui"); h.ring.down = False; back = deaf(h.dir / "p.json", 2); p.patterns(); bare = p.describe()["sealed"]; back()
check("protect: a list that could not be written is not called sealed, and is written later", not bare and (p.patterns(), p.describe()["sealed"])[1] and not prot(h)[1].unsigned and not f.journal.said("protect.restored"))

# ---- плагіни ----
CODE = "class Plugin:\n    def __init__(self, api): pass\n"
def plug(h, load=True):
    f = facade(); p = pl.Plugins(f, log, root=h.dir / "plugins", state_file=h.dir / "pl.json", seal=h.seal())
    if load: p.load_all()
    return f, p
def plug_home(name):
    h = Home(name)
    for x in ("good", "evil"):
        d = h.dir / "plugins" / x; d.mkdir(parents=True); (d / "plugin.yaml").write_text(f"id: {x}\nname: {x}\napi: {pl.API}\nversion: '1'\n", encoding="utf-8")
    plug(h)[1].set_enabled("good", True, "ui"); return h
def plant_plugin(h): d = rows(h.dir / "pl.json"); d["trusted"] = ["evil"]; put(h.dir / "pl.json", d)
h = plug_home("g1"); plant_plugin(h); h.ring.down = True; f, p = plug(h); was = "evil" in p.loaded; h.ring.down = False
d = p.describe()
check("plugins: what already runs cannot be taken back, but the owner is told and nothing stays enabled", was and d["unsigned"] and d["stray"] and not any(x["enabled"] for x in d["plugins"])
      and "plugin:unsigned" in p.broken() and not p.healed("plugin:unsigned") and any(x["id"] == "plugin:unsigned" for x in p.problems()) and f.journal.said("plugin.unsigned"))
p.set_enabled("good", True, "ui"); n = plug(h)[1]
check("plugins: the owner's choice does not seal the planted one", set(n.loaded) == {"good"} and not n.unsigned)
h = plug_home("g2"); plant_plugin(h); h.ring.down = True; f, p = plug(h, load=False); h.ring.down = False; p.load_all()
check("plugins: the store answered before the plugins were loaded: none is", p.loaded == {} and p.unsigned and not p.describe()["stray"])
h = plug_home("g3"); (h.dir / "pl.json").unlink(); h.ring.down = True; f, p = plug(h); was = p.unsigned; h.ring.down = False
check("plugins: a deleted list is noticed when the store is back", not was and p.describe()["unsigned"])
h = plug_home("g4"); h.ring.down = True; f, p = plug(h); p.set_enabled("evil", True, "ui"); h.ring.down = False
check("plugins: an honest list changed meanwhile gets its seal", p.describe()["sealed"] and not p.unsigned and set(plug(h)[1].loaded) == {"good", "evil"})

h = plug_home("g5"); h.ring.down = True; f, p = plug(h); p.set_enabled("evil", True, "ui"); h.ring.down = False; back = deaf(h.dir / "pl.json"); p.broken(); p.broken(); back()
check("plugins: a list that could not be written is written later", p.describe()["sealed"] and set(plug(h)[1].loaded) == {"good", "evil"})

# ---- стерті файли, про які раніше мовчали ----
h = Home("a1"); s = h.seal(); s.stamp(tg.SEAL, b"{}"); s.stamp(adapt.SEAL, b"{}"); h.ring.down = True; clock = [0.0]; f = facade()
b = tg.TgApprove(f, log, seal=h.seal(), state=h.dir / "tg.json", opened=h.dir / "o.json", kr=lambda: h.ring, now=lambda: clock[0], spawn=lambda *a: None)
a = adapt.Adapt(f, log, seal=h.seal(), state=h.dir / "a.json", boot=h.dir / "b.json", timer=False)
b.tick(); check("erased files and a silent store: nothing to say yet", b.changed == "" and a.run() == [])
h.ring.down = False; clock[0] += tg.AGAIN + 1; b.tick()
check("telegram: the erased settings are noticed when the store is back", b.changed == tg.CHANGED)
check("adaptation: so is the erased layer", a.run() == [(adapt.LAYER, adapt.CHANGED)])
h = Home("a2"); s = h.seal(); s.stamp(tg.SEAL, b'{"chat": "1"}'); s.stamp(adapt.SEAL, b"{}"); put(h.dir / "tg.json", {}); h.ring.down = True; clock = [0.0]
b = tg.TgApprove(f, log, seal=h.seal(), state=h.dir / "tg.json", opened=h.dir / "o.json", kr=lambda: h.ring, now=lambda: clock[0], spawn=lambda *a: None)
a = adapt.Adapt(f, log, seal=h.seal(), state=h.dir / "a.json", boot=h.dir / "b.json", timer=False); h.ring.down = False; clock[0] += tg.AGAIN + 1; b.tick()
check("telegram: emptied settings are the same as erased ones", b.changed == tg.CHANGED)
try: a._save(a._empty()); wrote = True
except adapt.AdaptError as e: wrote = str(e) != adapt.CHANGED
check("adaptation: a change does not cover the erased layer before the owner is told", not wrote and a.changed == "bad" and (a._save(a._empty()) or a.changed == ""))
print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))
