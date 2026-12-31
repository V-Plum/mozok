"""Здоров'я пристроїв (AH-208): прогноз батарейок, мовчання, ланки Zigbee, що купити. Home Assistant — заступник."""
import json, logging, pathlib, tempfile, types
import _env  # noqa: F401
from aihome_cc import agent_guard, checks, device_health as dh, ha_tools as h, i18n, radio

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

# ---- прогноз ----
T = 20000.0                                                    # «сьогодні», номер доби
line = lambda n, a, b, end=T: [(end - n + i, a + (b - a) * i / (n - 1)) for i in range(n)]      # noqa: E731
f = dh.forecast
check("an even discharge: a point a day, thirty left", abs(f(line(60, 100, 41), T)["days"] - 31) <= 2)
check("a flat line has no date", f(line(100, 100, 100), T)["days"] is None and f(line(60, 83, 81), T)["days"] is None)
check("…nor does one too far away to believe", f(line(60, 100, 94), T)["days"] is None)
r = f(line(60, 60, 5, T - 40) + line(40, 100, 80), T)
check("after a new battery the old slope does not count", r["replaced"] == T - 40 and r["days"] is None or print(r))
check("too few days, or old ones: no date", f(line(10, 90, 40), T)["days"] is None and f(line(60, 90, 30, T - 20), T)["days"] is None)
check("one wrong reading is not a replacement", f([(d, 100 if d == T - 20 else v) for d, v in line(60, 60, 20)], T)["replaced"] is None)
saw = [(T - 60 + i, 100 - (i % 10) * 8) for i in range(60)]
check("what is charged every few days is not a battery to replace", f(saw, T)["charged"] is True)
check("a sensor that never showed more than zero does not measure", f(line(60, 0, 0), T)["dead"] is True and f(line(60, 60, 0), T)["dead"] is False)
check("the live level counts, not only yesterday's mean", f(line(60, 100, 41), T, 30.0)["days"] < f(line(60, 100, 41), T)["days"])
check("nothing known — nothing said", f([], T) == {"days": None, "replaced": None, "charged": False, "dead": False})

speed = lambda flat, rate, n: [(T - flat - n + i, 100.0) for i in range(flat)] + [(T - n + i + 1, 100 - rate * (i + 1)) for i in range(n)]      # noqa: E731
got = [f(speed(*x), T)["days"] for x in ((40, 3, 20), (35, 2, 25), (45, 4, 15), (50, 5, 10))]
check("a discharge that speeds up is judged by its last days", all(g is not None and r / 1.8 <= g <= r * 1.8 for g, r in zip(got, (10, 20, 7.5, 8))) or print(got))
check("one step of a coarse sensor is not a discharge", all(f([(T - 60 + i, a if i < 53 else z) for i in range(61)], T)["days"] is None for a, z in ((100, 75), (100, 80), (60, 50), (100, 90))))
check("statistics that ended long ago say nothing about a replacement", f(line(60, 90, 50, T - 30), T, 90.0)["replaced"] is None)
check("a battery replaced an hour ago: the old date is gone at once", f(line(60, 100, 20), T, 100.0) == {"days": None, "replaced": T, "charged": False, "dead": False})

# ---- двигун ----
now = [T * 86400 + 3600.0]
IEEE = lambda i: f"0x{i:016x}"                                  # noqa: E731
class HA:
    def __init__(self):
        self.dev, self.ent, self.st, self.stats, self.state, self.fail, self.sent = [], [], {}, {}, "RUNNING", "", []
    def add(self, did, name, level=None, ieee=None, area=None, cat="diagnostic", platform="mqtt", hist=None, cls="battery", more=()):
        self.dev.append({"id": did, "name": name, "identifiers": [["mqtt", "zigbee2mqtt_" + ieee]] if ieee else [["matter", did]], "area_id": area})
        for eid, attrs, c, state in [(f"sensor.{did}_battery", {"device_class": cls, "unit_of_measurement": "%"}, cat, level)] * (level is not None) + [(f"sensor.{did}_t", {}, None, "20"), *more]:
            self.ent.append({"entity_id": eid, "device_id": did, "entity_category": c, "platform": platform}); self.st[eid] = {"entity_id": eid, "state": str(state), "attributes": attrs}
        if hist: self.stats[f"sensor.{did}_battery"] = hist
    def configured(self): return True
    def request(self, method, path, body=None, timeout=20):
        assert method == "GET", "лише читання"
        if self.fail == "all": raise OSError("down")
        return {"state": self.state} if path == "/api/config" else list(self.st.values())
    def ws(self, *cmds):
        out = []
        for c in cmds:
            self.sent.append(c["type"])
            if c["type"].startswith("recorder"):
                if self.fail == "stats": raise OSError("no recorder")
                out.append({k: [{"start": d * 86400000, "mean": m} for d, m in v] for k, v in self.stats.items() if k in c["statistic_ids"]})
            else: out.append({"config/area_registry/list": [{"area_id": "k", "name": "Кухня"}], "config/device_registry/list": self.dev, "config/entity_registry/list": self.ent}[c["type"]])
        return out
ha = h.link = HA()
ha.add("a", "Датчик А", 41, IEEE(1), "k", hist=line(60, 100, 41)); ha.add("b", "Датчик Б", 9, IEEE(2)); ha.add("c", "Датчик В", 100, IEEE(3), hist=line(60, 100, 100))
ha.add("d", "Датчик Г", 15); ha.add("lamp", "Лампа", ieee=IEEE(4)); ha.add("car", "Авто", 55, cat=None, more=[("sensor.car_arrival", {"device_class": "battery"}, "diagnostic", 5)])
ha.add("phone", "Телефон", 3, platform="mobile_app"); ha.add("zero", "Нуль", 0, hist=line(60, 0, 0)); ha.add("saw", "Акумулятор", 8, hist=saw)
ha.add("low", "Протікання", more=[("binary_sensor.low_battery", {"device_class": "battery"}, "diagnostic", "off")])
woke, jr, hold = [], [], [None]
fac = types.SimpleNamespace(run_engine_now=woke.append, journal=types.SimpleNamespace(add=lambda *a: jr.append(a)), ops=types.SimpleNamespace(settling=lambda: hold[0]), config=types.SimpleNamespace(get=lambda k, d=None: d))
d0 = pathlib.Path(tempfile.mkdtemp())
new = lambda d=d0: dh.DeviceHealth(fac, logging.getLogger("t"), state=d / "s.json", now=lambda: now[0])      # noqa: E731
e = new(); count = {i: 100 for i in range(1, 5)}
def report(*alive, reset=False):
    for i in count: count[i] = (count[i] + 1 if not reset else 1) if i in alive else (0 if reset else count[i])
    e.on_health({"response_time": now[0] * 1000, "devices": {IEEE(i): {"messages": n} for i, n in count.items() if n}})      # кого міст від старту не чув, того у звіті немає
def hours(n, *alive):
    for _ in range(n): now[0] += 3600; report(*alive)
    return e.tick()
by = lambda k: {x["name"]: x for x in e.describe()[k]}          # noqa: E731
reg = checks.CheckRegistry(d0 / "checks.json"); dh.register(reg, e); chk = reg.get("devices")
try: chk.run(None, {}, True); early = False
except RuntimeError: early = True
check("before the first look the watchdog hears «don't know», not «fine»", early and e.rows()[0]["state"] == "unknown" and e.describe()["at"] is None)
report(1, 2, 3, 4); e.tick(); b = by("batteries")
check("what counts as a battery: not a car, a phone, an accumulator, a sensor stuck at zero", set(b) == {"Датчик А", "Датчик Б", "Датчик В", "Датчик Г", "Протікання"} or print(set(b)))
check("states: flat, low, by forecast, fine", [b[k]["state"] for k in ("Датчик Б", "Датчик Г", "Датчик А", "Датчик В", "Протікання")] == ["now", "soon", "later", "ok", "ok"] and b["Датчик А"]["days"] in (31, 32) and b["Датчик А"]["area"] == "Кухня" or print(b))
check("only the flat one is a problem; the watchdog is woken", chk.run(None, {}, True) == [("dev:bat:b", "Замініть батарейку: «Датчик Б»")] and woke == ["watchdog"] and e.rows()[0]["state"] == "warn")
ha.sent.clear(); e.tick(); now[0] += 900; e.tick()
check("a usual look asks for no registries and no history", ha.sent == [])
ha.st["binary_sensor.low_battery"]["state"] = "on"; e.tick(); check("a device that only says «low» is believed", by("batteries")["Протікання"]["state"] == "now"); ha.st["binary_sensor.low_battery"]["state"] = "off"; e.tick()

# що купити
e.set("b", "ui", kind=" 2x AAA "); e.set("d", "ui", kind="aaa")
check("the shopping list adds up by type", e.describe()["buy"] == [{"type": "AAA", "n": 3, "names": ["Датчик Б", "Датчик Г"]}] and jr[-1][:3] == ("ui", "devices.set", True) or print(e.describe()["buy"]))
e.set("d", "ui", kind=""); check("an unknown type is named by its devices, last", e.describe()["buy"][-1] == {"type": "", "n": 1, "names": ["Датчик Г"]})
check("a type is one short line", len(e.set("d", "ui", kind="«x»\n" * 40)["batteries"][1]["type"]) <= 20); e.set("d", "ui", kind="")
def refused(*a, **k):
    try: e.set(*a, **k); return False
    except dh.DeviceError: return True
check("an unknown device, nothing to change", refused("nope", "ui", muted=True) and refused("b", "ui"))

# мовчання
hours(23, 1, 2, 3); check("a lamp silent for less than a day is fine", by("silent") == {})
hours(2, 1, 2, 3); check("…and for longer: an idle lamp has nothing to say", by("silent") == {})
ha.st["sensor.lamp_t"]["state"] = "unavailable"; e.tick(); hours(25, 1, 2, 3); s = by("silent")
check("a mains device unavailable for a day", set(s) == {"Лампа"} and not s["Лампа"]["battery"] and "dev:quiet:lamp" in e.confirmed); ha.st["sensor.lamp_t"]["state"] = "20"
hours(20, 1, 3, 4); check("one heard again is not silent; a battery device is given three days", by("silent") == {})
hours(55, 1, 3, 4); s = by("silent"); check("…and its last level says why", set(s) == {"Датчик Б"} and s["Датчик Б"]["flat"] and "dev:quiet:b" not in e.confirmed and "dev:bat:b" in e.confirmed)
at = s["Датчик Б"]["since"]; now[0] += 3600; report(1, 3, 4, reset=True); e.tick()
check("counters that start over do not wake the silent one", by("silent")["Датчик Б"]["since"] == at)
e2 = new(); e2.on_health({"response_time": now[0] * 1000 + 1, "devices": {IEEE(2): {"messages": 0}}}); e2.tick()
check("after a restart of the core the silence goes on", [x["since"] for x in e2.describe()["silent"]] == [at] and e2.describe()["batteries"][0]["type"] == "2x AAA")
now[0] += 5 * 86400; e.tick()
check("no reports from the bridge: nobody new is blamed, and the silent one has not «recovered»", set(by("silent")) == {"Датчик Б"} and "Zigbee2MQTT" in e.describe()["gaps"][0]["title"])
report(1, 3, 4, reset=True); e.tick(); check("reports are back: the outage is nobody's silence", set(by("silent")) == {"Датчик Б"})
now[0] += 600; report(1, 2, 3, 4); e.tick(); check("heard at last", by("silent") == {})
now[0] += 4 * 86400; report(1, 4, reset=True); e.tick(); check("four days without the bridge: a sensor that has not woken yet is not silent", by("silent") == {})
hours(73, 1, 4); check("…but three days of silence after that are", set(by("silent")) == {"Датчик Б", "Датчик В"}); report(1, 2, 3, 4); e.tick()
for k in ("sensor.d_battery", "sensor.d_t"): ha.st[k]["state"] = "unavailable"
e.tick(); hours(71, 1, 2, 3, 4); one = by("silent"); hours(2, 1, 2, 3, 4)
check("a device of another integration: all its entities gone for three days; the last level is kept", one == {} and by("silent")["Датчик Г"]["level"] == 15 and by("batteries")["Датчик Г"]["level"] == 15)
hold[0] = {"x": 1}; ha.st["sensor.b_battery"]["state"] = "unavailable"; check("while Home Assistant restarts nothing is judged", e.tick() == {}); hold[0] = None; ha.st["sensor.b_battery"]["state"] = "9"
ha.state = "STARTING"; check("…nor while it starts", e.tick() == {}); ha.state = "RUNNING"

# «не нагадувати»
v = e.set("d", "web:телефон", muted=True)
check("a muted device is only in its own list and is no problem", "Датчик Г" not in {x["name"] for k in ("batteries", "silent") for x in v[k]} and [m["name"] for m in v["muted"]] == ["Датчик Г"] and "dev:quiet:d" not in e.confirmed)
check("…remembered, and can be watched again", "d" in new()._muted and e.set("d", "ui", muted=False)["muted"] == [] and "dev:quiet:d" in e.confirmed)
for i in range(5): ha.add(f"m{i}", f"М{i}", 5)
now[0] += 3601; report(1, 2, 3, 4); e.tick(); check("many at once: each keeps its own problem", {f"dev:bat:m{i}" for i in range(5)} | {"dev:bat:b"} <= set(e.confirmed))

# ланки Zigbee — крізь radio.py, як насправді
w = radio.RadioWatch(fac, logging.getLogger("t"), state=d0 / "r.json"); w.mqtt = types.SimpleNamespace(t_loop="x/loop")
check("without this engine the device messages are not subscribed to", "zigbee2mqtt/+" not in w.topics()); w.devices = e; check("…with it they are", "zigbee2mqtt/+" in w.topics())
say = lambda name, q, n=1: [w.on_message("zigbee2mqtt/" + name, json.dumps({"temperature": 20, "linkquality": q}).encode()) for _ in range(n)]      # noqa: E731
for day in range(20):
    say("Лампа", 150, 10); say("Датчик А", 30, 10); say("Датчик В", 200, 10); now[0] += 86400
for day in range(6):
    say("Лампа", 60, 10); say("Датчик А", 30, 10); say("Датчик В", 190, 10); now[0] += 86400
w.on_message("zigbee2mqtt/Лампа/availability", b'{"state":"online"}'); w.on_message("zigbee2mqtt/Нема", b'{"linkquality": 5}'); w.on_message("zigbee2mqtt/Лампа", b"\xff\x00")
w.on_message("zigbee2mqtt/bridge/health", json.dumps({"response_time": now[0] * 1000, "devices": {IEEE(i): {"messages": 10 ** 6} for i in count}}).encode()); e.tick(); l = by("links")
check("a weak link and one that got much worse", set(l) == {"Датчик А", "Лампа"} and l["Датчик А"]["lqi"] == 30 and not l["Датчик А"]["worse"] and l["Лампа"]["worse"] and l["Лампа"]["before"] == 150 or print(l))
check("old days are dropped, only daily sums are kept", all(len(x) <= dh.LQI_KEEP + 1 for x in e._lqi.values()) and all(len(p) == 2 for x in e._lqi.values() for p in x.values()))

# збої
ha.fail = "all"; r = e.tick(); check("a silent Home Assistant: the old picture and the reason", r == {"error": 1} and e.describe()["gaps"] and e.describe()["batteries"]); ha.fail = "stats"
e3 = new(pathlib.Path(tempfile.mkdtemp())); e3.tick(); check("without statistics the levels are still there, and it is said", e3.describe()["batteries"] and any("статистики" in g["title"] for g in e3.describe()["gaps"])); ha.fail = ""
bad = pathlib.Path(tempfile.mkdtemp())
for text in ("[1", "[]", '{"lqi": {"a": {"20000": ["a", 1], "²": [1, 1]}}}', '{"heard": {"x": 1}, "gone": [], "lqi": {"a": {"z": 1}, "b": 3}, "types": {"a": 5}, "muted": {"a": 1}, "level": {"a": "x"}}'):
    (bad / "s.json").write_text(text, encoding="utf-8"); x = new(bad); x.tick(); check("a damaged state file does not stop it: " + text[:9], x.describe()["at"])
(bad / "s.json").write_text('{"types": {"b": "AA"}, oops', encoding="utf-8"); new(bad).tick(); check("an unreadable file is put aside, not overwritten", "oops" in (bad / "s.bad").read_text(encoding="utf-8"))

# решта знахідок рецензента: окремий дім
ha = h.link = HA(); now[0] += 86400
ha.add("low", "Протікання", more=[("binary_sensor.leak_low", {"device_class": "battery"}, "diagnostic", "on")])
ha.add("lock", "Дві батарейки", 90, more=[("sensor.pad_battery", {"device_class": "battery"}, "diagnostic", 4)]); ha.add("one", "Стрибун", 80); ha.add("fut", "Чужа сутність", 60)
ha.ent.append({"entity_id": "sensor.fut_type", "device_id": "fut", "entity_category": None, "platform": "battery_notes"}); ha.st["sensor.fut_type"] = {"entity_id": "sensor.fut_type", "state": "AA", "attributes": {}}
ha.add("new", "Щойно", 30, hist=line(60, 100, 30, now[0] / 86400)); d9 = pathlib.Path(tempfile.mkdtemp()); e = new(d9); e.tick()
check("the worst battery of a device counts", by("batteries")["Дві батарейки"]["level"] == 4 and "dev:bat:lock" in e.confirmed)
for k in ("binary_sensor.leak_low", "sensor.low_t", "sensor.fut_battery", "sensor.fut_t"): ha.st[k]["state"] = "unavailable"
ha.st["sensor.one_battery"]["state"] = "0"; ha.st["sensor.one_battery"]["last_reported"] = "t1"; ha.st["sensor.new_battery"]["state"] = "100"; e.tick(); b = by("batteries")
check("a battery that was low and then died is still low", b["Протікання"]["state"] == "now" and "dev:bat:low" in e.confirmed)
e.tick(); same = by("batteries")["Стрибун"]["level"]; ha.st["sensor.one_battery"]["last_reported"] = "t2"; e.tick()
check("one message of zero is not believed however often it is read; the second message is", b["Стрибун"]["level"] == same == 80 and by("batteries")["Стрибун"]["state"] == "now")
check("a replaced battery leaves the shopping list at once", b["Щойно"]["state"] == "ok" and b["Щойно"]["replaced"] and not any("Щойно" in x["names"] for x in e.describe()["buy"]))
now[0] += 73 * 3600; e.tick(); s = by("silent"); check("another integration's entity does not make a dead device alive; a flat one is called flat", set(s) == {"Протікання", "Чужа сутність"} and s["Протікання"]["flat"])
keep, real = set(e.confirmed), ha.ws; ha.ws = lambda *c: [None for _ in c]; now[0] += 3601; r = e.tick()
check("a refused command is not an empty home", r == {"error": 1} and set(e.confirmed) == keep and len(e.describe()["batteries"]) == 5); ha.ws = real
e = new(d9); z = lambda n, up, **k: e.on_health({"response_time": now[0] * 1000, "process": {"uptime_sec": up}, "devices": {IEEE(1): {"messages": n}}}, **k); z(10, 5000); now[0] += 600      # noqa: E731
z(10, 5600); first = e._heard[IEEE(1)][0]; now[0] += 600; z(10, 6200, reset=True); second = e._heard[IEEE(1)][0]; now[0] += 600; z(10, 60)
check("the same count: silence — unless the bridge clears its counters or has restarted", (first, second, e._heard[IEEE(1)][0]) == (now[0] - 1800, now[0] - 600, now[0]))
e.on_health({"response_time": (now[0] + 9e6) * 1000, "devices": {}}); check("a report from the future is refused", e._report_at == now[0])
# друге коло рецензії
ha = h.link = HA(); ha.add("lamp", "Лампа", ieee=IEEE(4)); ha.add("s", "Датчик", 90, IEEE(5)); ha.st["sensor.lamp_t"]["state"] = "unavailable"
for k in ("sensor.s_battery", "sensor.s_t"): ha.st[k]["state"] = "unavailable"
e = new(pathlib.Path(tempfile.mkdtemp())); e.tick(); now[0] += 73 * 3600; e.tick()
check("a bridge that never reports: availability in Home Assistant decides", set(by("silent")) == {"Лампа", "Датчик"} and "доступності" in e.describe()["gaps"][0]["title"])
ha.st["sensor.s_battery"]["state"], ha.st["sensor.s_t"]["state"] = "90", "20"
z = lambda n: e.on_health({"response_time": now[0] * 1000, "devices": {IEEE(5): {"messages": n}}}); z(1); e.tick(); now[0] += 600; z(2); e.tick(); was = by("silent")["Лампа"]["since"]      # noqa: E731
now[0] += 2 * 3600; e.tick(); mid = by("silent"); z(3); e.tick(); check("a silent lamp stays silent through an outage of the bridge and after it", mid["Лампа"]["since"] == was == by("silent")["Лампа"]["since"])
ha.add("lock", "Замок", 60, hist=line(60, 85, 60, now[0] / 86400), more=[("sensor.pad_battery", {"device_class": "battery"}, "diagnostic", 15)])
ha.add("vac", "Пилосос", 15, hist=[(d - T + now[0] / 86400, v) for d, v in saw], more=[("binary_sensor.vac_low", {"device_class": "battery"}, "diagnostic", "on")])
ha.add("dead", "Мертвий", 60); ha.ent.append({"entity_id": "binary_sensor.dead_low", "device_id": "dead", "entity_category": "diagnostic", "platform": "battery_notes"}); ha.st["binary_sensor.dead_low"] = {"entity_id": "binary_sensor.dead_low", "state": "off", "attributes": {"device_class": "battery"}}
now[0] += 3601; z(4); e._stat_at = 0; e.tick(); b = by("batteries"); check("a low second battery is not hidden by the date of the first", (b["Замок"]["level"], b["Замок"]["state"], b["Замок"]["days"]) == (15, "soon", None) or print(b["Замок"]))
check("an accumulator that says «low» is still not a battery", "Пилосос" not in b)
for k in ("sensor.dead_battery", "sensor.dead_t"): ha.st[k]["state"] = "unavailable"
e.tick(); now[0] += 73 * 3600; z(5); e.tick(); check("a Battery Notes sensor does not keep a dead device alive", "Мертвий" in by("silent"))
ha = h.link = HA(); ha.add("l1", "Лампа 1", ieee=IEEE(21)); ha.add("s1", "Датчик 1", 90, IEEE(22)); ha.add("d1", "Димер", 60); ha.st["sensor.d1_battery"]["state"] = "0"
ha.ent.append({"entity_id": "binary_sensor.d1_low", "device_id": "d1", "entity_category": "diagnostic", "platform": "zha"}); ha.st["binary_sensor.d1_low"] = {"entity_id": "binary_sensor.d1_low", "state": "on", "attributes": {"device_class": "battery"}}
fld = pathlib.Path(tempfile.mkdtemp()); e = new(fld); n21 = [10]
def rep(eng): n21[0] += 1; eng.on_health({"response_time": now[0] * 1000, "devices": {IEEE(21): {"messages": n21[0]}, IEEE(22): {"messages": n21[0]}}})
rep(e); e.tick(); check("a level that always reads 0 does not hide the «low» flag", by("batteries").get("Димер", {}).get("state") == "now" or print(by("batteries")))
for k in ("sensor.l1_t", "sensor.s1_t", "sensor.s1_battery"): ha.st[k]["state"] = "unavailable"
now[0] += 900; e.tick(); now[0] += 25 * 3600; e.tick(); a21 = by("silent"); now[0] += 48 * 3600; e.tick()
check("the bridge is stopped and everything is unavailable: no device is blamed, however long it lasts", not a21 and not by("silent") or print(a21, by("silent")))
keep21 = (fld / "s.json").read_bytes(); now[0] += 60; rep(e); e.tick(); check("the reports are back, the devices are still unavailable: the outage is not their silence", not by("silent") or print(by("silent")))
(fld / "s.json").write_bytes(keep21); e = new(fld); now[0] += 60; rep(e); e.tick(); check("…also when the core restarts before the reports come back", not by("silent") or print(by("silent")))
check("agents cannot write the file", agent_guard.blocked({"file_path": str(dh.paths.STATE / "device_health.json")}, str(dh.paths.STATE)))
ha = h.link = HA(); ha.add("x", "Х", 5); now[0] += 3601; fac.device_health = e; e.tick(); got = h.mcp_read(fac, "ha_devices", {}); check("an agent reads the same", got["batteries"] and got["at"])
import re
TXT = ["Замініть батарейку: «A»", "Пристрій давно мовчить: «A»", "Zigbee2MQTT не надсилає звітів: чи не замовк котрийсь датчик Zigbee, зараз не видно.", "Датчики Zigbee: зв'язок не перевіряється", "Zigbee2MQTT не надсилає звітів", "Home Assistant не віддав перелік пристроїв або статистику.", "замінити цього місяця: 2", chk.title, chk.ok_text, chk.summary, *(x[3] for x in jr), "Пристрої: ще не перевірено"]
left = [x for x in TXT if re.search("[а-яіїєґ]", re.sub("«.*?»|“.*?”", "", i18n.tr(x, "en")), re.I)]; check("everything has an English form", not left or print(left))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
