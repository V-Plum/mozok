"""Журнал змін автоматизацій Home Assistant (AH-205). HA — заступник: нічого справжнього не викликається.

Заступник поводиться, як справжній: REST віддає текст із файла, WebSocket — розгорнутий (blueprint підставлено, секрети
розкрито); на запис він відповідає одразу, а перечитує файл згодом (`lag`); після видалення лишається слід (`ghosts`)."""
import copy, io, json, logging, pathlib, tempfile, threading, types, urllib.error
import _env  # noqa: F401
from aihome_cc import agent_guard, ha_changes as hc, ha_tools as h

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part="", kind=(hc.ChangesError, h.HaToolError), **k):
    try: fn(*a, **k)
    except kind as e: return part.lower() in str(e).lower() or print("  текст:", e) or False
    return False

def auto(alias="Світло", to="on", i="1", **k): return {"id": i, "alias": alias, "triggers": [{"trigger": "state", "entity_id": "binary_sensor.m", "to": to}], "actions": [{"action": "light.turn_on"}], **k}
A = lambda i="1": ("automation", i)      # noqa: E731

class HA:
    def __init__(self):
        self.state, self.flags, self.where = "RUNNING", {}, (50.0, 30.0)
        self.conf = {A(): auto(), ("script", "night"): {"alias": "Ніч", "sequence": []}, ("scene", "77"): {"id": "77", "name": "Кіно", "entities": {"light.a": "on"}}}
        self.yaml = {"automation.pack": {"id": "pack", "alias": "З пакета", "triggers": [], "actions": [{"action": "notify.x", "data": {"token": "SECRET-1"}}]}}
        self.ghosts, self.off, self.names, self.broken, self.mute, self.reject = set(), set(), {}, set(), set(), None
        self.lag, self.wait, self.dead_after, self.rest_down = 0, 0, None, False
        self.gets = 0; self.no_text = set(); self.hook = None; self.reload()
    def reload(self): self.live = {k: self.expand(c) for k, c in self.conf.items()}
    def edit(self, key, cfg):
        if cfg is None: del self.conf[key]
        else: self.conf[key] = cfg
        self.reload()
    @staticmethod
    def expand(c): return {"alias": c.get("alias"), "id": c["id"], "triggers": ["розгорнуто " + json.dumps(c["use_blueprint"])], "actions": []} if "use_blueprint" in c else copy.deepcopy(c)
    def eid(self, k): return self.names.get(k) or f"{k[0]}.{'' if k[0] == 'script' else 'x'}{k[1]}"
    def configured(self): return True
    def request(self, method, path, body=None, timeout=20):
        if self.dead_after is not None:
            if self.dead_after <= 0: raise OSError("timed out")
            self.dead_after -= 1
        if path == "/api/config": return {"state": self.state, "latitude": self.where[0], "longitude": self.where[1], **self.flags}
        if path == "/api/states":
            if self.wait:
                self.wait -= 1
                if not self.wait: self.reload()
            rows = [{"entity_id": self.eid(k), "state": "unavailable" if (c.get("alias") or c.get("name")) in self.broken else "on", "attributes": {"friendly_name": c.get("alias") or c.get("name"), **({"id": k[1]} if k[0] != "script" else {})}}
                    for k, c in self.live.items() if k not in self.off]
            rows += [{"entity_id": self.eid(k), "state": "unavailable", "attributes": {"restored": True}} for k in self.ghosts if k not in self.live]
            return rows + [{"entity_id": e, "state": "on", "attributes": {"id": c["id"]}} for e, c in self.yaml.items()] + [{"entity_id": "light.a", "state": "on", "attributes": {}}, {"entity_id": "scene.hue", "state": "x", "attributes": {}}]
        _, _, _, kind, _, cid = path.split("/"); key = (kind, cid)
        if self.rest_down: raise OSError("timed out")
        if method == "GET": self.gets += 1
        if method == "GET" and kind in self.no_text: raise urllib.error.HTTPError(path, 500, "secrets", {}, io.BytesIO(b"{}"))
        if method != "POST" and key not in self.conf: raise urllib.error.HTTPError(path, 404, "nf", {}, io.BytesIO(b"{}"))
        if method == "GET": return copy.deepcopy(self.conf[key])
        if method == "DELETE": del self.conf[key]
        else: self.conf[key] = {**({"id": cid} if kind != "script" else {}), **copy.deepcopy(body)}
        self.wait = self.lag
        if not self.lag: self.reload()
    def ws(self, *cmds):
        out = []
        for c in cmds:
            t, e = c["type"], c.get("entity_id", "")
            if t == "config/entity_registry/list":
                out.append([{"entity_id": self.eid(k), "unique_id": k[1], "id": "r" + k[1], "platform": "homeassistant" if k[0] == "scene" else k[0], "disabled_by": "user" if k in self.off else None} for k in {*self.live, *self.ghosts}]
                           + [{"entity_id": x, "unique_id": c2["id"], "platform": "automation"} for x, c2 in self.yaml.items()] + [{"entity_id": "scene.hue", "unique_id": "hue-1", "platform": "hue"}])
            elif t.endswith("registry/list"): out.append([])
            elif t == "validate_config": out.append({"actions": {"valid": self.reject is None, "error": self.reject}})
            elif t in ("automation/config", "script/config"):
                if self.hook: self.hook()
                cfg = self.yaml.get(e) or next((c2 for k, c2 in self.live.items() if self.eid(k) == e and k not in self.off), None)
                out.append(None if e in self.mute or cfg is None else {"config": copy.deepcopy(cfg)})
            else: raise AssertionError(t)
        return out

ha = HA(); h.link = ha
h._loaded.__defaults__ = (lambda s: None,)
h.BACKUPS = pathlib.Path(tempfile.mkdtemp())
real_reg = h._registry
def no_cache(): h._REG = None; return real_reg()
h._registry = no_cache
clock = [1000.0]; rows = []; hold = [None]
fac = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a: rows.append(a)), ops=types.SimpleNamespace(settling=lambda: hold[0]),
                            config=types.SimpleNamespace(get=lambda k, d=None: d))
tmp = pathlib.Path(tempfile.mkdtemp())
def fresh(d=None): d = d or pathlib.Path(tempfile.mkdtemp()); return hc.HaChanges(fac, logging.getLogger("t"), d / "c.json", d / "l.jsonl", now=lambda: clock[0])
def step(e, s=600): clock[0] += s; return e.tick()["changes"]
e = fresh(tmp)
top = lambda x=None: (x or e).describe()["items"][0]      # noqa: E731
def mine(key, new, actor="mcp:X", wait=5):
    """Запис агентом через ті самі put/remove, що й справжній."""
    old = h._config(*key)
    return e.write(*key, actor, old, new, lambda: h.remove(*key, old) if new is None else h.put(*key, new, old, wait))

check("before the first reading there is nothing to show", e.describe()["ready"] is False)
check("the first reading is the starting point, not a list of changes", step(e) == 0 and e.describe()["ready"] and e.describe()["items"] == [] and e.describe()["since"] == clock[0])
ha.edit(A(), auto(to="off"))
check("a changed text is one row", step(e) == 1 and (top()["what"], top()["who"], top()["name"], top()["kind"]) == ("changed", "", "Світло", "automation"))
check("the row says between which readings it happened", top()["after_ts"] == clock[0] - 600 and top()["ts"] == clock[0])
check("the same text is no change", step(e) == 0)
d = e.detail(top()["id"])
check("the detail shows the lines that differ", any(x.startswith("-") and "on" in x for x in d["lines"]) and any(x.startswith("+") and "off" in x for x in d["lines"]) and d["undo"] and not d["undo"]["delete"] and not d["undo"]["later"])
ha.edit(A("2"), auto("Друга", i="2"))
check("a new one is created", step(e) == 1 and top()["what"] == "created")
ha.edit(A("2"), None)
check("one gone from its file is deleted", step(e) == 1 and top()["what"] == "deleted" and e.detail(top()["id"])["undo"])
ha.edit(("scene", "77"), {**ha.conf[("scene", "77")], "entities": {"light.a": "off"}})
check("a scene is compared too; a scene of another integration is not an item", step(e) == 1 and top()["kind"] == "scene" and not any("hue" in k for k in e._items))
e2 = fresh(tmp)
check("after a restart of the core the comparison goes on from the same place", step(e2) == 0 and len(e2.describe()["items"]) == 4 and e2.describe()["at"] == clock[0])
ha.gets = 0; step(e); step(e)
check("a quiet reading asks only for the scenes", ha.gets == 2)

# Home Assistant не готовий
keep = dict(ha.conf); ha.conf = {}; ha.reload()
for name, st, fl in (("starting", "STARTING", {}), ("in recovery mode", "RUNNING", {"recovery_mode": True}), ("in safe mode", "RUNNING", {"safe_mode": True})):
    ha.state, ha.flags = st, fl
    check(f"Home Assistant {name}: nothing counts as deleted", step(e) + step(e) + step(e) == 0)
ha.state, ha.flags, hold[0] = "RUNNING", {}, {"kind": "core"}
check("nor while Mozok restarts it", step(e) + step(e) + step(e) == 0)
hold[0] = None; ha.conf = keep; ha.reload(); ha.mute = {"automation.x1"}
check("a text that was not handed over is neither deleted nor changed", step(e) + step(e) + step(e) == 0)
ha.mute = set(); ha.rest_down = True; ha.edit(A(), auto("Невидима"))
check("a silent editing API loses nothing and says so", step(e) == 0 and e.describe()["error"])
ha.rest_down = False
check("…the change is found later, and the error goes away", step(e) == 1 and top()["name"] == "Невидима" and e.describe()["error"] == "")
ha.live = {k: v for k, v in ha.live.items() if k != A()}
check("a text still in the file is not deleted, only not running", step(e) + step(e) + step(e) == 0); ha.reload(); step(e)

# вимкнені в реєстрі та сліди
ha.off = {A()}
check("switched off in the registry is not deleted", step(e) + step(e) + step(e) == 0); ha.off = set()
check("…and switched on again is not created", step(e) == 0)
ha.off = {A("8")}; ha.edit(A("8"), auto("Вимкнена", i="8")); e4 = fresh(); step(e4); ha.off = set()
check("one that was off from the start is not created either", step(e4) == 0 and step(e) >= 0); ha.edit(A("8"), None); step(e)
ha.ghosts = {A("9")}; ha.edit(A("9"), auto("Слід", i="9")); step(e); ha.edit(A("9"), None)
check("one that leaves a trace in the registry is deleted, once", step(e) == 1 and top()["what"] == "deleted" and step(e) + step(e) == 0)
ha.edit(A("9"), auto("Слід", i="9"))
check("…and comes back as created", step(e) == 1 and top()["what"] == "created"); ha.edit(A("9"), None); ha.ghosts = set(); step(e)

# YAML-пакети: текст із секретами не зберігається
ha.yaml["automation.pack"]["alias"] = "Пакет 2"; step(e); p = top(); d = e.detail(p["id"])
check("a change in a YAML package names the fields and cannot be undone from here", p["name"] == "Пакет 2" and d["parts"] == ["alias"] and d["lines"] == [] and d["undo"] is None and "YAML" in d["why"] and refused(e.restore, p["id"], "", "ui", part="YAML"))
ha.yaml["automation.pack"]["actions"][0]["data"]["token"] = "SECRET-2"; step(e)
check("neither file holds the text of a package", top()["id"] != p["id"] and not any("SECRET" in (tmp / n).read_text(encoding="utf-8") for n in ("c.json", "l.jsonl")))
two = ha.yaml.copy(); ha.yaml["automation.p2"] = {"id": "p2", "alias": "Другий пакет", "triggers": [], "actions": []}; step(e); ha.yaml = two
check("a package that was not read for a moment is not deleted yet", step(e) == 0 and step(e) == 1 and top()["what"] == "deleted" and e.detail(top()["id"])["undo"] is None)

# blueprint: повертається текст із файла, а не розгорнутий
bp = lambda v: {"id": "5", "alias": "За зразком", "use_blueprint": {"path": "a.yaml", "input": {"x": v}}}      # noqa: E731
ha.edit(A("5"), bp(1)); step(e); ha.edit(A("5"), bp(2)); step(e); r5 = top(); d = e.detail(r5["id"]); e.restore(r5["id"], d["undo"]["base"], "ui")
check("a blueprint comes back as a blueprint", ha.conf[A("5")] == bp(1) and "розгорнуто" not in (tmp / "l.jsonl").read_text(encoding="utf-8"))

# підпис власного запису
ha.lag = 2; ha.edit(("script", "night"), {"alias": "Ніч 2", "sequence": []})
eid = mine(A(), auto("Коридор"))
check("a write waits for the new text to run, not for the old one", eid == "automation.x1" and ha.live[A()]["alias"] == "Коридор" and (top()["what"], top()["who"], top()["name"]) == ("changed", "mcp:X", "Коридор"))
check("a change of another text is found later and is not signed", step(e) == 1 and (top()["kind"], top()["who"]) == ("script", "") and step(e) == 0)
ha.edit(A(), auto("Чужа")); mine(A(), auto("Моя")); two = e.describe()["items"][:2]
check("an outside change just before the write is a row of its own, unsigned", [(x["name"], x["who"]) for x in two] == [("Моя", "mcp:X"), ("Моя", "")] and any("Чужа" in x for x in e.detail(two[1]["id"])["lines"]))
ha.names[("script", "night")] = "script.renamed"; mine(("script", "night"), {"alias": "Ніч 4", "sequence": []})
check("a renamed script is found by its registry entry", top()["who"] == "mcp:X" and step(e) == 0)
mine(A("3"), auto("Третя", i="3")); check("a new one is signed and not found twice", (top()["what"], top()["who"]) == ("created", "mcp:X") and step(e) == 0 and step(e) == 0)
mine(A("3"), None, "ui")
check("a deletion Home Assistant shows late is signed once", (top()["what"], top()["who"]) == ("deleted", "ui") and step(e, 1) == 0 and step(e) == 0 and step(e) == 0)
ha.lag = 0; n = len(e.describe(limit=999)["items"])
ha.broken = {"Зламана"}
check("a text that does not load is put back and leaves no row", refused(mine, A(), auto("Зламана"), wait=0, kind=h.NotLoaded) and ha.conf[A()]["alias"] == "Моя" and len(e.describe(limit=999)["items"]) == n and step(e) == 0)
ha.broken = set(); old = h._config(*A()); ha.edit(A(), auto("Поки чекало"))
check("a text changed while the request waited is not overwritten", refused(h.put, *A(), auto("Моя 2"), old, kind=h.Stale) and refused(h.remove, *A(), old, kind=h.Stale) and ha.conf[A()]["alias"] == "Поки чекало"); step(e)
old = h._config(*A()); n = len(e.describe(limit=999)["items"])
def write_then_die():
    ha.conf[A()] = auto("Мовчки"); ha.reload(); raise h.Unsure("замовк")
check("silence after the write is not called a failure of the text", refused(e.write, *A(), "mcp:Y", old, auto("Мовчки"), write_then_die, kind=h.Unsure) and len(e.describe(limit=999)["items"]) == n)
check("…and the change found later is signed", step(e) == 1 and (top()["name"], top()["who"]) == ("Мовчки", "mcp:Y"))
old = h._config(*A()); ha.lag = 50; ha.dead_after = 7
check("silence while the text is loading says the copy is kept", refused(h.put, *A(), auto("Тиша"), old, part="версія", kind=h.Unsure)); ha.dead_after = None; ha.lag = ha.wait = 0; ha.reload(); step(e)
class Boom(Exception): pass
def boom(): raise Boom
check("an error of the write goes through", refused(e.write, *A(), "ui", {}, {}, boom, kind=Boom))
keep_append, e._append = e._append, lambda r: False
check("a failing journal does not stop the write", e.write(*A(), "ui", auto("Т"), auto("Т"), lambda: "зроблено") == "зроблено")
ha.edit(A(), auto("Не втрачена")); check("a change that could not be written down is not lost", step(e) == 0 and "диску" in e.describe()["error"]); e._append = keep_append
check("…it is written the next time", step(e) == 1 and top()["name"] == "Не втрачена")
gate, seen = threading.Event(), []
def slow(): gate.wait(3); ha.edit(A(), auto("Повільно")); return "automation.x1"
th = threading.Thread(target=lambda: e.write(*A(), "mcp:slow", auto("Не втрачена"), auto("Повільно"), slow)); th.start()
tk = threading.Thread(target=lambda: seen.append(e.tick())); tk.start(); e.describe(); gate.set(); th.join(5); tk.join(5)
check("a periodic reading during a write waits; the window is not held up", top()["who"] == "mcp:slow" and seen == [{"changes": 0}])

# повернення
ha.edit(A(), auto("Зламав")); step(e); r1 = top(); d = e.detail(r1["id"])
check("a restore with a stale base is refused", refused(e.restore, r1["id"], "0" * 16, "ui", part="змінився") and ha.conf[A()]["alias"] == "Зламав")
text = e.restore(r1["id"], d["undo"]["base"], "ui")
check("the previous text is back, signed and journalled", ha.conf[A()]["alias"] == "Повільно" and top()["who"] == "ui" and rows[-1][:3] == ("ui", "ha.changes.restore", True) and "повернуто" in text)
check("the replaced version is kept", any("Зламав" in p.read_text(encoding="utf-8") for p in h.BACKUPS.rglob("*.json")))
check("there is nothing left to undo in it", e.detail(r1["id"])["undo"] is None and "саме такий" in e.detail(r1["id"])["why"])
back = e.detail(top()["id"]); check("a restore can itself be undone", back["undo"] and not back["undo"]["later"])
first = e.describe(limit=999)["items"][-1]; d = e.detail(first["id"])
check("an old change warns that newer ones will go too", d["undo"]["later"] is True)
ha.reject = "bad action"
check("a text Home Assistant would refuse is not written", refused(e.restore, first["id"], d["undo"]["base"], "ui", part="не приймає") and ha.conf[A()]["alias"] == "Повільно"); ha.reject = None
ha.broken = {"Світло"}
check("a restored text that does not load is rolled back, and the failure is journalled", refused(e.restore, first["id"], d["undo"]["base"], "ui", wait=0, part="не завантажив") and ha.conf[A()]["alias"] == "Повільно" and rows[-1][2] is False); ha.broken = set()
gone = next(x for x in e.describe(limit=999)["items"] if x["what"] == "deleted" and x["name"] == "Третя"); d = e.detail(gone["id"]); e.restore(gone["id"], d["undo"]["base"], "ui")
check("a deleted one comes back", ha.conf[A("3")]["alias"] == "Третя" and top()["what"] == "created" and top()["who"] == "ui")
made = top(); d = e.detail(made["id"])
check("undoing a creation deletes it", d["undo"]["delete"] and "видалено" in e.restore(made["id"], d["undo"]["base"], "ui") and A("3") not in ha.conf and top()["what"] == "deleted" and top()["who"] == "ui")
check("an unknown id is refused", refused(e.detail, "nope", part="немає"))

# тексти, яких ще не прочитано
hc.RESOLVE = 1; e5 = fresh(); step(e5); ha.edit(A("5"), bp(3)); ha.edit(A(), auto("Рано")); step(e5); un = [r for r in e5._rows() if r.get("unread")]
check("a change before the first reading of the text is shown, but cannot be undone", un and e5.detail(un[0]["id"])["undo"] is None and "не має" in e5.detail(un[0]["id"])["why"]); hc.RESOLVE = 10; step(e)
hc.READ = 2
for i in range(6): ha.edit(A(f"m{i}"), auto(f"M{i}", i=f"m{i}"))
got = [step(e) for _ in range(8)]
check("many changes at once are read over several rounds, none is lost", max(got) <= 2 and sum(got) == 6); hc.READ = 20

# тексти, яких Home Assistant не віддає (`!secret` у automations.yaml)
ha.no_text = {"automation"}; ha.edit(A(), auto("Без тексту")); ha.edit(("script", "night"), {"alias": "Ніч 9", "sequence": []})
check("a refused text stops neither the row nor the other kinds", step(e) == 2 and {x["kind"] for x in e.describe()["items"][:2]} == {"automation", "script"} and "код 500" in e.describe()["error"])
bad = next(x for x in e.describe()["items"] if x["kind"] == "automation"); check("…the row names the fields and cannot be undone", e.detail(bad["id"])["parts"] == ["alias"] and e.detail(bad["id"])["undo"] is None)
ha.edit(A("m0"), None); check("…and a deletion is seen by its absence, twice", step(e) == 0 and step(e) == 1 and top()["what"] == "deleted")
ha.no_text = set(); step(e); step(e); ha.edit(A(), auto("З текстом")); check("…when the texts are back, so is the undo", step(e) == 1 and e.detail(top()["id"])["undo"] and e.describe()["error"] == "")
# багато повернулось одразу; прочитане раніше, ніж перечитав Home Assistant; перенесене у файл
hc.READ = 3; keys = [A(f"g{i}") for i in range(8)]; ha.ghosts = set(keys)
for k in keys: ha.edit(k, auto(k[1], i=k[1]))
for _ in range(9): step(e)
for k in keys: ha.edit(k, None)
for _ in range(9): step(e)
for k in keys: ha.edit(k, auto(k[1], i=k[1]))
check("many coming back at once are all created", sum(step(e) for _ in range(12)) == 8)
for k in keys: ha.edit(k, None)
for _ in range(9): step(e)
hc.READ = 20; ha.ghosts = set(); step(e)
e6 = fresh(); ha.conf[A()] = auto("Ще не діє"); step(e6); ha.reload()
check("a text read before Home Assistant loaded it is still a change", step(e6) == 1 and e6.detail(top(e6)["id"])["undo"] is None); step(e)
ha.edit(A("7"), auto("Переїзд", i="7")); step(e); mv = top(); d = e.detail(mv["id"]); del ha.conf[A("7")]
check("an automation moved into a package is not offered for undo", d["undo"] and e.detail(mv["id"])["undo"] is None and "YAML" in e.detail(mv["id"])["why"]); ha.reload(); step(e)
def late(): ha.hook = None; ha.conf[A()] = auto("Чужа посередині")
old = h._config(*A()); ha.hook = late
check("an edit made while the write was being prepared is not overwritten", refused(h.put, *A(), auto("Моя"), old, kind=h.Stale) and ha.conf[A()]["alias"] == "Чужа посередині")
ha.reload(); step(e)
old = h._config(*A()); ha.lag = 10 ** 9
check("a slow reload of a healthy one is not rolled back", refused(h.put, *A(), auto("Повільний дім"), old, wait=0, part="досі працює зі старим", kind=h.Unsure) and ha.conf[A()]["alias"] == "Повільний дім"); ha.lag = ha.wait = 0; ha.reload(); step(e)
ha.broken = {"Зламана пізно"}; ha.lag = 3; old = h._config(*A())
check("a text that breaks only after a late reload is put back", refused(h.put, *A(), auto("Зламана пізно"), old, wait=3, kind=h.NotLoaded) and ha.conf[A()]["alias"] == "Повільний дім")
ha.lag = 0; ha.reload(); ha.edit(A("b"), bp(1)); step(e); ha.lag = 3; ha.broken = {bp(2)["alias"]}; old = h._config(*A("b"))
check("…the same for a blueprint", refused(h.put, *A("b"), bp(2), old, wait=3, kind=h.NotLoaded) and ha.conf[A("b")]["use_blueprint"] == bp(1)["use_blueprint"])
ha.broken = set(); ha.lag = 0; ha.reload(); step(e)
e7 = fresh(); step(e7); old = h._config(*A("b")); e7.write(*A("b"), "mcp:X", old, bp(5), lambda: h.put(*A("b"), bp(5), old, 5))
check("Mozok's own write to a blueprint automation is one row", step(e7) + step(e7) == 0 and [r["who"] for r in e7._rows()] == ["mcp:X"]); step(e)
# підсумок невідомий, а перечитали файли аж за два дні й після перезапуску ядра
d8 = pathlib.Path(tempfile.mkdtemp()); e8 = fresh(d8); step(e8); old = h._config(*A())
def unsure(): ha.conf[A()] = auto("За два дні"); raise h.Unsure("не перечитав")
refused(e8.write, *A(), "mcp:Z", old, auto("За два дні"), unsure, kind=h.Unsure); step(e8); e8 = fresh(d8); ha.reload()
check("a write found two days later is still signed", step(e8, 2 * 86400) == 1 and top(e8)["who"] == "mcp:Z" and e8._owed == {})
# запису не було: підпису не лишається
old = h._config(*A())
def silent(): raise h.HaToolError("не відповідає")
refused(e8.write, *A(), "mcp:N", old, auto("Те саме"), silent); ha.edit(A(), auto("Те саме"))
check("a write that never happened signs nothing", step(e8, 2 * 86400) == 1 and top(e8)["who"] == "")
real_api = h._api
def deaf(m, p, *a, **k):
    if m == "DELETE": ha.rest_down = True
    return real_api(m, p, *a, **k)
ha.edit(A("d"), auto("Зникне", i="d")); step(e8); old = h._config(*A("d")); h._api = deaf
check("silence during a deletion is called so", refused(h.remove, *A("d"), old, part="чи видалено", kind=h.Unsure)); h._api = real_api; ha.rest_down = False; ha.edit(A("d"), None); step(e8)
# тексту на мить не віддали, але попередній відомий
ha.no_text = {"automation"}; ha.edit(A(), auto("Поки не читалось")); n8 = step(e8); r8 = top(e8)["id"]; d1 = e8.detail(r8); ha.no_text = set(); d2 = e8.detail(r8)
check("a change whose new text was refused can be undone once texts are back", n8 == 1 and d1["undo"] is None and d1["parts"] == ["alias"] and d1["lines"] == [] and d2["undo"] and not d2["undo"]["later"])
step(e8); ha.edit(A(), auto("Ще новіше")); step(e8); check("…and it warns about newer ones", e8.detail(r8)["undo"]["later"] is True)
with (d8 / "l.jsonl").open("ab") as f: f.write('{"id": "x", "name": "Кі'.encode()[:-1])
(d8 / "c.json").unlink(); e8 = fresh(d8); check("a row cut in the middle of a letter stops neither the start nor the journal", step(e8) == 0 and "torn" not in str(e8._rows()))
ha.edit(A(), auto("Після обриву"))
with (d8 / "l.jsonl").open("ab") as f: f.write('{"id": "x", "name": "Кі'.encode()[:-1])
check("…and nothing is written twice, nor glued to the torn line", step(e8) == 1 and step(e8) == 0 and top(e8)["name"] == "Після обриву"); step(e)

# сховище
check("search works by name and entity", len(e.describe("другий")["items"]) == 2 and e.describe("нема такого")["items"] == [])
last = top()["id"]
with (tmp / "l.jsonl").open("a", encoding="utf-8") as f: f.write("{зіпсовано\n[]\n")
check("a damaged row is skipped", top()["id"] == last)
ha.edit(A(), auto("Рядок\u2028розбито\x85ще")); step(e); check("a line separator inside a text does not break the journal", "розбито" in top()["name"])
hc.MAX_ROWS = 5
for k in range(12): ha.edit(A(), auto(f"n{k}")); step(e)
check("the journal is trimmed from the oldest end", 5 <= len(e._rows()) <= 11 and top()["name"] == "n11")
(tmp / "c.json").write_text("{", encoding="utf-8"); e3 = fresh(tmp)
with (tmp / "l.jsonl").open("a", encoding="utf-8") as f: f.write(json.dumps({"id": "old1", "ts": 1, "what": "changed", "kind": "automation", "after": {"k": "OLD-SECRET"}}) + "\n")
e3 = fresh(tmp)
check("rows of the first version are thrown out of the file", "OLD-SECRET" not in (tmp / "l.jsonl").read_text(encoding="utf-8") and refused(e3.detail, "old1", part="немає"))
check("an unreadable memory starts a new baseline and keeps the journal", step(e3) == 0 and e3.describe()["ready"] and top(e3)["name"] == "n11")
check("agents cannot write either file", all(agent_guard.blocked({"file_path": str(agent_guard and hc.paths.STATE / n)}, str(hc.paths.STATE)) for n in ("ha_changes.json", "ha_changes.jsonl")))

# інший Home Assistant
e3 = fresh(); ha.url = lambda: "http://a"; step(e3); ha.url = lambda: "http://10.0.0.1"; ha.edit(A(), auto("Та сама оселя"))
check("the same home under another address goes on", step(e3) == 1); r = top(e3)
ha.url = lambda: "http://b"; ha.where = (1.0, 2.0); keep = dict(ha.conf); ha.conf = {A("99"): auto("Інший дім", i="99")}; ha.reload()
check("another Home Assistant is a new baseline, not a pile of deletions", step(e3) + step(e3) + step(e3) == 0 and len(e3.describe()["items"]) == 1)
check("…and rows of the former one cannot be put into it", e3.detail(r["id"])["undo"] is None and "іншого" in e3.detail(r["id"])["why"] and refused(e3.restore, r["id"], "", "ui", part="іншого"))
ha.conf = keep; ha.where = (50.0, 30.0); ha.reload(); del ha.url
# інструмент агента
fac.ha_changes = e
check("an agent sees the list and one change, without the undo ticket", h.mcp_read(fac, "ha_changes", {})["items"] and "undo" not in h.mcp_read(fac, "ha_changes", {"id": top()["id"]}) and refused(h.mcp_read, fac, "ha_changes", {"id": "nope"}, part="немає"))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
