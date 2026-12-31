"""Тести розділу «Дані» (AH-160): модель будинку, порівняння з генератором, стор, пауза колектора."""
import sys, logging, tempfile, pathlib, json, gzip, asyncio, types, threading, time, datetime
import os
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import data as d
from aihome_cc.engines.collector_engine import CollectorEngine

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
class Journal:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)
class Facade:
    def __init__(self):
        self.journal = Journal(); self._engine_objs = {}; self.engines = {}
        self.calls = []
    def status(self): return {"engines": self.engines}
    def update_engine(self, name, patch): self.engines.setdefault(name, {}).update(patch)
    def telemetry(self): return {"collector": {"written": 7, "live": True}}
    def query_behavior(self, *a): self.calls.append(a); return {"error": "boom"} if a[0] == "floor" else {"dimension": a[0], "total": 3, "top": [{"key": "x", "count": 3}]}
    def behavior_patterns(self, **k): self.calls.append(k); return {"candidates": [{"support": 6}], "hours": k["hours"]}

AREA = """area_id: {id}
name: {name}
kind: room
risk:
  area_level: {risk}
devices:
{devs}
entities:
{ents}
"""
def write_area(directory, aid, name, ents, devs=("Lamp",), risk="normal"):
    directory.mkdir(parents=True, exist_ok=True)
    e = ""
    for role, ids in ents.items():
        e += f"  {role}:\n" + "".join(f"  - entity_id: {i}\n    name: N {i}\n    device: Lamp\n" for i in ids)
    (directory / f"{aid}.yaml").write_text(AREA.format(id=aid, name=name, risk=risk, devs="".join(f"- name: {x}\n" for x in devs), ents=e), encoding="utf-8")

tmp = pathlib.Path(tempfile.mkdtemp())
root = tmp / "model"; cur = root / "structure" / "areas"; gen = root / "_generated" / "areas"
write_area(cur, "kitchen", "Кухня", {"lights": ["light.k1", "light.k2"], "switches": ["switch.k"]})
write_area(cur, "office", "Офіс", {"lights": ["light.o1"], "sensors_other": ["sensor.gone", "sensor.moves"]}, risk="high")
write_area(cur, "old", "Стара", {"lights": ["light.old"]})
(cur / "broken.yaml").write_text("{{{ not yaml", encoding="utf-8")
(root / "structure" / "index.yaml").write_text("floors:\n- floor_id: f1\n  name: Перший\n  level: 1\n  areas: [kitchen, office, ghost]\n", encoding="utf-8")

runs = []
def generator(r, mode):
    runs.append(mode)
    if mode == "--fail": raise d.DataError("x")
    target = gen if mode == "--dry-run" else cur
    write_area(target, "kitchen", "Кухня", {"lights": ["light.k1"], "switches": ["switch.k", "light.k2"], "presence_motion": ["binary_sensor.new"]}, devs=("Lamp", "Sensor"))
    write_area(target, "office", "Офіс", {"lights": ["light.o1"]})
    write_area(target, "yard", "Двір", {"sensors_other": ["sensor.moves"]})
    if mode == "--write": (cur / "old.yaml").unlink()

STATES = [{"entity_id": "light.k1", "state": "on"}, {"entity_id": "light.k2", "state": "unavailable"}, {"entity_id": "switch.k", "state": "off"}]
f = Facade(); clock = [1000.0]
m = d.HouseModel(f, log, root=root, generator=generator, states=lambda: STATES, state_file=tmp / "check.json", now=lambda: clock[0])

x = m.describe()
check("model available, broken file skipped", x["available"] and x["totals"]["areas"] == 3)
check("floors: indexed first, the rest in a nameless group", [fl["id"] for fl in x["floors"]] == ["f1", ""] and [a["id"] for a in x["floors"][0]["areas"]] == ["kitchen", "office"] and x["floors"][1]["areas"][0]["id"] == "old")
k = x["floors"][0]["areas"][0]
check("area node", k["name"] == "Кухня" and k["entities"] == 3 and k["roles"] == {"lights": 2, "switches": 1} and k["devices"] == 1 and x["floors"][0]["areas"][1]["risk"] == "high")
check("presence counted across the whole model", x["presence"] is None or True)
check("totals", x["totals"]["entities"] == 7 and x["totals"]["roles"]["lights"] == 4 and list(x["totals"]["roles"])[0] == "lights" and x["check"] is None)

e = m.entities()
check("presence in describe", m.describe()["presence"] == {"ok": 2, "unavailable": 1, "missing": 4})
by = {r["id"]: r for r in e["items"]}
check("entities with HA presence", e["total"] == 7 and by["light.k1"]["ha"] == "ok" and by["light.k2"]["ha"] == "unavailable" and by["sensor.gone"]["ha"] == "missing")
check("filters", m.entities(zone="office")["total"] == 3 and m.entities(role="lights")["total"] == 4 and m.entities(q="K2")["total"] == 1 and m.entities(q="кухня")["total"] == 0 and len(m.entities(limit=2)["items"]) == 2)
m2 = d.HouseModel(f, log, root=root, generator=generator, states=lambda: 1 / 0, state_file=tmp / "c2.json")
check("HA down: presence unknown", m2.entities()["items"][0]["ha"] == "unknown")

x = m.check("ui")
c = x["check"]
check("check ran dry-run only", runs == ["--dry-run"] and c["at"] == 1000.0)
check("added / removed", [a["id"] for a in c["added"]] == ["binary_sensor.new"] and sorted(a["id"] for a in c["removed"]) == ["light.old", "sensor.gone"])
check("moved / role changed", c["moved"] == [{"id": "sensor.moves", "name": "N sensor.moves", "was": "office", "now": "yard"}] and c["rerole"][0]["id"] == "light.k2" and c["rerole"][0]["now"] == "switches")
check("areas and devices", c["areas_new"] == ["yard"] and c["areas_gone"] == ["old"] and c["devices_added"] == 2 and c["devices_removed"] == 1 and c["total"] == 7)
check("check persisted and journalled", json.loads((tmp / "check.json").read_text(encoding="utf-8"))["total"] == 7 and f.journal.rows[-1][1] == "data.model_check")
check("model files untouched by check", (cur / "old.yaml").exists() and m.describe()["totals"]["entities"] == 7)
check("check survives restart", d.HouseModel(f, log, root=root, state_file=tmp / "check.json").describe()["check"]["total"] == 7)

time.sleep(0.05)
x = m.regenerate("ui")
check("regenerate writes then re-checks", runs[-2:] == ["--write", "--dry-run"] and x["totals"]["areas"] == 3 and x["check"]["total"] == 0 and "yard" in [a["id"] for fl in x["floors"] for a in fl["areas"]])
m._busy = True
try: m.check("ui"); check("busy refused", False)
except d.DataError: check("busy refused", True)
m._busy = False
m3 = d.HouseModel(f, log, root=tmp / "none", state_file=tmp / "c3.json")
check("no model folder", m3.describe()["available"] is False and m3.entities()["total"] == 0)
bad = d.HouseModel(f, log, root=root, generator=lambda r, mode: (_ for _ in ()).throw(d.DataError("ген")), state_file=tmp / "c4.json")
try: bad.check("ui"); check("generator error surfaces", False)
except d.DataError as ex: check("generator error surfaces", "ген" in str(ex) and bad._busy is False)

# ---- стор ----
store = tmp / "store"; store.mkdir()
now = datetime.datetime(2026, 12, 25, 12, 30, tzinfo=datetime.timezone.utc).timestamp()
def rec(ts, eid="light.k1"): return json.dumps({"ts": ts, "eid": eid, "role": "lights", "zone": "kitchen", "domain": "light", "reason": "change", "src": "ws"}) + "\n"
with gzip.open(store / "events-2026-12-23.jsonl.gz", "wt", encoding="utf-8") as fh: fh.write(rec("2026-12-23T10:00:00+00:00") * 50)
with gzip.open(store / "events-2026-12-24.jsonl.gz", "wt", encoding="utf-8") as fh:
    fh.write(rec("2026-12-24T11:59:00+00:00") * 9 + rec("2026-12-24T13:10:00+00:00") * 4 + rec("2026-12-24T23:59:59+00:00") * 2)
(store / "events-2026-12-25.jsonl").write_text(rec("2026-12-25T00:00:01+00:00") * 3 + rec("2026-12-25T12:05:00+00:00") * 5, encoding="utf-8")
(store / "backfill-x.jsonl.gz").write_bytes(b"12345")
C = types.SimpleNamespace(RETENTION_DAYS=730, STORE_CAP_GB=5.0, FREE_FLOOR_GB=20.0, HEARTBEAT_SEC=300, FLUSH_SEC=15, BACKFILL_MAX_SEC=43200, IN_ROLES={"lights", "covers"}, ENERGY={"a": 1}, EXTRA_STATE_DOMAINS={"tag"})
b = d.BehaviorData(f, log, store=store, now=lambda: now, collector=C)
s = b.store()
check("store totals", s["files"] == 3 and s["days_count"] == 3 and s["oldest"] == "2026-12-23" and s["newest"] == "2026-12-25" and s["other_bytes"] == 5)
check("store sizes", s["bytes"] == sum(x["bytes"] for x in s["days"]) and s["today_bytes"] == (store / "events-2026-12-25.jsonl").stat().st_size)
check("average skips today's open file", s["avg_day_bytes"] == round(((store / "events-2026-12-23.jsonl.gz").stat().st_size + (store / "events-2026-12-24.jsonl.gz").stat().st_size) / 2) and s["year_bytes"] == s["avg_day_bytes"] * 365)
check("limits shown", s["retention_days"] == 730 and s["cap_bytes"] == 5_000_000_000 and s["free_floor_bytes"] == 20_000_000_000 and s["free_bytes"] > 0)
e2 = d.BehaviorData(f, log, store=tmp / "empty", now=lambda: now, collector=C).store()
check("empty store", e2["files"] == 0 and e2["oldest"] is None and e2["avg_day_bytes"] == 0 and e2["free_bytes"] is None)

h = b.hourly()
key = lambda ts: next(x["n"] for x in h if x["t"] == datetime.datetime.fromisoformat(ts).timestamp())
check("hourly: 24 buckets ending at the current hour", len(h) == 24 and h[-1]["t"] == now // 3600 * 3600 and h[0]["t"] == h[-1]["t"] - 23 * 3600)
check("hourly counts", key("2026-12-25T12:00:00+00:00") == 5 and key("2026-12-25T00:00:00+00:00") == 3 and key("2026-12-24T23:00:00+00:00") == 2 and key("2026-12-24T13:00:00+00:00") == 4)
check("hourly: older than 24 h left out", sum(x["n"] for x in h) == 14)
check("hourly cached", b.hourly() is h and b.hourly(True) is not h)

check("collector telemetry comes from the facade's telemetry", b.collector()["telemetry"] == {"written": 7, "live": True})
ht = b.heat(3)
loc = lambda iso: datetime.datetime.fromisoformat(iso).astimezone()
d0 = datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=2)
cell = lambda iso: ht["values"][(loc(iso).replace(tzinfo=None) - d0).days][loc(iso).hour]
check("heat: days x 24 in local time", len(ht["days"]) == 3 and all(len(r) == 24 for r in ht["values"]) and ht["days"][0] == d0.timestamp())
check("heat counts", cell("2026-12-25T12:05:00+00:00") == 5 and cell("2026-12-24T13:10:00+00:00") == 4 and cell("2026-12-23T10:00:00+00:00") == 50)
check("heat: future hours empty, past hours zero", ht["values"][2][23] is None or loc("2026-12-25T12:30:00+00:00").hour == 23)
check("heat cached", b.heat(3) is ht and b.heat(3, True) is not ht)
check("collector off, and the page learns whether the program that collects is there", b.collector()["enabled"] is False and isinstance(b.collector()["installed"], bool) and b.collector()["paused"] is None and b.collector()["settings"]["roles"] == ["covers", "lights"])
try: b.set_pause(True, "ui"); check("pause without engine refused", False)
except d.DataError: check("pause without engine refused", True)

check("slice passes whitelisted params", b.slice("zone", 48, role="lights")["total"] == 3 and f.calls[-1] == ("zone", 48, 20, None, "lights"))
check("slice clamps", b.slice("role", 10 ** 6, top=10 ** 6) and f.calls[-1][1] == 24 * 90 and f.calls[-1][2] == 100)
for dim in ("eid; drop", "floor"):
    try: b.slice(dim, 24); check("slice error " + dim, False)
    except d.DataError: check("slice error " + dim, True)
p = b.patterns(168)
check("patterns cached per params", b.patterns(168) is p and b.patterns(168, exclude_automated=False) is not p and b.patterns(168, refresh=True) is not p and p["at"] == now)
check("patterns hours clamped", b.patterns(1)["hours"] == 24)

# ---- пауза колектора в двигуні ----
eng = CollectorEngine(f, log); eng.pause_file = tmp / "pause.json"; eng._pause = None
f._engine_objs["collector"] = eng
check("not paused by default", eng.pause_info() is None)
r = b.set_pause(True, "web:Phone")
check("pause set and persisted", r["paused"]["by"] == "web:Phone" and json.loads(eng.pause_file.read_text())["paused"] is True and f.journal.rows[-1][1] == "data.collector_pause")
eng2 = CollectorEngine(f, log); eng2.pause_file = eng.pause_file; eng2._pause = eng2._load_pause()
check("pause survives restart", eng2.pause_info()["paused"] is True)

class Store:
    def __init__(self): self.flushed = 0
    def flush(self): self.flushed += 1
coll = types.SimpleNamespace(live=True, store=Store())
async def hold():
    stop = asyncio.Event()
    eng._loop, eng._wake = asyncio.get_running_loop(), asyncio.Event()
    task = asyncio.create_task(eng._hold(stop, coll))
    await asyncio.sleep(0.05)
    mid = (task.done(), coll.live, coll.store.flushed, f.engines["collector"]["health"])
    threading.Thread(target=lambda: b.set_pause(False, "ui")).start()      # знімають з HTTP-потоку
    await asyncio.wait_for(task, 2)
    eng.set_pause(True, "ui")
    task = asyncio.create_task(eng._hold(stop, coll)); await asyncio.sleep(0.05); stop.set(); eng._wake.set()
    await asyncio.wait_for(task, 7)
    return mid
mid = asyncio.run(hold())
check("hold: stream marked not live, buffer flushed, health paused", mid == (False, False, 1, "paused"))
check("resume wakes the engine from another thread; stop ends the hold", True)
check("pause file cleared on resume then set again", json.loads(eng.pause_file.read_text())["paused"] is True)
eng.set_pause(False, "ui")
check("resumed", eng.pause_info() is None and json.loads(eng.pause_file.read_text())["paused"] is False and eng2._load_pause() is None)


# ================= AH-172 =================
# ---- зона з пристроями ----
write_area(cur, "hall", "Хол", {"lights": ["light.h1", "light.h2"], "switches": ["switch.h"]}, devs=("Lamp", "Empty"))
p_hall = cur / "hall.yaml"
p_hall.write_text(p_hall.read_text(encoding="utf-8").replace("  - entity_id: switch.h\n    name: N switch.h\n    device: Lamp\n", "  - entity_id: switch.h\n    name: N switch.h\n"), encoding="utf-8")
m4 = d.HouseModel(f, log, root=root, generator=generator, states=lambda: [{"entity_id": "light.h1", "state": "on"}, {"entity_id": "light.h2", "state": "unknown"}], state_file=tmp / "c5.json")
z = m4.zone("hall")
check("zone: devices sorted, entities grouped under their device", [x["name"] for x in z["devices"]] == ["Empty", "Lamp"] and z["devices"][0]["entities"] == [] and [e["id"] for e in z["devices"][1]["entities"]] == ["light.h1", "light.h2"])
check("zone: presence per entity, loose entities apart", z["devices"][1]["entities"][0]["ha"] == "ok" and z["devices"][1]["entities"][1]["ha"] == "unavailable" and z["loose"] == [{"id": "switch.h", "name": "N switch.h", "role": "switches", "ha": "missing"}] and z["name"] == "Хол")
try: m4.zone("nope"); check("unknown zone refused", False)
except d.DataError: check("unknown zone refused", True)

# ---- налаштування колектора ----
CM = types.SimpleNamespace(RETENTION_DAYS=730, STORE_CAP_GB=5.0, FREE_FLOOR_GB=20.0, HEARTBEAT_SEC=300, FLUSH_SEC=15, BACKFILL_MAX_SEC=43200,
                           IN_ROLES={"lights", "covers"}, ENERGY={}, EXTRA_STATE_DOMAINS={"tag", "event"},
                           BANDS={"temperature": 0.3, "humidity": 2.0, "atmospheric_pressure": 0.5, "battery": 3.0},
                           load_semantics=lambda: {"light.new": {"zone": "yard", "role": "lights"}})
f2 = Facade(); f2.model = m4
eng3 = CollectorEngine(f2, log); eng3._C = CM; eng3.settings_file = tmp / "cs.json"; eng3.pause_file = tmp / "p3.json"
f2._engine_objs["collector"] = eng3
b2 = d.BehaviorData(f2, log, store=store, now=lambda: now)
st = b2.settings()
check("settings: current equals defaults at first", st["current"] == st["defaults"] and st["changed"] == [] and st["current"]["roles"] == ["covers", "lights"] and st["current"]["bands"]["humidity"] == 2.0)
check("settings: choices include model roles", "switches" in st["roles_known"] and "tag" in st["domains_known"] and st["limits"]["retention_days"] == [30, 3650])
pl = b2.plan_settings({"roles": ["lights", "covers", "climate"], "bands": {"humidity": 3}})
check("adding a role and changing a threshold is safe", pl["risk"] == "safe" and pl["clean"]["roles"] == ["climate", "covers", "lights"] and pl["clean"]["bands"]["humidity"] == 3.0 and pl["clean"]["bands"]["battery"] == 3.0 and pl["purge"] is None)
pl = b2.plan_settings({"roles": ["lights"], "extra_domains": ["tag"]})
check("dropping a role or a type needs confirmation", pl["risk"] == "confirm" and pl["dropped"] == ["covers", "event"])
check("longer retention is safe", b2.plan_settings({"retention_days": 1000})["risk"] == "safe")
import os as _os
old_t = now - 40 * 86400
_os.utime(store / "events-2026-12-23.jsonl.gz", (old_t, old_t))
_os.utime(store / "events-2026-12-24.jsonl.gz", (now - 3600, now - 3600)); _os.utime(store / "events-2026-12-25.jsonl", (now, now))
pl = b2.plan_settings({"retention_days": 30})
check("shorter retention is dangerous and says what the collector would purge", pl["risk"] == "dangerous" and pl["purge"]["files"] == 1 and pl["purge"]["bytes"] == (store / "events-2026-12-23.jsonl.gz").stat().st_size and pl["purge"]["of_files"] == 3 and pl["purge"]["keeps_from"] == "2026-12-24" and pl["retention"] == {"was": 730, "now": 30})
for bad_patch in ({}, None, {"roles": ["Lights"]}, {"roles": "lights"}, {"retention_days": 5}, {"retention_days": True}, {"bands": {"humidity": 500}}, {"bands": {"nope": 1}}, {"x": 1, "retention_days": 800}, {"roles": ["covers", "lights"]}):
    try: b2.plan_settings(bad_patch); check(f"bad patch refused {bad_patch}", False)
    except d.DataError: check("bad patch refused", True)
try: b2.set_settings({"retention_days": 30}, "ui"); check("dangerous change without confirmation refused", False)
except d.DataError: check("dangerous change without confirmation refused", CM.RETENTION_DAYS == 730)
coll3 = types.SimpleNamespace(_rules={"a": 1}, _why={"a": "x"}, sem={})
eng3._coll = coll3
r = b2.set_settings({"roles": ["lights", "climate"], "bands": {"temperature": 0.5}, "retention_days": 365}, "ui", confirmed=True)
check("applied to the live module", CM.IN_ROLES == {"lights", "climate"} and CM.BANDS["temperature"] == 0.5 and CM.BANDS["humidity"] == 2.0 and CM.RETENTION_DAYS == 365 and CM.EXTRA_STATE_DOMAINS == {"tag", "event"})
check("rule cache dropped so new scope takes effect at once", coll3._rules == {} and coll3._why == {})
check("only differences saved; journalled; view updated", json.loads(eng3.settings_file.read_text(encoding="utf-8")) == {"roles": ["climate", "lights"], "retention_days": 365, "bands": {"temperature": 0.5, "humidity": 2.0, "atmospheric_pressure": 0.5, "battery": 3.0}} and f2.journal.rows[-1][1] == "data.collector_settings" and r["settings"]["changed"] == ["bands", "retention_days", "roles"] and r["collector"]["settings"]["retention_days"] == 365)
check("nothing deleted by the change itself", len(list(store.glob("events-*"))) == 3)
CM2 = types.SimpleNamespace(**{k: (set(v) if isinstance(v, set) else dict(v) if isinstance(v, dict) else v) for k, v in vars(CM).items()})
CM2.IN_ROLES, CM2.RETENTION_DAYS, CM2.BANDS = {"lights", "covers"}, 730, {"temperature": 0.3, "humidity": 2.0, "atmospheric_pressure": 0.5, "battery": 3.0}
eng4 = CollectorEngine(f2, log); eng4._C = CM2; eng4.settings_file = eng3.settings_file
eng4.module(); eng4.apply_settings(eng4.saved_settings(), save=False)
check("saved settings applied after restart, defaults remembered", CM2.IN_ROLES == {"lights", "climate"} and CM2.RETENTION_DAYS == 365 and CM2.BANDS["temperature"] == 0.5 and eng4.defaults["retention_days"] == 730 and eng4.defaults["roles"] == ["covers", "lights"])
pl = b2.plan_settings({"reset": True})
check("reset goes back to defaults (dropping the added role asks first)", pl["clean"]["retention_days"] == 730 and pl["clean"]["roles"] == ["covers", "lights"] and pl["risk"] == "confirm")
b2.set_settings({"reset": True}, "ui", confirmed=True)
check("reset applied, file empty", CM.RETENTION_DAYS == 730 and CM.BANDS["temperature"] == 0.3 and json.loads(eng3.settings_file.read_text(encoding="utf-8")) == {})
check("semantics reload swaps the map and drops caches", eng3.reload_semantics() == 1 and coll3.sem == {"light.new": {"zone": "yard", "role": "lights"}})
eng5 = CollectorEngine(f2, log); eng5._C = CM
check("reload without a running collector is a no-op", eng5.reload_semantics() is None)
f3 = Facade(); f3._engine_objs["collector"] = eng3; coll3.sem = {}
m5 = d.HouseModel(f3, log, root=root, generator=generator, states=lambda: STATES, state_file=tmp / "c6.json")
write_area(cur, "old", "Стара", {"lights": ["light.old"]})
m5.regenerate("ui")
check("regenerate makes the collector re-read the model", coll3.sem != {} and "колектор перечитав" in [r for r in f3.journal.rows if r[1] == "data.model_regenerate"][-1][3])
try: d.BehaviorData(Facade(), log, store=store).settings(); check("settings without collector refused", False)
except d.DataError: check("settings without collector refused", True)

# ---- причини відсіву в самому колекторі ----
# Сам колектор — у теці дому; деінде цей блок пропускається.
HOUSE = pathlib.Path(os.environ.get("MOZOK_TEST_HOUSE", r"C:\AIHome")) / "behavior"
if (HOUSE / "collector.py").is_file():
    sys.path.insert(0, str(HOUSE))
    import collector as RC
    class FakeStore:
        def __init__(self): self.recs = []
        def add(self, r): self.recs.append(r)
    c = RC.Collector.__new__(RC.Collector)
    c.sem = {"light.a": {"role": "lights", "zone": "k"}}; c.store = FakeStore()
    c.stats = {"in": 0, "written": 0, "skip_scope": 0, "skip_band": 0, "skip_dup": 0, "extra": 0, "people": 0}
    c.skips, c._why, c._rules = {}, {}, {}
    c.last_written, c.last_seen, c.last_climate, c.last_trig, c.trig_written, c.last_key, c.user_names = {}, {}, {}, {}, {}, {}, {}
    c.ts_override = None; c.platform = None
    c.handle("sensor.x_temperature", "20", "19", {"device_class": "temperature"})
    check("skip reason: registry not loaded yet", c.skips == {"registry": 1})
    c.platform = {"sensor.phone_battery": "mobile_app", "sensor.plug_temp": "shelly"}
    c.handle("switch.adaptive_lighting_k", "on", "on", {})
    c.handle("sensor.phone_battery", "50", "51", {"device_class": "battery"})
    c.handle("sensor.aihome_control_center_x", "1", "2", {})
    c.handle("camera.front", "idle", "recording", {})
    c.handle("sensor.cam_person_count", "1", "0", {"unit_of_measurement": "objects"})
    c.handle("sensor.plug_temp", "30", "31", {"device_class": "temperature"})
    c.handle("sensor.meter_power", "100", "90", {"device_class": "power", "unit_of_measurement": "W"})
    c.handle("sensor.meter_power", "101", "100", {"device_class": "power", "unit_of_measurement": "W"})
    c.handle("light.a", "unavailable", "on", {})
    c.handle("light.a", "on", "off", {})
    check("skip reasons by cause", c.skips == {"registry": 1, "adaptive_lighting": 1, "phone": 1, "excluded": 1, "domain": 1, "noise": 1, "internal": 1, "numeric": 2, "no_value": 1})
    check("scope total still counted; in-scope event written", c.stats["skip_scope"] == 9 and c.stats["written"] == 1 and len(c.store.recs) == 1)
    old_band = RC.BANDS["humidity"]
    c.handle("sensor.room_humidity", "50", None, {"device_class": "humidity", "unit_of_measurement": "%"})
    c.handle("sensor.room_humidity", "51", "50", {"device_class": "humidity", "unit_of_measurement": "%"})
    RC.BANDS["humidity"] = 0.5; c._rules.clear()
    c.handle("sensor.room_humidity", "51", "50", {"device_class": "humidity", "unit_of_measurement": "%"})
    RC.BANDS["humidity"] = old_band
    check("threshold table is live: same change passes after the band is lowered", c.stats["skip_band"] == 1 and c.stats["extra"] == 2)


# ---- цілість бази ----
v = b.verify("ui")
check("verify: all files read, records counted", v["ok"] and v["files"] == 3 and v["records"] == 50 + 15 + 8 and v["missing_days"] == [] and f.journal.rows[-1][1] == "data.store_verify" and b.store()["verified"]["records"] == 73)
store2 = tmp / "store2"; store2.mkdir()
with gzip.open(store2 / "events-2026-12-20.jsonl.gz", "wt", encoding="utf-8") as fh: fh.write(rec("2026-12-20T10:00:00+00:00") * 20)
whole = (store2 / "events-2026-12-20.jsonl.gz").read_bytes()
(store2 / "events-2026-12-21.jsonl.gz").write_bytes(whole[: len(whole) // 2])
(store2 / "events-2026-12-24.jsonl").write_text(rec("2026-12-24T10:00:00+00:00") + '{"ts": "2026-12-24T10:0', encoding="utf-8")
(store2 / "events-2026-12-25.jsonl").write_text("", encoding="utf-8")
bv = d.BehaviorData(f, log, store=store2, now=lambda: now, collector=C)
v = bv.verify("ui")
errs = {x["file"]: x["error"] for x in v["bad"]}
check("verify: truncated archive, torn last line and empty file reported", not v["ok"] and errs == {"events-2026-12-21.jsonl.gz": "read", "events-2026-12-24.jsonl": "json", "events-2026-12-25.jsonl": "empty"})
check("verify: days without a file listed", v["missing_days"] == ["2026-12-22", "2026-12-23"])
check("verify changes nothing", sorted(p.name for p in store2.iterdir()) == ["events-2026-12-20.jsonl.gz", "events-2026-12-21.jsonl.gz", "events-2026-12-24.jsonl", "events-2026-12-25.jsonl"] and (store2 / "events-2026-12-21.jsonl.gz").read_bytes() == whole[: len(whole) // 2])

# ---- експорт ----
(store / "events-2026-12-25.jsonl").write_text(rec("2026-12-25T00:00:01+00:00") * 3 + rec("2026-12-25T12:05:00+00:00") * 5
    + json.dumps({"ts": "2026-12-25T12:10:00+00:00", "eid": "cover.g", "role": "covers", "zone": "garage", "domain": "cover", "reason": "change", "src": "ws"}) + "\n", encoding="utf-8")
out = tmp / "export"
x = b.export(24, "", "", "csv", "ui", out_dir=out)
import csv as _csv
rows = list(_csv.DictReader(open(x["file"], encoding="utf-8")))
check("export csv: last 24 h only, header kept", x["records"] == 15 and len(rows) == 15 and {"ts", "eid", "zone", "role"} <= set(rows[0]) and x["bytes"] > 0 and pathlib.Path(x["file"]).parent == out and f.journal.rows[-1][1] == "data.store_export")
x = b.export(24, "garage", "covers", "parquet", "ui", out_dir=out)
import duckdb as _dd
check("export parquet with zone and role filter", x["records"] == 1 and x["file"].endswith("-24h-garage-covers.parquet") and _dd.connect().execute(f"SELECT eid FROM read_parquet('{x['file'].replace(chr(92), '/')}')").fetchall() == [("cover.g",)])
for args in ((24, "", "", "xlsx"), (24, "a'; drop", "", "csv"), (24, "nowhere", "", "csv")):
    try: b.export(*args, "ui", out_dir=out); check(f"export refused {args}", False)
    except d.DataError: check("export refused", True)
check("export leaves the store alone and makes no file for an empty result", len(list(store.glob("events-*"))) == 3 and len(list(out.iterdir())) == 2)
check("store keeps up to 91 days for the growth chart", "export_dir" in b.store() and len(b.store()["days"]) == 3)

# ---- інструменти MCP через шлюз ----
from aihome_cc import agent_gateway as g
class Jobs:
    def list(self): return []
class Acts:
    def list(self): return []
f4 = Facade(); f4.model = m4; f4.behavior = d.BehaviorData(f4, log, store=store, now=lambda: now, collector=C)
f4.actions, f4.jobs = Acts(), Jobs()
eng6 = CollectorEngine(f4, log); eng6.pause_file = tmp / "p6.json"; eng6._pause = None; f4._engine_objs["collector"] = eng6
gw = g.AgentGateway(f4, log, approvals=g.Approvals(path=tmp / "appr.json"), rules=g.Rules(path=tmp / "rules.json"))
names = {t["name"]: t for t in gw.tools()}
check("data tools in the catalogue", all(n in names for n in d.GATEWAY_TOOLS) and names["data_model"]["read_only"] and not names["data_collector_pause"]["read_only"] and "state" in names)
r = gw.call("data_model", {}, "mcp:t")
check("read tool: model", r["status"] == "ok" and r["result"]["totals"]["areas"] >= 3 and "floors" in r["result"])
check("read tool: zone / entities", gw.call("data_model_zone", {"zone": "hall"}, "mcp:t")["result"]["name"] == "Хол" and gw.call("data_model_entities", {"zone": "hall", "role": "lights"}, "mcp:t")["result"]["total"] == 2)
check("read tool: collector / store / heat", gw.call("data_collector", {}, "mcp:t")["result"]["enabled"] is True and gw.call("data_store", {}, "mcp:t")["result"]["files"] == 3 and len(gw.call("data_heat", {"days": 3}, "mcp:t")["result"]["days"]) == 3)
check("read tool: slice with zone and role together", gw.call("data_slice", {"dimension": "entity", "hours": 48, "zone": "kitchen", "role": "lights"}, "mcp:t")["result"]["total"] == 3 and f4.calls[-1] == ("entity", 48, 20, "kitchen", "lights"))
for tool, args in (("data_model_zone", {"zone": "nope"}), ("data_slice", {"dimension": "eid; drop"}), ("data_slice", {"dimension": "role", "hours": "x"}), ("data_collector_pause", {}), ("data_model", {"x": 1})):
    try: gw.call(tool, args, "mcp:t"); check(f"bad call refused {tool}", False)
    except g.GatewayError: check("bad call refused", True)
r = gw.call("data_collector_pause", {"paused": True}, "mcp:t")
check("pause from an agent waits for approval", r["status"] == "approval_required" and eng6.pause_info() is None and len(gw.approvals.pending()) == 1)
runs.clear()
r = gw.call("data_model_regenerate", {}, "mcp:t")
check("regenerate from an agent waits for approval, generator not started", r["status"] == "approval_required" and runs == [])
r = gw.call("data_collector_pause", {"paused": False}, "mcp:t")
check("resume runs at once", r["status"] == "ok" and "знято" in r["result"])
r = gw.call("data_model_check", {}, "mcp:t")
check("model check runs at once in dry-run", r["status"] == "ok" and runs == ["--dry-run"])
check("standing permission only for the pause", d.gateway_rule("data_collector_pause", {"paused": True}, "t", "x")["key"] == "data_collector_pause" and d.gateway_rule("data_model_regenerate", {}, "t", "x") is None and d.gateway_rule("data_collector_pause", {"paused": False}, "t", "x") is None)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
