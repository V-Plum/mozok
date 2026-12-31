"""Тести «пульсу дому» (AH-173): стиснення рядів, стрічка стану, зразки комп'ютера, збирання відповіді."""
import sys, logging, tempfile, pathlib, json, datetime
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import vitals as v

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
tmp = pathlib.Path(tempfile.mkdtemp())

b = v.bucketize([(0, 10), (50, 20), (150, 40)], 0, buckets=3, step=100)
check("time-weighted mean", b == [15.0, 30.0, 40.0])
check("value before the window carries in", v.bucketize([(-500, 7)], 0, 2, 100) == [7.0, 7.0])
check("nothing before the first value", v.bucketize([(150, 5)], 0, 3, 100) == [None, 5.0, 5.0])
check("empty", v.bucketize([], 0, 2, 100) == [None, None])
check("bad values dropped, order fixed", v.bucketize([(150, 4), (0, None), (10, 2)], 0, 2, 100) == [2.0, 3.0])
check("number parsing", v._f("3.5") == 3.5 and v._f("unavailable") is None and v._f("nan") is None and v._f(None) is None)

clock = [100000.0]
class Ha:
    def __init__(self): self.calls = []; self.down = False
    def get(self, path, timeout=10):
        self.calls.append(path)
        if self.down: raise OSError("down")
        if path == "/api/states":
            return [{"entity_id": "sensor.load", "state": "1500"}, {"entity_id": "sensor.grid", "state": "1200"}, {"entity_id": "sensor.pv", "state": "unavailable"},
                    {"entity_id": "sensor.soc", "state": "87"}, {"entity_id": "sensor.bp", "state": "-300"}, {"entity_id": "sensor.car", "state": "68"},
                    {"entity_id": "sensor.car_ch", "state": "charging"}, {"entity_id": "weather.home", "state": "cloudy", "attributes": {"temperature": -2.5, "humidity": 80}},
                    {"entity_id": "person.b", "state": "not_home", "attributes": {"friendly_name": "Борис"}}, {"entity_id": "person.a", "state": "home", "attributes": {"friendly_name": "Олена"}},
                    {"entity_id": "light.x", "state": "on"}, {"entity_id": "light.y", "state": "off"}, {"entity_id": "light.z", "state": "unavailable"}]
        iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()
        t0 = clock[0] // 900 * 900 - 95 * 900
        return [[{"entity_id": "sensor.load", "state": "1000", "last_changed": iso(t0 - 100)}, {"state": "3000", "last_changed": iso(t0 + 900)}],
                [{"entity_id": "sensor.soc", "state": "90", "last_changed": iso(t0 + 10)}], []]
CFG = {"power": {"load": "sensor.load", "grid": "sensor.grid", "solar": "sensor.pv", "battery_soc": "sensor.soc", "battery_power": "sensor.bp"},
       "car": {"name": "Авто", "level": "sensor.car", "charging": "sensor.car_ch"}, "weather": "weather.home"}
samples = iter([({"cpu": None, "mem": 40.0, "mem_total": 1, "disk": 50.0, "disk_free": 5, "disk_total": 10}, (1, 1)),
                ({"cpu": 12.5, "mem": 42.0, "mem_total": 1, "disk": 50.0, "disk_free": 5, "disk_total": 10}, (2, 2))])
ha = Ha()
x = v.Vitals(None, log, ha=ha, config=CFG, now=lambda: clock[0], sampler=lambda prev: next(samples), health_file=tmp / "h.json", thread=False)
d = x.describe()
check("no machine samples yet", d["machine"] is None and d["ha"] is True)
check("power now", d["power"]["load"] == 1500 and d["power"]["grid"] == 1200 and d["power"]["solar"] is None and d["power"]["has_solar"])
check("power series from history", len(d["power"]["load_series"]) == 96 and d["power"]["load_series"][0] == 1000 and d["power"]["load_series"][1] == 3000 and d["power"]["load_series"][-1] == 3000)
check("energy over 24 h", d["power"]["load_kwh_24h"] == round((1000 + 95 * 3000) * 0.25 / 1000, 1))
check("series without data stay empty", d["power"]["grid_series"] == [None] * 96)
check("battery", d["battery"]["soc"] == 87 and d["battery"]["power"] == -300 and d["battery"]["series"][0] == 90)
check("car", d["car"] == {"name": "Авто", "level": 68, "charging": "charging", "series": [None] * 96})
check("weather", d["weather"] == {"condition": "cloudy", "temp": -2.5, "humidity": 80})
check("people: home first", [p["name"] for p in d["people"]] == ["Олена", "Борис"] and d["people"][0]["home"] and not d["people"][1]["home"])
check("lights counted without unavailable", d["lights_on"] == {"on": 1, "total": 2})
n = len(ha.calls); x.describe()
check("states and history cached", len(ha.calls) == n)
clock[0] += 30; x.describe()
check("states refresh after 20 s, history kept", len(ha.calls) == n + 1)
clock[0] += 400; x.describe()
check("history refreshes after 5 min", len(ha.calls) == n + 3)
ha.down = True; clock[0] += 30
check("HA down briefly: last states kept", x.describe()["ha"] is True)
clock[0] += 400
d = x.describe()
check("HA down long: no home cards, the rest stays", d["ha"] is False and d["power"] is None and d["people"] == [] and isinstance(d["health"], list))
y = v.Vitals(None, log, ha=Ha(), config={}, now=lambda: clock[0], thread=False, health_file=tmp / "h2.json")
d = y.describe()
check("no config: only automatic cards", d["power"] is None and d["battery"] is None and d["car"] is None and d["weather"] is None and len(d["people"]) == 2)

x.sample_machine(); clock[0] += 60; x.sample_machine()
m = x.machine()
check("machine now", m["cpu"] == 12.5 and m["mem"] == 42.0 and m["disk"] == 50.0 and len(m["cpu_series"]) == 96 and 40.0 <= m["mem_series"][-1] <= 42.0)
from aihome_cc import machine
real, cur = machine.machine_sample(None); real2, _ = machine.machine_sample(cur)
check("real sampler works on this machine", real["cpu"] is None and 0 < real["mem"] <= 100 and 0 < real["disk"] <= 100 and (real2["cpu"] is None or 0 <= real2["cpu"] <= 100))

clock[0] = 500000.0
h = v.Vitals(None, log, ha=Ha(), config={}, now=lambda: clock[0], thread=False, health_file=tmp / "h3.json")
check("no records: one unknown segment for the whole day", h.health() == [{"t0": clock[0] - 86400, "t1": clock[0], "state": "unknown", "problems": 0}])
h.note_health("ok", 0); t1 = clock[0]
clock[0] += 300; h.note_health("ok", 0)
check("same state within 10 min not repeated", len(h._health) == 1)
clock[0] += 400; h.note_health("ok", 0)
check("heartbeat every 10 min", len(h._health) == 2)
clock[0] += 100; h.note_health("warn", 2)
clock[0] += 200
s = h.health()
check("segments: unknown before, ok, warn until now", [(z["state"], z["problems"]) for z in s] == [("unknown", 0), ("ok", 0), ("warn", 2)] and s[1]["t0"] == t1 and s[1]["t1"] == s[2]["t0"] and s[2]["t1"] == clock[0])
clock[0] += 5000; h.note_health("ok", 0); clock[0] += 60
s = h.health()
check("silence becomes unknown", [z["state"] for z in s] == ["unknown", "ok", "warn", "unknown", "ok"] and s[2]["t1"] - s[2]["t0"] == 1500)
check("segments tile the day without holes", s[0]["t0"] == clock[0] - 86400 and s[-1]["t1"] == clock[0] and all(abs(a["t1"] - b["t0"]) < 1 for a, b in zip(s, s[1:])))
check("history persisted and reloaded", len(v.Vitals(None, log, ha=Ha(), config={}, thread=False, health_file=tmp / "h3.json")._health) == 4)
pm = v.Vitals(None, log, ha=Ha(), config={}, now=lambda: clock[0], sampler=lambda prev: ({"cpu": 7.0, "mem": 40.0, "disk": 30.0}, prev), thread=False, health_file=tmp / "h4.json")
pm.sample_machine(); clock[0] += 60; pm.sample_machine()
pm2 = v.Vitals(None, log, ha=Ha(), config={}, now=lambda: clock[0], thread=False, health_file=tmp / "h4.json")
check("machine samples survive a restart", len(pm2._machine) == 2 and pm2._machine[0][1]["cpu"] == 7.0)
clock[0] += 90000
check("day-old machine samples not reloaded", v.Vitals(None, log, ha=Ha(), config={}, now=lambda: clock[0], thread=False, health_file=tmp / "h4.json")._machine == [])
clock[0] -= 90060
clock[0] += 8 * 86400; h.note_health("ok", 0)
check("older than a week dropped", len(h._health) == 1)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
