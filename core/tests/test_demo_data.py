"""AH-299: сторінка «Дані» в демо — вигадана тека дому очима справжнього ядра (data.py) і заступник колектора."""
import asyncio, datetime, json, logging, os, pathlib, sys, tempfile, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
import demo_data, demo_home

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

data = pathlib.Path(tempfile.mkdtemp()).resolve()
demo_data.seed(data, "uk"); (data / demo_data.HOUSE / "old.txt").write_text("x"); demo_data.seed(data, "en")
os.environ["MOZOK_HOUSE"] = str(data / demo_data.HOUSE)
from aihome_cc import data as d, behavior_query, behavior_patterns
from aihome_cc.engines import collector_client
check("a second start in the same folder begins afresh", not (data / demo_data.HOUSE / "old.txt").exists())

# ---- модель ----
home = demo_home.Home("en"); eng = {}
fac = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a: None), _engine_objs=eng, state={}, query_behavior=behavior_query.query,
                            behavior_patterns=lambda **k: behavior_patterns.sequences(**k))
fac.update_engine = lambda name, patch: fac.state.update(patch); fac.status = lambda: {"engines": {"collector": fac.state}}; fac.telemetry = lambda: {"collector": fac.state.get("telemetry")}
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
model = d.HouseModel(fac, log, states=lambda: list(home.states.values()), state_file=data / "check.json")
m = model.describe()
check("every room of the made-up home is a zone, on its floor", m["available"] and {a["id"] for f in m["floors"] for a in f["areas"]} == {a[0] for a in demo_home.AREAS} | {demo_data.WHOLE} and [f["name"] for f in m["floors"]][:3] == ["Ground floor", "Upper floor", "Outside"])
check("the model names only what the home has", m["presence"]["missing"] == 0 and m["presence"]["unavailable"] == 1 and m["presence"]["ok"] > 40)
check("no name in the other language", not any("а" <= ch <= "я" for p in (data / demo_data.HOUSE / "house-model" / "structure").rglob("*.yaml") for ch in p.read_text(encoding="utf-8").lower()))
r = model.check("ui")["check"]; check("the check finds the sensor the model does not know yet", r["total"] == 1 and r["added"][0]["id"] == demo_data.NEW)
check("…and rewriting the model settles it", model.regenerate("ui")["check"]["total"] == 0)

# ---- база ----
b = d.BehaviorData(fac, log); st = b.store(); v = b.verify("ui")
check("the store: past days packed, no gaps, every file whole", st["days_count"] in (demo_data.DAYS + 1, demo_data.DAYS + 2) and v["ok"] and not v["missing_days"] and v["records"] > 2000)
heat = [x for row in b.heat(7)["values"][:-1] for x in row]; check("the heat map has a day that is busier than its night", all(x is not None for x in heat) and max(heat) > 2 * min(heat))
now = time.time(); check("nothing is written ahead of time", all(json.loads(x)["ts"] <= datetime.datetime.fromtimestamp(now + 1, datetime.timezone.utc).isoformat()
      for p in [demo_data.day_file(b.store_dir, now)] if p.is_file() for x in p.read_text(encoding="utf-8").splitlines()))      # одразу після півночі UTC подій нової доби ще немає
zones = {x["key"] for x in b.slice("zone", 168, top=50)["top"]}; check("slices know the zones", {"hall", "kitchen", "living", demo_data.WHOLE} <= zones and None not in zones)
c = b.patterns(168)["candidates"]; pair = {(x["a"]["eid"], x["b"]["eid"]) for x in c}
check("the made-up habits are found: motion in the hall, then the light", ("binary_sensor.hall_motion", "light.hall_light") in pair)
night = ("light.living_ceiling_light", "cover.living_blinds")
check("what an automation already does is told apart", night not in pair and any((x["a"]["eid"], x["b"]["eid"]) == night and x["already_automated"] for x in b.patterns(168, exclude_automated=False)["candidates"]))
check("the same day is always the same", demo_data.day_events(1798581600.0) == demo_data.day_events(1798581600.0))

# ---- заступник колектора ----
real = collector_client.CollectorClient; keep = demo_data.EVERY; demo_data.EVERY = 0.05
try:
    demo_data.install(data); check("an export stays in the demo folder", d.EXPORT_DIR == data / "demo-exports")
    col = eng["collector"] = collector_client.CollectorClient(fac, log); loop, stop = asyncio.new_event_loop(), asyncio.Event()
    t = threading.Thread(target=lambda: loop.run_until_complete(col.run(stop)), daemon=True); t.start()
    def until(cond):
        end = time.time() + 10
        while time.time() < end and not cond(): time.sleep(0.02)
        return cond()
    tel = lambda: (fac.state.get("telemetry") or {}).get("written", 0)      # noqa: E731
    size = lambda: sum(p.stat().st_size for p in b.store_dir.glob("*.jsonl"))      # noqa: E731
    was = size(); check("it writes to the made-up store", until(lambda: tel() > 2) and size() > was and b.collector()["health"] == "ok")
    b.set_pause(True, "ui"); time.sleep(0.2); was = size(); time.sleep(0.2); check("a pause stops it", size() == was and b.collector()["paused"]["by"] == "ui" and fac.state["health"] == "paused")
    b.set_pause(False, "ui"); check("…and it goes on", until(lambda: size() > was) and fac.state["health"] == "ok")
    s = b.set_settings({"roles": ["lights"]}, "ui", True)["settings"]; time.sleep(0.2); was = size(); time.sleep(0.2)
    check("settings act: energy is no longer collected", s["current"]["roles"] == ["lights"] and "roles" in s["changed"] and size() == was and b.set_settings({"reset": True}, "ui", True)["settings"]["changed"] == [])
    check("the model is read again", col.reload_semantics() == m["totals"]["entities"] + 1)
    loop.call_soon_threadsafe(stop.set); t.join(5); check("it stops with the core", not t.is_alive())
finally: collector_client.CollectorClient, demo_data.EVERY = real, keep
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
