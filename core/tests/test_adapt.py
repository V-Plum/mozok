"""Шар адаптації (AH-197): що можна змінити, «було → стане», знімки, печатка, стандартний режим, власні перевірки."""
import datetime, json, logging, os, pathlib, re, tempfile, types
import _env  # noqa: F401
from aihome_cc import adapt as ad, agent_gateway as g, agent_guard, checks, i18n, mcp_http, state, vitals
from aihome_cc.lifecycle import Lifecycle
from aihome_cc.seal import Seal

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part="", **k):
    try: fn(*a, **k); return False
    except (ad.AdaptError, g.GatewayError) as e: said.append(str(e)); return part in str(e)
said = []
logging.disable(logging.CRITICAL)
now = [1_800_000_000.0]; log = logging.getLogger("t")
S = {"sensor.load": ("1500", "W"), "sensor.load2": ("900", "W"), "sensor.soc": ("80", "%"), "sensor.rack": ("24", "°C"), "sensor.mode": ("eco", None), "weather.home": ("sunny", None)}
def states(): return [{"entity_id": k, "state": v, "attributes": {"unit_of_measurement": u} if u else {}} for k, (v, u) in S.items()]
ad.ht._states = states
class Ring:
    def __init__(self): self.d = {}
    def get_password(self, s, a): return self.d.get((s, a))
    def set_password(self, s, a, v): self.d[(s, a)] = v
d = pathlib.Path(tempfile.mkdtemp()); ring = Ring(); seal = Seal(log, keyring_fn=lambda: ring, home=d); jr, woke = [], []
class Journal:
    def add(self, *a): jr.append(a)
    def tail(self, n): return []
conf = {"vitals": {"power": {"load": "sensor.load"}, "weather": "weather.home"}}
fac = types.SimpleNamespace(journal=Journal(), run_engine_now=woke.append, config=types.SimpleNamespace(get=lambda k, dflt=None: conf.get(k, dflt)), telegram=None, ops=None, tg_approve=None)
def new():
    a = fac.adapt = ad.Adapt(fac, log, seal=seal, state=d / "adapt.json", boot=d / "boot.json", now=lambda: now[0], timer=False)
    fac.vitals = vitals.Vitals(fac, log, ha=types.SimpleNamespace(get=lambda *x, **k: states()), sampler=lambda: {}, health_file=d / "h.json", thread=False); return a
a = new()

# ---- стандарт ----
v = a.describe(); check("nothing is changed", v["standard"] is False and not v["sections"] and not v["snaps"] and not v["note"] and fac.vitals.cfg == conf["vitals"] and a.section("overview") is None and a.run() == [] and a.rows() == [])

# ---- що не можна ----
for name, val in {"rights": {}, "security": {}, "updates": {}}.items(): check("no such section: " + name, refused(a.clean, name, val, part="не адаптують"))
bad = {"vitals": ["x", {}, {"token": 1}, {"power": {"load": "sensor.none"}}, {"power": {"load": "sensor.soc"}}, {"power": {"battery_soc": "sensor.load"}}, {"power": {"x": None}}, {"weather": "sensor.load"}, {"car": {"name": " "}}, {"power": {"load": ["sensor.load"]}}],
       "overview": ["x", {}, {"order": ["nope"]}, {"order": ["ha", "ha"]}, {"hidden": "ha"}, {"order": [1]}, {"off": []}],
       "checks": [{}, [], [{"id": "A", "title": "t", "entity": "sensor.rack", "when": "above", "value": 1}], [{"id": "a", "title": "", "entity": "sensor.rack", "when": "above", "value": 1}], [{"id": "a", "title": "t", "entity": "sensor.no", "when": "above", "value": 1}],
                  [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "over", "value": 1}], [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "above", "value": "1"}], [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "above", "value": True}],
                  [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "above", "value": float("nan")}], [{"id": "a", "title": "t", "entity": "sensor.mode", "when": "above", "value": 1}], [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "unavailable", "value": 1}],
                  [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "is"}], [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "above", "value": 1, "minutes": -1}], [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "above", "value": 1, "severity": "ok"}],
                  [{"id": "a", "title": "t", "entity": "sensor.rack", "when": "above", "value": 1}] * 2, [{"id": f"a{i}", "title": "t", "entity": "sensor.rack", "when": "above", "value": 1} for i in range(21)]]}
for name, vals in bad.items():
    for x in vals: check(f"refused: {name} {str(x)[:60]}", refused(a.put, name, x, "ui"))
check("none of it left a trace", not (d / "adapt.json").exists() and not jr)

# ---- запит агента ----
gw = g.AgentGateway(fac, log, approvals=g.Approvals(d / "ap.json"), rules=g.Rules(d / "rules.json")); gw._effects = lambda *x: []
RACK = {"id": "rack", "title": "Серверна гаряча: увага", "entity": "sensor.rack", "when": "above", "value": 30, "minutes": 5}
r = gw.call("adapt_set", {"section": "vitals", "value": {"power": {"load": "sensor.load2"}}, "why": "Новий лічильник"}, "mcp:Помічник"); rec = gw.approvals.pending()[0]
check("a change is a request with before → after and the agent's reason", r["status"] == "approval_required" and "споживання: sensor.load → sensor.load2" in rec["summary"] and "слова агента): Новий лічильник" in rec["summary"] and rec["risk"] == "confirm")
check("there is no standing permission for it", rec["rule"] is None and refused(gw.decide, rec["id"], True, "ui", always=True) and gw.approvals.get(rec["id"])["state"] == "pending")
check("until it is allowed nothing changes", fac.vitals.cfg == conf["vitals"])
out = gw.decide(rec["id"], True, "ui"); check("allowed: the figure is another one, the rest stays", out["ok"] and fac.vitals.cfg == {"power": {"load": "sensor.load2"}, "weather": "weather.home"} and conf["vitals"]["power"]["load"] == "sensor.load" or print(out))
check("the author and the reason stay", a.describe()["sections"][0]["why"] == "Новий лічильник" and "Помічник" in a.describe()["sections"][0]["by"] and jr[-1][1] == "adapt.change")
check("nothing to change, no reason, no value", refused(gw.call, "adapt_set", {"section": "vitals", "value": {"power": {"load": "sensor.load2"}}, "why": "x"}, "mcp:П", part="Нічого не зміниться") and refused(gw.call, "adapt_set", {"section": "vitals", "value": None, "why": " "}, "mcp:П", part="why") and refused(gw.call, "adapt_set", {"section": "vitals", "why": "x"}, "mcp:П", part="value"))
gw.call("adapt_set", {"section": "checks", "value": [RACK], "why": "спека"}, "mcp:П"); rid = gw.approvals.pending()[0]["id"]; a.put("overview", {"order": ["backups", "ha"], "hidden": ["pc"]}, "ui")
out = gw.decide(rid, True, "ui"); check("the layer changed while the request waited: not applied", out["ok"] is False and "вже змінено" in out["result"] and a.section("checks") is None)
gw.call("adapt_set", {"section": "checks", "value": [RACK], "why": "спека"}, "mcp:П"); out = gw.decide(gw.approvals.pending()[0]["id"], True, "ui"); check("asked again: applied", out["ok"])
got = gw.call("adapt_state", {}, "mcp:П")["result"]; check("the agent sees what there is and what can be changed", got["layer"]["checks"][0]["id"] == "rack" and set(got["sections_available"]) == {"vitals", "overview", "checks"} and "ha" in got["cards"])
tl = {t["name"].removeprefix("mozok_"): t for t in mcp_http.tool_list()}; check("the tools are offered; a value may be anything", tl["adapt_set"]["inputSchema"]["properties"]["value"] == {} and "adapt_state" in tl)

# ---- власні перевірки ----
reg = []; ad.register(types.SimpleNamespace(register=reg.append), a); check("registered in a group of its own, the last one", list(checks.GROUPS)[-1] == reg[0].group == "own" and reg[0].prefixes == ("own:",))
check("not looked at yet: nothing is claimed", a.rows()[0]["state"] == "unknown")
check("fine", a.run() == [] and a.rows()[0]["state"] == "ok" and a.rows()[0]["detail"] == "sensor.rack вище за 30 понад 5 хв" or print(a.rows()))
S["sensor.rack"] = ("31", "°C"); check("too early", a.run() == []); now[0] += 301; check("five minutes later it is a problem", a.run() == [("own:rack", "Власна перевірка «Серверна гаряча: увага»: 31")] and a.rows()[0]["state"] == "warn" or print(a.run()))
S["sensor.rack"] = ("unavailable", "°C"); check("no answer is not «recovered»", len(a.run()) == 1); S["sensor.rack"] = ("29", "°C"); check("recovered", a.run() == [])
keep = S.pop("sensor.rack"); check("missing once is not gone", a.run() == []); check("the entity is gone: said, and the card is not green", "більше немає" in a.run()[0][1] and a.rows()[0]["state"] == "warn"); S["sensor.rack"] = keep; a.run(); check("…back", a.rows()[0]["state"] == "ok")
S["sensor.rack"] = ("35", "°C"); a.run(); now[0] += 301; a.run(); a.put("checks", [dict(RACK, value=40)], "ui"); check("a changed check starts clean", a.rows()[0]["state"] == "unknown" and a.run() == [])
fac.ops = types.SimpleNamespace(settling=lambda: True)
try: a.run(); check("Home Assistant is restarting: the watchdog keeps what it knew", False)
except RuntimeError: check("Home Assistant is restarting: the watchdog keeps what it knew", True)
fac.ops = None
a.put("checks", [dict(RACK, id="gone", when="unavailable", minutes=0) | {"value": None}, dict(RACK, id="eco", when="is", value="eco", entity="sensor.mode", minutes=0)], "ui"); S["sensor.rack"] = ("unavailable", None)
check("«unavailable» and «is»", [k for k, _ in a.run()] == ["own:gone", "own:eco"]); S["sensor.rack"] = ("24", "°C")

T = datetime.datetime.fromtimestamp(now[0] - 3600, datetime.timezone.utc).isoformat(); a.put("checks", [dict(RACK, id="eco", when="is", value="eco", entity="sensor.mode", minutes=30)], "ui"); check("how long a state lasts is known by the home itself", a._look([{"entity_id": "sensor.mode", "state": "eco", "last_changed": T}][0] and {"sensor.mode": {"state": "eco", "last_changed": T}}, {}) and True)
a.put("checks", [dict(RACK, id="eco", when="is", value="eco понад 5 хв", entity="sensor.mode", minutes=0)], "ui"); check("a value cannot pass for «for more than N min»", a._cond(a.section("checks")[0]).endswith("дорівнює «eco понад 5 хв»"))
for v in ("unavailable", "unknown", "x" * 61, " eco", "«eco»"): check(f"a check that could never fire is refused: {v[:12]}", refused(a.put, "checks", [dict(RACK, when="is", value=v)], "ui"))
check("an id with a line break", refused(a.put, "checks", [dict(RACK, id="rack\n")], "ui"))

# ---- справжній вартовий: чого він не має казати ----
from aihome_cc.engines import watchdog_engine as we
from aihome_cc.extensions import ext
sent, wdrawn, maint = [], [], [False]
WD = types.SimpleNamespace(CFG={}, check_ha_reachable=lambda: True, in_maintenance=lambda k: maint[0], _ha_state=lambda e: None, write_heartbeat=lambda: None)
R = checks.CheckRegistry(d / "checks.json"); ad.register(R, a); fac.checks, fac.incidents = R, types.SimpleNamespace(withdraw=lambda k, *x: wdrawn.extend(k))
W = we.WatchdogEngine(fac, log); ext.watch = lambda: WD; W._save_state = lambda: None; W._emit = lambda k, msg, sev, kind, **x: sent.append((k, kind))
def tick(): sent.clear(); W.tick(); return list(sent)
def swap():                                      # перезапуск ядра: пам'ять шару нова, проблеми вартового лишились
    n = new(); n.steady(); R._checks.clear(); ad.register(R, n); return n
S["sensor.rack"] = ("35", "°C"); W._prev_problems = {}; a.put("checks", [dict(RACK, minutes=0)], "ui"); x1, x2 = tick(), tick(); check("a problem is told once", (x1, x2) == ([("own:rack", we.NEW)], []) or print(x1, x2, W._checks))
a.put("checks", [RACK], "ui"); check("a changed condition: dropped quietly, not «recovered»", tick() == [] and "own:rack" in wdrawn and not W._prev_problems)
now[0] += 301; check("…and it counts from the start", tick() == [("own:rack", we.NEW)]); a.put("checks", [dict(RACK, title="Інша назва")], "ui"); check("only the title changed: the same problem goes on", tick() == [] and W._prev_problems)
a = swap(); check("the core restarted: the problem goes on though the minutes start over", tick() == [] and a.rows()[0]["state"] == "warn"); S["sensor.rack"] = ("unavailable", "°C"); a = swap(); check("…also when the sensor is silent just then", tick() == [] and a.rows()[0]["state"] == "warn")
S["sensor.rack"] = ("20", "°C"); check("really recovered: said", tick() == [("own:rack", we.RESOLVED)]); S["sensor.rack"] = ("unavailable", "°C"); tick(); check("no answer: the row is not green", a.rows()[0]["state"] == "unknown")
S["sensor.rack"] = ("35", "°C"); tick(); now[0] += 301; tick(); a.change({"standard": True}, "ui"); check("standard mode: quiet", tick() == [] and not W._prev_problems); a.change({"standard": False}, "ui"); tick(); now[0] += 301; tick(); a.change({"reset": "checks"}, "ui"); check("the check is removed: quiet", tick() == [] and not W._prev_problems)
maint[0] = True; S["sensor.rack"] = ("unavailable", "°C"); a.put("checks", [dict(RACK, when="unavailable", minutes=0) | {"value": None}], "ui"); check("a planned restart of Home Assistant: quiet", tick() == []); maint[0] = False; check("…after it: told", tick() == [("own:rack", we.NEW)]); S["sensor.rack"] = ("24", "°C"); tick()
maint[0] = True; S["sensor.rack"] = ("35", "°C"); a.put("checks", [dict(RACK, minutes=0)], "ui"); check("…but real heat during it is told at once", tick() == [("own:rack", we.NEW)]); maint[0] = False
def mid(change):                                 # власник натискає, поки вартовий чекає на Home Assistant
    def slow():
        got = states(); ad.ht._states = states; change(); return got
    ad.ht._states = slow
mid(lambda: a.change({"reset": "checks"}, "ui")); check("removed in the middle of a pass: quiet", tick() == [] and tick() == [] and not W._prev_problems)
a.put("checks", [dict(RACK, minutes=0)], "ui"); tick(); mid(lambda: a.put("checks", [dict(RACK, value=40, minutes=0)], "ui")); check("changed in the middle of a pass: quiet", W._prev_problems and tick() == [] and tick() == [] and not W._prev_problems)
a.put("checks", [dict(RACK, minutes=0)], "ui"); tick(); mid(lambda: a.put("checks", [dict(RACK, value=40, minutes=0)], "ui")); S["sensor.rack"] = ("unavailable", "°C"); check("…and the new check does not inherit the old problem", tick() == [] and tick() == [] and not W._prev_problems)
S["sensor.rack"] = ("24", "°C"); tick(); keep = S.pop("sensor.rack"); tick(); check("gone", tick() == [("own:rack", we.NEW)]); a = swap(); S["sensor.rack"] = ("unavailable", "°C"); W.tick(); check("the core restarted and the entity is back, though silent: it is not called gone", a.rows()[0]["detail"] != "сутності більше немає" and "own:rack" not in W._prev_problems); S["sensor.rack"] = ("24", "°C"); tick()
stamp, seal.stamp = seal.stamp, lambda *x: None; a._mark(3); n = len(jr); a = swap() if False else new(); R._checks.clear(); ad.register(R, a); check("three bad starts and the switch-off cannot be written: still not silent", tick() == [("own:layer", we.NEW)] and a.describe()["note"] == ad.AUTO and jr[n][1] == "adapt.standard"); seal.stamp = stamp; a.steady(); a = swap(); tick()
good = (d / "adapt.json").read_bytes(); (d / "adapt.json").write_text("{}", encoding="utf-8"); n = len(jr); a = swap(); check("the layer was tampered with: a problem and a journal row, not silence", tick() == [("own:layer", we.NEW)] and a.rows()[0]["state"] == "warn" and jr[n][1] == "adapt.standard")
(d / "adapt.json").write_bytes(good); read, ring.get_password = ring.get_password, lambda *x: (_ for _ in ()).throw(RuntimeError()); a = swap(); check("the password store is silent: it is not called tampering, nothing can be overwritten", a.describe()["off"] and not a.describe()["changed"] and refused(a.change, {"accept": True}, "ui") and refused(a.put, "overview", {"hidden": ["pc"]}, "ui", part="Сховище") and (d / "adapt.json").read_bytes() == good)
ring.get_password = read; tick(); check("…and once it answers the layer is back by itself", a.section("checks") and not a.describe()["note"])
def down(): raise ad.ht.HaToolError("Home Assistant не відповідає.")
ad.ht._states = down; keep = a.describe()["snaps"][0]["id"]; a.change({"rollback": keep}, "ui"); a.change({"reset": "vitals"}, "ui"); check("Home Assistant is down: rolling back still works, a new value does not", refused(a.put, "vitals", {"weather": "weather.home"}, "ui")); ad.ht._states = states
boom, fac.journal.add = fac.journal.add, lambda *x: 1 / 0; a.put("overview", {"hidden": ["pc"]}, "ui"); fac.journal.add = boom; check("a busy journal does not make a written change «failed»", a.section("overview") == {"hidden": ["pc"]})
raw = json.loads((d / "adapt.json").read_text("utf-8")); raw["snaps"] = [{"id": "old1", "at": 1, "by": "ui", "what": "x", "layer": {"checks": [dict(RACK, when="old")], "overview": {"order": ["pc", "old_card"]}}, "meta": {}}]; raw["layer"] = {"overview": {"order": ["ha", "old_card"]}, "vitals": {"power": {"load": "sensor.load", "old": "x"}, "old": {}}, "checks": [dict(RACK, when="old")]}; a._save(raw); a = swap()
check("what a later version no longer knows is left out", a.section("overview") == {"order": ["ha"]} and a.section("vitals") == {"power": {"load": "sensor.load"}} and a.section("checks") is None and a.describe()["sections"])
a.change({"rollback": "old1"}, "ui"); check("…from an old snapshot too", a.section("overview") == {"order": ["pc"]} and a.section("checks") is None and a.describe()["sections"])
check("a client that sends the object as text", gw.call("adapt_set", {"section": "overview", "value": '{"hidden": ["pc"]}', "why": "x"}, "mcp:Т")["status"] == "approval_required"); gw.decide(gw.approvals.pending()[0]["id"], False, "ui")
a.change({"reset": "all"}, "ui"); a._save(a._empty()); a.put("vitals", {"power": {"load": "sensor.load2"}}, "ui"); a.put("overview", {"order": ["ha"]}, "ui"); a.put("checks", [dict(RACK)], "ui"); a.put("checks", [dict(RACK), dict(RACK, id="b")], "ui")

# ---- знімки ----
n = len(a.describe()["snaps"]); first = a.describe()["snaps"][-1]["id"]
gw.call("adapt_rollback", {"snapshot": first}, "mcp:П"); rec = gw.approvals.pending()[0]; check("a rollback asks too, and says what will be lost", "[Власні перевірки]" in rec["summary"] and "- «Серверна" in rec["summary"]); gw.decide(rec["id"], True, "ui")
check("back to the very beginning", a.section("checks") is None and a.section("vitals") is None and fac.vitals.cfg == conf["vitals"] and len(a.describe()["snaps"]) == n + 1)
a.change({"rollback": a.describe()["snaps"][0]["id"]}, "ui"); check("…and the rollback itself can be undone", len(a.section("checks")) == 2)
check("no such snapshot", refused(a.change, {"rollback": "x"}, "ui", part="немає") and refused(a.change, {"rollback": 5, "reset": "zzz"}, "ui", part="Нічого"))
a.change({"reset": "checks"}, "ui"); check("one section back to standard", a.section("checks") is None and a.section("overview"))
for i in range(30): a.put("overview", {"order": [["ha", "pc"], ["pc", "ha"]][i % 2]}, "ui")
check("twenty snapshots at most", len(a.describe()["snaps"]) == ad.KEEP)
real = fac.vitals.describe; fac.vitals.describe = lambda: 1 / 0; was = (d / "adapt.json").read_bytes(); check("the trial load fails: nothing is written, nothing is changed", refused(a.put, "overview", {"hidden": ["pc"]}, "ui", part="Пробне") and (d / "adapt.json").read_bytes() == was and "hidden" not in a.section("overview")); fac.vitals.describe = real

# ---- стандартний режим ----
a.change({"standard": True}, "ui"); check("standard mode: the layer is kept and has no effect", a.section("overview") is None and a.describe()["standard"] and a.describe()["sections"]); a = new(); check("…also after a restart", a.section("overview") is None)
a.change({"standard": False}, "ui"); check("switched back", a.section("overview")["order"] == ["pc", "ha"])
a.steady(); [new() for _ in range(3)]; check("three starts: still on", fac.adapt.active); a = new(); check("the fourth after three that did not last: the layer is off by itself and says why", not a.active and "не втрималось" in a.describe()["note"] and jr[-1][1] == "adapt.standard")
a.change({"standard": False}, "ui"); a.steady()
for _ in range(6): a = new(); lc = Lifecycle(fac, log); lc.stop_core = lambda: None; ad.time.sleep, keep = lambda s: None, ad.time.sleep; lc._close(); ad.time.sleep = keep
check("stopping on command is not a failure", a.active)
fac.alive_age = lambda: 90; a._timer = later = []; a._timer = later.append; a._mark(2); a._lived(); check("a core that hangs has not «lived»", later == [15] and json.loads((d / "boot.json").read_text())["starts"] == 2); fac.alive_age = lambda: 1; a._lived(); check("…one that works has", json.loads((d / "boot.json").read_text())["starts"] == 0); del fac.alive_age
os.environ["MOZOK_STANDARD"] = "1"; a = new(); check("the start switch", not a.active and a.describe()["forced"]); del os.environ["MOZOK_STANDARD"]

# ---- печатка ----
a = new(); a.steady(); raw = json.loads((d / "adapt.json").read_text("utf-8")); raw["layer"]["checks"] = []; (d / "adapt.json").write_text(json.dumps(raw), encoding="utf-8"); a = new()
check("changed outside Mozok: no effect, said, agents cannot build on it", a.section("overview") is None and "не через Mozok" in a.describe()["note"] and refused(gw.call, "adapt_set", {"section": "overview", "value": None, "why": "x"}, "mcp:П", part="не через Mozok"))
a.change({"accept": True}, "ui"); check("the owner drops it; what was there is kept aside", not a.changed and not a.describe()["note"] and (d / "adapt.bad").exists() and not new().changed)
(d / "adapt.json").unlink(); check("a deleted file is noticed", new().changed); fac.adapt.change({"accept": True}, "ui"); (d / "adapt.json").write_text("{", encoding="utf-8"); check("a damaged one too", new().changed)
check("agents cannot write the files", all(agent_guard.blocked({"file_path": str(ad.paths.STATE / x)}, str(ad.paths.STATE)) for x in ("adapt.json", "adapt_boot.json")))
src = {p.name: p.read_text("utf-8") for p in pathlib.Path(ad.__file__).parent.rglob("*.py")}
check("only three places read the layer", sorted(k for k, s in src.items() if re.search(r"adapt\.section\(|layer\.vitals\(", s)) == ["state.py", "vitals.py"])

# ---- англійською ----
a = fac.adapt; a.change({"accept": True}, "ui"); a.put("vitals", {"power": {"load": "sensor.load2", "grid": None}, "car": {"name": "Авто"}}, "ui"); a.put("overview", {"order": ["ha", "own"], "hidden": ["pc"]}, "ui"); a.put("checks", [RACK, dict(RACK, id="z", when="unavailable", minutes=0) | {"value": None}], "ui")
gw.call("adapt_set", {"section": "checks", "value": None, "why": "Не треба"}, "mcp:П"); s1 = gw.approvals.pending()[0]["summary"]; gw.call("adapt_rollback", {"snapshot": a.describe()["snaps"][-1]["id"]}, "mcp:П"); s2 = gw.approvals.pending()[1]["summary"]
en = i18n.localize(a.describe(), "en"); TXT = [s1, s2, *(x["title"] for x in en["snaps"]), *(x["title"] for x in en["sections"]), *(y["title"] for x in en["sections"] for y in x["diff"]), *(x[3] for x in jr if x[1].startswith("adapt")), ad.CHANGED, ad.AUTO, "Адаптувати Mozok", "Повернути адаптацію Mozok",
      *(x["detail"] for x in a.rows()), "Власна перевірка «Х»: сутності sensor.x більше немає", "Умови, додані саме для цього дому, поверх стандартних перевірок. Перевіряються з кожним обходом вартового, типово раз на 15 хвилин.", ad.NO_VAULT, "Власна перевірка «Х»: 31", "Власна перевірка «Х»: немає відповіді", "Власні перевірки: усе гаразд", "сутності більше немає",
      "Нічого міняти.", "Такого знімка вже немає.", "Зміну не записано на диск. Спробуйте ще раз.", "Пробне завантаження не вдалося, нічого не змінено."]
left = [x for x in TXT if re.search("[а-яіїєґ]", re.sub(r"“[^”]*?увага”|“Х”|Авто|\): .*", "", i18n.tr(x, "en")), re.I)]; check("everything has an English form", not left or print(*map(lambda x: repr(i18n.tr(x, "en")), left), sep="\n"))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
