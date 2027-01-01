"""Плагіни (AH-159): довіра й відбиток, описові перевірки й дії, межі безпеки, код plugin.py."""
import json, logging, shutil, time, types
import _env
from aihome_cc import i18n, paths, plugin_api as pa, plugin_yaml as py, plugins as pl, state
from aihome_cc.actions import ActionRegistry, ActionError, Journal
from aihome_cc.checks import CheckRegistry, GROUPS
from aihome_cc.config import Config
from aihome_cc.jobs import JobRegistry

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
cfg = Config(paths.CONFIG)
def facade():
    f = types.SimpleNamespace(config=cfg, checks=CheckRegistry(_env.DATA / "c.json"), journal=Journal(_env.DATA / "j.jsonl"), log=log,
                              jobs=JobRegistry(log, _env.DATA / "none.yaml", _env.DATA / "js.json", _env.DATA / "jl"))
    f.actions = ActionRegistry(f.journal, log); return f
def put(pid, yaml, code=None):
    d = paths.PLUGINS / pid; d.mkdir(parents=True, exist_ok=True); (d / "plugin.yaml").write_text(yaml, encoding="utf-8")
    if code: (d / "plugin.py").write_text(code, encoding="utf-8")
    return d
def load(): f = facade(); p = pl.Plugins(f, log); p.load_all(); return f, p
def row(p, pid): return next(r for r in p.describe()["plugins"] if r["id"] == pid)

GOOD = '''
name: Батарейки
version: "1.2"
en: {Батарейки: Batteries, "Низький заряд": Low battery}
checks:
  - {id: low, title: Низький заряд, device_class: battery, below: 15, except: [sensor.phone_battery], message: "{name}: {state}{unit}"}
actions:
  - {id: lamp, title: Лампа, service: light.turn_on, risk: safe, data: {entity_id: light.a}}
  - {id: scr, title: Скрипт, service: script.turn_on, risk: safe, data: {entity_id: script.open_gate}}
jobs:
  - {id: nightly, title: Нічне, command: [python, '{plugin}/x.py'], daily: "03:00"}
'''
d = put("batteries", GOOD)
f, p = load()
check("found but off until a person enables it", row(p, "batteries")["enabled"] is False and not f.checks.all() and p.loaded == {})
p.set_enabled("batteries", True, "ui")
check("enable asks for a restart and is journaled", row(p, "batteries")["restart"] and f.journal.tail(1)[0]["action"] == "plugin.set" if hasattr(f.journal, "tail") else row(p, "batteries")["restart"])
f, p = load(); r = row(p, "batteries")
check("loaded after restart", (r["checks"], r["actions"], r["jobs"], r["error"], r["restart"], r["version"]) == (1, 2, 1, None, False, "1.2"))
check("english merged", i18n.tr("Батарейки", "en") == "Batteries")
job = {j["id"]: j for j in f.jobs.list()}["batteries.nightly"]
check("job is namespaced and scheduled", job["schedule"] == "щодня о 03:00" and f.jobs._defs["batteries.nightly"]["command"][1] == str(d) + "/x.py")
acts = {a["id"]: a for a in f.actions.list()} if hasattr(f.actions, "list") else {}
check("script action never runs without confirmation", acts["batteries.lamp"]["risk"] == "safe" and acts["batteries.scr"]["risk"] == "confirm")

# ---- умови ----
S = lambda e, v, dc=None, **a: {"entity_id": e, "state": v, "last_changed": "2026-12-26T00:00:00+00:00", "attributes": {"device_class": dc, "friendly_name": e.upper(), "unit_of_measurement": "%", **a}}
py.link = pa.link = types.SimpleNamespace(states=lambda: [S("sensor.a", "9", "battery"), S("sensor.b", "90", "battery"), S("sensor.c", "unknown", "battery"), S("sensor.phone_battery", "3", "battery"), S("sensor.t", "2", "temperature")])
res = f.checks.get("batteries.low").run(None, {}, True)
check("below + device_class + except", res == [("batteries.low:sensor.a", "SENSOR.A: 9 %")])
now = time.mktime(time.strptime("2026-12-27", "%Y-%m-%d"))
E = py.entity_problems
check("state on/off without quotes in YAML", [k for k, _ in E("x", {"title": "t", "entity": "binary_sensor.*", "state": True}, [S("binary_sensor.leak", "on"), S("binary_sensor.ok", "off")], now)] == ["x:binary_sensor.leak"])
check("minutes: too fresh is not a problem", E("x", {"title": "t", "entity": "a.b", "state": "on", "minutes": 99999}, [S("a.b", "on")], now) == [] and len(E("x", {"title": "t", "entity": "a.b", "state": "on", "minutes": 5}, [S("a.b", "on")], now)) == 1)
check("not_state list, above", len(E("x", {"title": "t", "entity": ["a.*"], "not_state": ["on", "idle"]}, [S("a.1", "on"), S("a.2", "dead")], now)) == 1 and len(E("x", {"title": "t", "entity": "a.*", "above": 5}, [S("a.1", "5"), S("a.2", "5.1")], now)) == 1)
check("must_exist", E("x", {"title": "t", "entity": "zz.*", "state": "on", "must_exist": True}, [], now)[0][0] == "x:missing")
check("message braces from HA are not formatted", E("x", {"title": "t", "entity": "a.b", "state": "{0}"}, [S("a.b", "{0}")], now)[0][1] == "A.B: {0} %")
check("tcp closed port", py.tcp_problem("x", {"title": "Порт", "tcp": "127.0.0.1:1", "timeout": 0.3})[0][0] == "x:tcp")

# ---- межі ----
def guard(**a):
    try: py.service_guard({"id": "z", **a}); return False
    except pl.PluginError: return True
check("dangerous domains refused", all(guard(service=s) for s in ("lock.unlock", "cover.open_cover", "valve.open_valve", "alarm_control_panel.alarm_disarm", "siren.turn_on", "nodot")))
check("dangerous targets refused through generic services", guard(service="homeassistant.toggle", data={"entity_id": "cover.gate"}) and guard(service="homeassistant.turn_on", target={"entity_id": ["light.a", "lock.b"]}) and guard(service="light.turn_on", data={"entity_id": "all"}))
check("all in any letter case is refused", guard(service="switch.turn_on", data={"entity_id": "ALL"}) and guard(service="switch.turn_on", target={"entity_id": [" All "]}))
check("areas and system services refused", guard(service="light.turn_on", target={"area_id": "k"}) and guard(service="homeassistant.restart") and not guard(service="light.turn_on", data={"entity_id": "light.a"}))

put("batteries", GOOD + "\n# правка\n"); f, p = load()
check("changed files → not loaded, asks again", not f.checks.all() and "змінились" in row(p, "batteries")["error"] and row(p, "batteries")["changed"])
p.set_enabled("batteries", True, "ui"); r = row(p, "batteries")
check("confirmed again → restart offered", r["restart"] and not r["changed"])
f, p = load(); check("works after confirmation", row(p, "batteries")["error"] is None)

put("bad_yaml", "name: [x"); put("no_cond", "name: N\nchecks: [{id: a, title: A, entity: sensor.x}]"); put("gate", "name: G\nactions: [{id: g, title: G, service: cover.open_cover, data: {entity_id: cover.gate}}]")
put("newer", "name: N\napi: 99"); put("boom", "name: B", "def setup(api):\n    raise RuntimeError('ой')\n"); put("nosetup", "name: B", "x = 1\n"); put("BadId", "name: X")
p2 = pl.Plugins(facade(), log)
refused = 0
for x in ("bad_yaml", "newer"):
    try: p2.set_enabled(x, True, "ui")
    except pl.PluginError: refused += 1
for x in ("../x", "nope", "BadId"):
    try: p2.set_enabled(x, True, "ui")
    except pl.PluginError: refused += 1
check("cannot enable a broken or unknown plugin", refused == 5)
for x in ("no_cond", "gate", "boom", "nosetup"): p2.set_enabled(x, True, "ui")
f, p = load(); err = {k: v["error"] for k, v in p.loaded.items()}
check("one broken plugin does not stop the others", err["batteries"] is None and "умови" in err["no_cond"] and "замки" in err["gate"] and "ой" in err["boom"] and "setup" in err["nosetup"])
check("problems are visible on the overview", {x["id"] for x in p.problems()} == {"plugin:no_cond", "plugin:gate", "plugin:boom", "plugin:nosetup"} and all(x["state"] == "warn" for x in p.problems()))
for x in ("no_cond", "gate", "boom", "nosetup"): p.set_enabled(x, False, "ui")

# ---- plugin.py ----
put("coded", "name: Код\ngroups: [{id: media, title: Медіа}]", '''
from .helper import VALUE
def setup(api):
    class E(api.Engine):
        name = "coded_engine"
        def tick(self): return {"v": VALUE}
    api.engine(E, "Мій двигун", interval_sec=60)
    api.check("mine", "Моя", "media", ("mine:",), "добре", lambda wd, mem, auth: [("mine:1", "погано")])
    api.status("media", lambda tel: [{"id": "m", "title": str((tel.get("coded_engine") or {}).get("v")), "state": "ok"}])
    api.action("mine.go", "Дія", "confirm", "пояснення", lambda params: "ok")
''')
(paths.PLUGINS / "coded" / "helper.py").write_text("VALUE = 7\n", encoding="utf-8")
p.set_enabled("coded", True, "ui"); f, p = load()
check("code plugin: engine, check, group, status, relative import", p.loaded["coded"]["error"] is None and p.engines[0].tick() == {"v": 7} and "media" in GROUPS and p.items({"coded_engine": {"v": 7}})["media"][0]["title"] == "7" and state.ENGINE_TITLES["coded_engine"] == "Мій двигун")
p.status.append(("coded", "media", lambda tel: 1 / 0)); check("failing status row is shown, not raised", any("не віддав стан" in x["title"] for x in p.items({})["media"]))
put("clash", "name: C", "def setup(api):\n    api.check('other', 'x', 'media', ('mine:',), 'k', lambda *a: [])\n"); p.set_enabled("clash", True, "ui"); p.set_trusted("coded", True, "ui"); f, p = load()
check("a trusted plugin runs; prefix clash refused", "зайнятий" in ((p.loaded["coded"]["error"] or "") + (p.loaded["clash"]["error"] or "")) and row(p, "coded")["trusted"])
# ---- приклади з документації ----
for ex in (_env.CORE.parent / "docs" / "examples").iterdir():
    shutil.copytree(ex, paths.PLUGINS / ex.name); p.set_enabled(ex.name, True, "ui")
f, p = load(); py.link.states = lambda max_age=20: [S("light.a", "on")]
check("documentation examples load", p.loaded["low_batteries"]["error"] is None and p.loaded["hello_code"]["error"] is None and f.checks.get("hello_many").run(None, {}, True) == [])
# ---- AH-268: список «не чіпати» діє й на дії плагінів, у момент виклику ----
from aihome_cc import ha_tools
sent = []
py.link.request = lambda m, path, body=None, timeout=20: sent.append(path)
ha_tools._states = lambda: [S("light.a", "on")]; ha_tools._registry = lambda: {}
f.protect = types.SimpleNamespace(patterns=lambda: [])
pv = f.actions.preview("batteries.lamp")
check("a described action tells what would happen, and sends nothing", pv == ["«LIGHT.A»: уже увімкнено, нічого не зміниться."] and sent == [] or print(pv))
r1 = f.actions.run("batteries.lamp", "ui")
f.protect = types.SimpleNamespace(patterns=lambda: ["light.a"])
r2 = f.actions.run("batteries.lamp", "ui")
check("a plugin action runs until the owner protects its entity, then it is refused and nothing is sent", r1["ok"] and sent == ["/api/services/light/turn_on"] and not r2["ok"] and "захистив" in str(r2))

# ---- довіра й печатка у теці стану (AH-269) ----
from aihome_cc import seal as sl
class Ring:
    def __init__(self): self.d = {}
    def get_password(self, s, u): return self.d.get((s, u))
    def set_password(self, s, u, v): self.d[(s, u)] = v
ring = Ring(); seal = sl.Seal(log, lambda: ring, "T")
sf = _env.DATA / "plugins_sealed.json"
def sload(): f = facade(); p = pl.Plugins(f, log, state_file=sf, seal=seal); p.load_all(); return f, p
cfg.set("plugins.trusted", ["coded", "No Such!"]); sf.write_text(json.dumps({"batteries": "stale-fingerprint"}), encoding="utf-8")
f, p = sload()
raw = json.loads(sf.read_text(encoding="utf-8"))
check("trust moves from config.yaml into the state file once, sealed, with a journal row", raw["_v"] == 2 and raw["trusted"] == ["coded"] and raw["on"] == {"batteries": "stale-fingerprint"}
      and isinstance(raw.get("seal"), str) and cfg.get("plugins.trusted") == [] and row(p, "coded")["trusted"] and "coded" in p.loaded
      and any(e["action"] == "plugin.trust" for e in f.journal.tail(20)))
cfg.set("plugins.trusted", ["clash"]); f, p = sload()
check("a line added to config.yaml later no longer runs a plugin, and the owner is told", "clash" not in p.loaded and not row(p, "clash")["trusted"] and p.describe()["ignored"] == ["clash"]
      and any(x["id"] == "plugin:config-trusted" for x in p.problems()) and cfg.get("plugins.trusted") == []
      and any(e["action"] == "plugin.trust" and not e["ok"] for e in f.journal.tail(20)))
f, p = sload()
check("the dead line is removed, so the note does not come back on the next start", p.describe()["ignored"] == [] and not any(x["id"] == "plugin:config-trusted" for x in p.problems()))
try: p.set_trusted("clash", False, "ui"); check("withdrawing trust from a plugin that is off does not switch it on", False)
except pl.PluginError: check("withdrawing trust from a plugin that is off does not switch it on", "clash" not in p._on)
try: p.set_trusted("clash", True, "ui"); check("trust only for a plugin that is on", False)
except pl.PluginError: check("trust only for a plugin that is on", True)
p.set_enabled("hello_code", True, "ui"); p.set_trusted("hello_code", True, "ui")
(paths.PLUGINS / "hello_code" / "plugin.py").write_text((paths.PLUGINS / "hello_code" / "plugin.py").read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
f, p = sload()
check("a trusted plugin loads after its files change", p.loaded["hello_code"]["error"] is None and not row(p, "hello_code")["changed"])
p.set_trusted("hello_code", False, "ui"); f, p = sload()
check("trust withdrawn: the files as they are now become the reference", p.loaded["hello_code"]["error"] is None and not row(p, "hello_code")["trusted"])
(paths.PLUGINS / "hello_code" / "plugin.py").write_text((paths.PLUGINS / "hello_code" / "plugin.py").read_text(encoding="utf-8") + "\n# again\n", encoding="utf-8")
f, p = sload()
check("and the next change needs a confirmation again", "змінились" in (p.loaded["hello_code"]["error"] or ""))
p.set_enabled("coded", False, "ui")
check("switching a trusted plugin off drops its trust too", not row(p, "coded")["trusted"] and not row(p, "coded")["enabled"])
# файл стану підправили не через Mozok
raw = json.loads(sf.read_text(encoding="utf-8")); raw["trusted"] = ["clash"]; raw["on"]["clash"] = "x"; sf.write_text(json.dumps(raw), encoding="utf-8")
f, p = sload()
check("a state file edited behind Mozok's back enables nothing at all", p.unsigned and p.loaded == {} and p.describe()["unsigned"] and not any(r["enabled"] for r in p.describe()["plugins"])
      and any(x["id"] == "plugin:unsigned" for x in p.problems()) and any(e["action"] == "plugin.unsigned" for e in f.journal.tail(20)))
sf.write_text(json.dumps({"clash": "x"}), encoding="utf-8"); f, p = sload()
check("an old-style file dropped in place of the sealed one is not taken for an upgrade", p.unsigned and p.loaded == {})
sf.unlink(); f, p = sload()
check("a deleted sealed file is told apart from a new install", p.unsigned and p.loaded == {} and not p.describe()["unreadable"])
d = p.reset("ui"); f, p = sload()
check("the owner starts the list anew without switching anything on: the note goes away and nothing loads", not d["unsigned"] and d["sealed"] and not p.unsigned and p.loaded == {}
      and json.loads(sf.read_text(encoding="utf-8"))["on"] == {})
n_set = sum(e["action"] == "plugin.set" for e in f.journal.tail(50))
check("starting anew does nothing when there is nothing to forgive", p.reset("ui")["unsigned"] is False and sum(e["action"] == "plugin.set" for e in f.journal.tail(50)) == n_set)
p.set_enabled("batteries", True, "ui")
# файл не читається: нічого не вмикаємо й нічого поверх не пишемо, доки людина не скаже
sf.write_text("{oops", encoding="utf-8"); f, p = sload()
check("an unreadable state file enables nothing and is left as it is", p.unsigned and p.describe()["unreadable"] and p.loaded == {} and sf.read_text(encoding="utf-8") == "{oops"
      and any(x["id"] == "plugin:unsigned" and "не читається" in x["title"] for x in p.problems()))
p.reset("ui")
kept = [x for x in sf.parent.glob("plugins_sealed.broken-*.json")]
check("starting anew keeps the unreadable file as a copy", len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "{oops" and not p.unsigned
      and isinstance(json.loads(sf.read_text(encoding="utf-8")).get("seal"), str))
# файл нового вигляду без печатки (сховище паролів тоді не працювало): запечатується, щойно сховище є
ring3 = Ring(); sf3 = _env.DATA / "plugins_unsealed.json"
sf3.write_text(json.dumps({"_v": 2, "on": {}, "trusted": []}), encoding="utf-8")
p3 = pl.Plugins(facade(), log, state_file=sf3, seal=sl.Seal(log, lambda: ring3, "T"))
check("and the journal says the list was sealed", any(e["action"] == "plugin.seal" for e in p3.facade.journal.tail(20)))
check("a new-style file without a seal gets one as soon as the store works", isinstance(json.loads(sf3.read_text(encoding="utf-8")).get("seal"), str) and p3.describe()["sealed"] and not p3.unsigned)
raw3 = json.loads(sf3.read_text(encoding="utf-8")); raw3.pop("seal"); raw3["trusted"] = ["clash"]; sf3.write_text(json.dumps(raw3), encoding="utf-8")
check("and after that the same file without a seal is a change behind Mozok's back", pl.Plugins(facade(), log, state_file=sf3, seal=sl.Seal(log, lambda: ring3, "T")).unsigned)
class Down:
    def get_password(self, s, u): raise RuntimeError("no keyring")
    def set_password(self, s, u, v): raise RuntimeError("no keyring")
sf4 = _env.DATA / "plugins_nostore.json"
p4 = pl.Plugins(facade(), log, state_file=sf4, seal=sl.Seal(log, lambda: Down(), "T")); p4.set_enabled("batteries", True, "ui")
check("without the password store plugins still work, and the window says the list has no seal", not p4.unsigned and not p4.describe()["sealed"]
      and "seal" not in json.loads(sf4.read_text(encoding="utf-8")))
p.set_enabled("batteries", True, "ui"); f, p = sload()
check("the owner switches a plugin on again: the file is sealed and loads", not p.unsigned and "batteries" in p.loaded and json.loads(sf.read_text(encoding="utf-8"))["on"].keys() == {"batteries"})
from aihome_cc import agent_guard
st = str(_env.DATA / "state")
check("the file guard keeps agents away from the plugin state file", agent_guard.blocked({"file_path": st + "/plugins.json"}, st, "", "Write")
      and not agent_guard.blocked({"file_path": str(_env.DATA / "plugins" / "x" / "plugin.py")}, st, "", "Write"))
print(f"{ok} ok, {fail} fail")
