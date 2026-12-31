"""Вбудовані акумулятори (AH-327): коли заряджено, що сказано словами, позначка людини. Home Assistant — заступник."""
import json, logging, pathlib, re, tempfile, types
import _env  # noqa: F401
from aihome_cc import battery_charge as bc, device_health as dh, ha_tools as h, i18n

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

T = 20000.0
line = lambda n, a, b, end=T: [(end - n + i, a + (b - a) * i / (n - 1)) for i in range(n)]      # noqa: E731
f = bc.charge_forecast

# ---- коли заряджено ----
fast = line(40, 60, 20, T - 20) + line(20, 100, 90)
check("charged within a day", bc.last_charge(fast) == T - 20)
slow = line(40, 60, 20, T - 26) + [(T - 26 + i, 24 + 12 * i) for i in range(6)] + line(20, 84, 64)
check("a panel charges for days: the date is the last of them", bc.last_charge(slow) == T - 21 or print(bc.last_charge(slow) - T))
check("a top-up from the middle counts too, smaller than a new battery", bc.last_charge(line(30, 80, 57, T - 10) + line(10, 80, 76)) == T - 10)
check("a wave of warm days is not a charge", bc.last_charge([(T - 60 + i, 70 + (i % 12)) for i in range(60)]) is None)
check("…nor a season that lifts the level slowly", bc.last_charge(line(120, 60, 90)) is None)
check("…nor one wrong reading, high or low", bc.last_charge([(d, 100 if d == T - 20 else 5 if d == T - 40 else v) for d, v in line(60, 70, 40)]) is None)
check("two charges: the later one", bc.last_charge(line(20, 90, 40, T - 40) + line(20, 100, 50, T - 20) + line(20, 100, 60)) == T - 20)
for gap in (3, 12, 20, 40):
    s = line(20, 100, 40, T - 90) + line(70 - 20 - gap, 90, 5, T - 20 - gap) + line(20, 100, 90)
    check(f"{gap} days without statistics before the charge", bc.last_charge(s) == T - 20 or print(bc.last_charge(s)))
def hourly(start, hours, tail=10):      # година за годиною, як насправді: добове середнє дня зарядки — мішане
    out, v = [], 60.0
    for d in range(-30, tail):
        day = []
        for hour in range(24):
            on = 0 <= d * 24 + hour - start < hours; v = min(100.0, v + 80 / hours) if on else v - 0.05; day.append(v)
        out.append((T + d, sum(day) / 24))
    return out
check("the date is the day it was plugged in, whatever the hour", all(bc.last_charge(hourly(s, n)) == T for s in (1, 8, 12, 18) for n in (2, 5)) or print([bc.last_charge(hourly(s, n)) - T for s in (1, 8, 12, 18) for n in (2, 5)]))
check("…seen the next day too", f(hourly(12, 3, tail=1), T + 1, 99.0)["replaced"] == T or print(f(hourly(12, 3, tail=1), T + 1, 99.0)))
check("warm days after a charge do not move its date", bc.last_charge(line(30, 80, 30, T - 60) + line(60, 85, 97)) == T - 60)
check("charged in two goes: the date is of the second, however long the pause", all(bc.last_charge(line(30, 80, 30, T - 20 - n) + line(n, 60, 59) + line(20, 100, 95)) == T - 20 for n in (3, 4, 5, 8, 14, 30)))
check("a coarse sensor that flickers by one step", bc.last_charge([(T - 60 + i, 100 if i % 20 < 3 else 80) for i in range(60)]) is None)
check("nothing known", bc.last_charge([]) is None and f([], T) == {"days": None, "replaced": None, "charged": False, "dead": False})
r = f(line(30, 90, 30, T - 30) + line(30, 100, 70), T, 70.0)
check("the forecast counts from the charge", r["replaced"] == T - 30 and abs(r["days"] - 58) <= 5 or print(r))
r = f(line(60, 100, 20), T, 60.0); check("on the charger right now: today, and no date", (r["replaced"], r["days"]) == (T, None) or print(r))
check("statistics that ended long ago say nothing about a charge", f(line(60, 90, 50, T - 30), T, 90.0)["replaced"] is None)
often = [(T - 60 + i, 100 - (i % 10) * 8) for i in range(60)]
check("charged every ten days is still a device to charge", not f(often, T, 28.0)["charged"] and f(often, T, 28.0)["replaced"] == T - 10 or print(f(often, T, 28.0)))
check("a sensor stuck at zero does not measure", f(line(60, 0, 0), T)["dead"])

# ---- сказано словами ----
check("words that say it is charged", all(map(bc.says, ("Заряджається від USB", "заряджати", "USB", "Rechargeable", "акумулятор", "зарядка", "built-in", "USB-C", "від USB 5V", "USB max 5V", "USB 10000 mAh"))) or print([x for x in ("USB-C", "від USB 5V") if not bc.says(x)]))
check("…and a battery type is a battery type", not any(map(bc.says, ("", "2×AAA", "CR2032", "2×AA акумулятори", "АА акумулятори", "18650 USB", "CR123A rechargeable", "Li-ion", "2xAA акумулятори", "2хАА акумулятори", "2AA rechargeable", "AAAx2 акумулятори", "9V акумулятор",
      "2×D акумулятори", "LIR2032 акумулятор", "CR-P2 rechargeable", "18650акумулятор", "не заряджається", "не заряджати", "non-rechargeable"))))

# ---- двигун ----
now = [T * 86400 + 3600.0]
class HA:
    def __init__(self): self.dev, self.ent, self.st, self.stats = [], [], {}, {}
    def add(self, did, name, level, hist=None, notes=None, low=None):
        self.dev.append({"id": did, "name": name, "identifiers": [["matter", did]], "area_id": None})
        rows = [(f"sensor.{did}_battery", {"device_class": "battery"}, "diagnostic", "matter", level)]
        if notes: rows.append((f"sensor.{did}_type", {"battery_type": notes}, "diagnostic", "battery_notes", notes))
        if low: rows.append((f"binary_sensor.{did}_low", {"device_class": "battery"}, "diagnostic", "matter", low))
        for eid, attrs, cat, platform, state in rows:
            self.ent.append({"entity_id": eid, "device_id": did, "entity_category": cat, "platform": platform}); self.st[eid] = {"entity_id": eid, "state": str(state), "attributes": attrs}
        if hist: self.stats[f"sensor.{did}_battery"] = hist
    def configured(self): return True
    def request(self, method, path, body=None, timeout=20):
        assert method == "GET", "лише читання"
        return {"state": "RUNNING"} if path == "/api/config" else list(self.st.values())
    def ws(self, *cmds):
        return [{k: [{"start": d * 86400000, "mean": m} for d, m in v] for k, v in self.stats.items() if k in c["statistic_ids"]} if c["type"].startswith("recorder")
                else {"config/area_registry/list": [], "config/device_registry/list": self.dev, "config/entity_registry/list": self.ent}[c["type"]] for c in cmds]
ha = h.link = HA()
ha.add("blind", "Штора", 15, hist=line(30, 80, 30, T - 30) + line(30, 90, 15)); ha.add("door", "Двері", 9); ha.add("cam", "Камера", 12, notes="Rechargeable")
ha.add("vac", "Пилосос", 8, hist=often); ha.add("shade", "Жалюзі", 5, low="off")
woke, jr = [], []
fac = types.SimpleNamespace(run_engine_now=woke.append, journal=types.SimpleNamespace(add=lambda *a: jr.append(a)), ops=None, config=types.SimpleNamespace(get=lambda k, d=None: d))
state = pathlib.Path(tempfile.mkdtemp()) / "s.json"
state.write_text(json.dumps({"types": {"blind": "Заряджається від USB"}}), encoding="utf-8")      # так власник записав до цієї позначки
new = lambda: dh.DeviceHealth(fac, logging.getLogger("t"), state=state, now=lambda: now[0])      # noqa: E731
e = new(); e.tick()
rows = lambda v=None: {b["name"]: b for b in (v or e.describe())["batteries"]}      # noqa: E731
bought = lambda v=None: {n for x in (v or e.describe())["buy"] for n in x["names"]}      # noqa: E731
b = rows()
check("the old note in the type is understood, and Battery Notes too", b["Штора"]["charge"] and b["Камера"]["charge"] and not b["Двері"]["charge"] and bought() == {"Двері", "Жалюзі"} or print(b, bought()))
check("…the date is of the charge", b["Штора"]["replaced"] == round((T - 30) * 86400))
check("the hoover on its dock is left alone, as before", "Пилосос" not in b)

woke.clear(); v = e.set("shade", "ui", charge=True); b = rows(v)
check("the mark: at once out of the shopping list, the problem says «charge»", b["Жалюзі"]["charge"] and "Жалюзі" not in bought(v) and e.confirmed["dev:bat:shade"] == "Зарядіть: «Жалюзі»" and woke == ["watchdog"]
      and jr[-1] == ("ui", "devices.set", True, "Пристрої: «Жалюзі» заряджають"))
check("…and lives through a restart", (lambda x: (x.tick(), x._charge, x.confirmed["dev:bat:shade"])[1:])(new()) == ({"shade": True}, "Зарядіть: «Жалюзі»"))
v = e.set("blind", "ui", charge=False); b = rows(v)["Штора"]
check("the mark taken off: a battery again, the words are back in the field", not b["charge"] and b["type"] == "Заряджається від USB" and "Штора" in bought(v))
e = new(); e.tick(); check("…and the words do not bring the mark back", not rows()["Штора"]["charge"])
e.set("door", "ui", kind="2×AAA"); e.set("door", "ui", charge=True); b = rows(e.set("door", "ui", charge=False))["Двері"]
check("the type is kept under the mark", b["type"] == "2×AAA" and jr[-1][3] == "Пристрої: у «Двері» міняють батарейки")
check("the words typed now set the mark themselves", rows(e.set("cam", "ui", kind="2×AA"))["Камера"]["charge"] is False and rows(e.set("cam", "ui", kind="зарядка"))["Камера"]["charge"] is True)
ha.st["sensor.cam_battery"]["state"] = "12"; e.tick()
check("the summary counts both kinds", e._judge() is False and (e.confirmed.clear() or e.rows()[0]["detail"]) == "замінити цього місяця: 1 · зарядити цього місяця: 1" or print(e.rows(), rows()))
e._judge()
for k in ("sensor.shade_battery", "binary_sensor.shade_low"): ha.st[k]["state"] = "unavailable"
e.tick(); now[0] += 73 * 3600; e.tick(); s = {x["name"]: x for x in e.describe()["silent"]}["Жалюзі"]; check("a silent one: flat, and to be charged", s["flat"] and s["charge"])
check("…and the mark reaches this list at once", not {x["name"]: x for x in e.set("shade", "ui", charge=False)["silent"]}["Жалюзі"]["charge"])
try: e.set("nope", "ui", charge=True); refused = False
except dh.DeviceError: refused = True
check("an unknown device", refused)
state.write_text('{"charge": {"door": "yes", "cam": true}}', encoding="utf-8"); check("a damaged mark is no mark", new()._charge == {"cam": True})

TXT = ["Зарядіть: «A»", "замінити цього місяця: 1", "зарядити цього місяця: 2", "замінити цього місяця: 1 · зарядити цього місяця: 2", "Пристрої: «A» заряджають", "Пристрої: у «A» міняють батарейки"]
left = [x for x in TXT if re.search("[а-яіїєґ]", i18n.tr(x, "en"), re.I)]; check("everything has an English form", not left or print(left))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
