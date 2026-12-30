"""Тести переліку оновлень HA (AH-158): розбір сутностей update.*, кеш, примітки."""
import sys, logging
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import updates as u

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

def ent(eid, state="off", **a): return {"entity_id": eid, "state": state, "attributes": a}
STATES = [
    ent("sensor.x", "1"),
    ent("update.lamp_firmware", "on", friendly_name="Офіс: лампа Firmware", device_class="firmware", installed_version="1.0", latest_version="1.1", supported_features=1),
    ent("update.home_assistant_supervisor_update", title="Home Assistant Supervisor", installed_version="2026.12.4", latest_version="2026.12.4", supported_features=5, auto_update=True),
    ent("update.zigbee2mqtt_update", "on", title="Zigbee2MQTT", installed_version="2.14.4", latest_version="2.15.0", supported_features=25, release_url="https://x/y", release_summary="s" * 900),
    ent("update.home_assistant_core_update", "on", title="Home Assistant Core", installed_version="2026.12.3", latest_version="2026.12.4", supported_features=31, in_progress=True, update_percentage=40),
    ent("update.dead", "unavailable", friendly_name="Dead Update"),
    ent("update.hacs_thing_update", title="Thing", installed_version="1", latest_version="1", skipped_version="0.9"),
]
rows = u.shape(STATES)
by = {r["id"]: r for r in rows}
check("only update.*", len(rows) == 6 and "sensor.x" not in by)
check("order: system first, then available, software before firmware", [r["id"] for r in rows][:4] ==
      ["update.home_assistant_core_update", "update.home_assistant_supervisor_update", "update.zigbee2mqtt_update", "update.lamp_firmware"])
check("kinds", by["update.lamp_firmware"]["kind"] == "firmware" and by["update.zigbee2mqtt_update"]["kind"] == "software" and by["update.home_assistant_core_update"]["kind"] == "system")
check("name: title, or friendly name without the tail", by["update.lamp_firmware"]["name"] == "Офіс: лампа" and by["update.dead"]["name"] == "Dead" and by["update.zigbee2mqtt_update"]["name"] == "Zigbee2MQTT")
check("features", by["update.zigbee2mqtt_update"]["has_notes"] and by["update.zigbee2mqtt_update"]["backup"] and not by["update.lamp_firmware"]["has_notes"])
check("progress and flags", by["update.home_assistant_core_update"]["in_progress"] and by["update.home_assistant_core_update"]["percent"] == 40
      and by["update.home_assistant_supervisor_update"]["auto"] and by["update.dead"]["unavailable"] and by["update.hacs_thing_update"]["skipped"] == "0.9")
check("summary clipped", len(by["update.zigbee2mqtt_update"]["summary"]) == 600)

clock = [0.0]; calls = {"s": 0, "n": []}
def states():
    calls["s"] += 1
    if calls.get("fail"): raise OSError("down")
    return STATES
def notes(eid):
    calls["n"].append(eid)
    if eid.endswith("core_update"): raise TimeoutError
    return "# notes " + "x" * 100_000
up = u.Updates(logging.getLogger("t"), states, notes, now=lambda: clock[0])
d = up.describe()
check("describe", d["available"] == 3 and len(d["items"]) == 6 and d["error"] == "")
up.describe(); check("cached 60 s", calls["s"] == 1)
clock[0] = 61; up.describe(); check("refetched after 60 s", calls["s"] == 2)
up.describe(True); check("forced refresh", calls["s"] == 3)
calls["fail"] = True; clock[0] = 200
d = up.describe()
check("HA down → last known list with an error", d["error"] and len(d["items"]) == 6 and d["at"] == 61)
calls["fail"] = False
check("notes via WS, clipped", len(up.notes("update.zigbee2mqtt_update")) == 60_000 and calls["n"] == ["update.zigbee2mqtt_update"])
check("no notes feature → summary, no WS call", up.notes("update.lamp_firmware") == "" and len(calls["n"]) == 1)
try:
    up.notes("update.home_assistant_core_update"); check("notes failure → UpdatesError", False)
except u.UpdatesError:
    check("notes failure → UpdatesError", True)
try:
    up.notes("update.nope"); check("unknown entity", False)
except KeyError:
    check("unknown entity", True)
print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
