"""Журнал змін автоматизацій Home Assistant (AH-205). HA — заступник: нічого справжнього не викликається."""
import copy, io, json, logging, pathlib, tempfile, threading, types, urllib.error
import _env  # noqa: F401
from aihome_cc import agent_guard, ha_changes as hc, ha_tools as h

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part="", **k):
    try: fn(*a, **k)
    except (hc.ChangesError, h.HaToolError) as e: return part.lower() in str(e).lower() or print("  текст:", e) or False
    return False

def auto(alias="Світло", to="on"): return {"id": "1", "alias": alias, "triggers": [{"trigger": "state", "entity_id": "binary_sensor.m", "to": to}], "actions": [{"action": "light.turn_on"}]}

class HA:
    def __init__(self):
        self.state, self.flags = "RUNNING", {}
        self.conf = {("automation", "1"): auto(), ("script", "night"): {"alias": "Ніч", "sequence": []}}
        self.yaml = {"automation.pack": {"id": "pack", "alias": "З пакета", "triggers": [], "actions": []}}      # не редагується
        self.broken, self.linger, self.mute, self.reject = set(), {}, set(), None
    def configured(self): return True
    def request(self, method, path, body=None, timeout=20):
        if path == "/api/config": return {"state": self.state, **self.flags}
        if path == "/api/states":
            rows = [{"entity_id": f"{k}.{'x' if k != 'script' else ''}{i}", "state": "unavailable" if c.get("alias") in self.broken else "on", "attributes": {"friendly_name": c.get("alias"), **({"id": i} if k != "script" else {})}}
                    for (k, i), c in {**self.conf, **self.linger}.items()]
            return rows + [{"entity_id": e, "state": "on", "attributes": {"id": c["id"]}} for e, c in self.yaml.items()] + [{"entity_id": "light.a", "state": "on", "attributes": {}}]
        _, _, _, kind, _, cid = path.split("/"); key = (kind, cid)
        if method != "POST" and key not in self.conf: raise urllib.error.HTTPError(path, 404, "nf", {}, io.BytesIO(b"{}"))
        if method == "GET": return copy.deepcopy(self.conf[key])
        if method == "DELETE": return self.conf.pop(key)
        self.conf[key] = {"id": cid, **copy.deepcopy(body)}
    def ws(self, *cmds):
        out = []
        for c in cmds:
            t, e = c["type"], c.get("entity_id", "")
            if t.endswith("registry/list"): out.append([])
            elif t == "validate_config": out.append({"actions": {"valid": self.reject is None, "error": self.reject}})
            elif t in ("automation/config", "script/config"):
                cfg = self.yaml.get(e) or {**self.linger, **self.conf}.get((e.split(".")[0], e.split(".")[1].removeprefix("x") if e[0] == "a" else e.split(".")[1]))
                out.append(None if e in self.mute else {"config": copy.deepcopy(cfg)})
            else: raise AssertionError(t)
        return out

ha = HA(); h.link = ha; h.time.sleep = lambda s: None
h.BACKUPS = pathlib.Path(tempfile.mkdtemp())
clock = [1000.0]; rows = []; hold = [None]
fac = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a: rows.append(a)), ops=types.SimpleNamespace(settling=lambda: hold[0]),
                            config=types.SimpleNamespace(get=lambda k, d=None: d))
tmp = pathlib.Path(tempfile.mkdtemp())
def fresh(d=None): d = d or pathlib.Path(tempfile.mkdtemp()); return hc.HaChanges(fac, logging.getLogger("t"), d / "c.json", d / "l.jsonl", now=lambda: clock[0])
def step(e, s=600): clock[0] += s; return e.tick()["changes"]
e = fresh(tmp)
top = lambda x=None: (x or e).describe()["items"][0]      # noqa: E731

check("before the first reading there is nothing to show", e.describe()["ready"] is False)
check("the first reading is the starting point, not a list of changes", step(e) == 0 and e.describe()["ready"] and e.describe()["items"] == [] and e.describe()["since"] == clock[0])
ha.conf[("automation", "1")] = auto(to="off")
check("a changed text is one row", step(e) == 1 and (top()["what"], top()["who"], top()["name"], top()["kind"]) == ("changed", "", "Світло", "automation"))
check("the row says between which readings it happened", top()["after_ts"] == clock[0] - 600 and top()["ts"] == clock[0])
check("the same text is no change", step(e) == 0)
d = e.detail(top()["id"])
check("the detail shows the lines that differ", any(x.startswith("-") and "on" in x for x in d["lines"]) and any(x.startswith("+") and "off" in x for x in d["lines"]) and d["undo"] and not d["undo"]["delete"] and not d["undo"]["later"])
ha.conf[("automation", "2")] = {**auto("Друга"), "id": "2"}
check("a new one is created", step(e) == 1 and top()["what"] == "created")
del ha.conf[("automation", "2")]
check("one that is not seen once is not deleted yet", step(e) == 0)
ha.conf[("automation", "2")] = {**auto("Друга"), "id": "2"}; step(e); del ha.conf[("automation", "2")]; step(e)
check("…and only two misses in a row make a deletion", step(e) == 1 and top()["what"] == "deleted")
e2 = fresh(tmp)
check("after a restart of the core the comparison goes on from the same place", step(e2) == 0 and len(e2.describe()["items"]) == 3)

# Home Assistant не готовий
keep = dict(ha.conf); ha.conf = {}
for name, st, fl in (("starting", "STARTING", {}), ("in recovery mode", "RUNNING", {"recovery_mode": True}), ("in safe mode", "RUNNING", {"safe_mode": True})):
    ha.state, ha.flags = st, fl
    check(f"Home Assistant {name}: nothing counts as deleted", step(e) + step(e) + step(e) == 0)
ha.state, ha.flags, hold[0] = "RUNNING", {}, {"kind": "core"}
check("nor while Mozok restarts it", step(e) + step(e) + step(e) == 0)
hold[0] = None; ha.conf = keep; ha.mute = {"automation.x1"}
check("a text that was not handed over is neither deleted nor changed", step(e) + step(e) + step(e) == 0)
ha.mute = set()

# підпис
ha.conf[("script", "night")]["alias"] = "Ніч 2"
def save(): ha.conf[("automation", "1")] = auto("Коридор")
clock[0] += 60; e.around("automation", "1", "mcp:X", save)
got = {x["entity"]: x["who"] for x in e.describe()["items"][:2]}
check("what Mozok wrote is signed; what someone changed before it is not", got == {"automation.x1": "mcp:X", "script.night": ""})
def both(): save_other(); ha.conf[("automation", "1")] = auto("Хол")
def save_other(): ha.conf[("script", "night")]["alias"] = "Ніч 3"
clock[0] += 60; e.around("automation", "1", "mcp:X", both)
check("a change of another text during the write is not signed either", {x["entity"]: x["who"] for x in e.describe()["items"][:2]} == {"automation.x1": "mcp:X", "script.night": ""})
ha.conf[("automation", "3")] = {**auto("Третя"), "id": "3"}; step(e)
def drop(): ha.linger[("automation", "3")] = ha.conf.pop(("automation", "3"))
clock[0] += 60; e.around("automation", "3", "ui", drop, True); n = len(e.describe()["items"]); ha.linger.clear()
check("a deletion Home Assistant shows late is still signed", step(e) == 1 and (top()["what"], top()["who"]) == ("deleted", "ui"))
class Boom(Exception): pass
def boom(): raise Boom
try: e.around("automation", "1", "ui", boom); r = False
except Boom: r = True
check("an error of the write goes through", r)
real = e._read; e._read = lambda: 1 / 0
check("a failing journal does not stop the write", e.around("automation", "1", "ui", lambda: "зроблено") == "зроблено"); e._read = real
gate, seen = threading.Event(), []
def slow(): gate.wait(3); ha.conf[("automation", "1")] = auto("Повільно")
th = threading.Thread(target=lambda: e.around("automation", "1", "mcp:slow", slow)); th.start()
tk = threading.Thread(target=lambda: seen.append(e.tick())); tk.start(); e.describe(); gate.set(); th.join(5); tk.join(5)
check("a periodic reading during a write waits and does not take its signature; the window is not held up", top()["who"] == "mcp:slow" and seen == [{"changes": 0}])

# повернення
ha.conf[("automation", "1")] = auto("Зламав"); step(e); r1 = top(); d = e.detail(r1["id"])
check("a restore with a stale base is refused", refused(e.restore, r1["id"], "0" * 16, "ui", part="змінився") and ha.conf[("automation", "1")]["alias"] == "Зламав")
clock[0] += 60; text = e.restore(r1["id"], d["undo"]["base"], "ui")
check("the previous text is back, signed and journalled", ha.conf[("automation", "1")]["alias"] == "Повільно" and top()["who"] == "ui" and rows[-1][:3] == ("ui", "ha.changes.restore", True) and "повернуто" in text)
check("the replaced version is kept", any("Зламав" in p.read_text(encoding="utf-8") for p in h.BACKUPS.rglob("*.json")))
check("there is nothing left to undo in it", e.detail(r1["id"])["undo"] is None and "саме такий" in e.detail(r1["id"])["why"])
back = e.detail(top()["id"])
check("a restore can itself be undone", back["undo"] and not back["undo"]["later"])
old = e.describe()["items"][-1]; d = e.detail(old["id"])
check("an old change warns that newer ones will go too", d["undo"]["later"] is True)
ha.reject = "bad action"
check("a text Home Assistant would refuse is not written", refused(e.restore, old["id"], d["undo"]["base"], "ui", part="не приймає") and ha.conf[("automation", "1")]["alias"] == "Повільно"); ha.reject = None
ha.broken = {"Світло"}
check("a text that does not load is rolled back, and the failure is journalled", refused(e.restore, old["id"], d["undo"]["base"], "ui", wait=0, part="не завантажив") and ha.conf[("automation", "1")]["alias"] == "Повільно" and rows[-1][2] is False)
ha.broken = set()
gone = next(x for x in e.describe()["items"] if x["what"] == "deleted" and x["name"] == "Третя"); d = e.detail(gone["id"])
clock[0] += 60; e.restore(gone["id"], d["undo"]["base"], "ui")
check("a deleted one comes back", ha.conf[("automation", "3")]["alias"] == "Третя" and top()["what"] == "created" and top()["who"] == "ui")
made = top(); d = e.detail(made["id"]); clock[0] += 60
check("undoing a creation deletes it", d["undo"]["delete"] and "видалено" in e.restore(made["id"], d["undo"]["base"], "ui") and ("automation", "3") not in ha.conf and top()["what"] == "deleted" and top()["who"] == "ui")
ha.yaml["automation.pack"]["alias"] = "Пакет 2"; step(e); p = top()
check("a change in a YAML package is seen but cannot be undone from here", p["name"] == "Пакет 2" and e.detail(p["id"])["undo"] is None and "YAML" in e.detail(p["id"])["why"] and refused(e.restore, p["id"], "", "ui", part="YAML"))
check("an unknown id is refused", refused(e.detail, "nope", part="немає"))

# сховище
check("search works by name and entity", len(e.describe("пакет")["items"]) == 1 and e.describe("нема такого")["items"] == [])
with (tmp / "l.jsonl").open("a", encoding="utf-8") as f: f.write("{зіпсовано\n[]\n")
check("a damaged row is skipped", e.describe()["items"][0]["id"] == p["id"])
hc.MAX_ROWS = 5
for k in range(12): ha.conf[("automation", "1")] = auto(f"n{k}"); step(e)
check("the journal is trimmed from the oldest end", 5 <= len(e._rows()) <= 11 and top()["name"] == "n11")
(tmp / "c.json").write_text("{", encoding="utf-8"); e3 = fresh(tmp)
check("an unreadable memory starts a new baseline and keeps the journal", step(e3) == 0 and e3.describe()["ready"] and top(e3)["name"] == "n11")
check("agents cannot write either file", all(agent_guard.blocked({"file_path": str(agent_guard and hc.paths.STATE / n)}, str(hc.paths.STATE)) for n in ("ha_changes.json", "ha_changes.jsonl")))

e3 = fresh(); ha.url = lambda: "http://a"; step(e3); ha.url = lambda: "http://b"; keep = dict(ha.conf); ha.conf = {("automation", "9"): {**auto("Інший дім"), "id": "9"}}
check("another Home Assistant is a new baseline, not a pile of deletions", step(e3) == 0 and step(e3) + step(e3) == 0 and e3.describe()["items"] == [] and e3.describe()["ready"])
ha.conf = keep; del ha.url
# інструмент агента
fac.ha_changes = e
check("an agent sees the list and one change, without the undo ticket", h.mcp_read(fac, "ha_changes", {})["items"] and "undo" not in h.mcp_read(fac, "ha_changes", {"id": top()["id"]}) and refused(h.mcp_read, fac, "ha_changes", {"id": "nope"}, part="немає"))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
