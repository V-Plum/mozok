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
# ---- перезапуск після оновлень (AH-267) ----
ISSUES = [{"domain": "marketplace", "issue_domain": "adaptive_lighting", "issue_id": "restart_required_1_tags/v1", "translation_key": "restart_required",
           "translation_placeholders": {"name": "Adaptive Lighting"}, "ignored": False, "created": "2026-12-30T22:39:26+00:00"},
          {"domain": "hacs", "issue_id": "restart_required_2_x", "translation_key": "other", "translation_placeholders": None, "created": "2026-12-31T00:24:44+00:00"},
          {"domain": "hacs", "issue_id": "restart_required_3", "translation_key": "restart_required", "translation_placeholders": {"name": "Hidden"}, "ignored": True},
          {"domain": "zha", "issue_id": "wrong_silabs_firmware", "translation_key": "wrong_firmware"}, "junk"]
want = u.restart_pending(ISSUES)
check("restart wanted: by key or by id, oldest first, ignored and unrelated left out",
      [w["name"] for w in want] == ["Adaptive Lighting", "hacs"] and want[0]["since"].startswith("2026-12-30"))
twice = u.restart_pending(ISSUES[:1] + [dict(ISSUES[0], issue_id="restart_required_1_tags/v2", created="2026-12-31T10:00:00+00:00")]
                          + [{"translation_key": "restart_required", "translation_placeholders": {"name": "Gone"}, "dismissed_version": "2026.12.4"}])
check("one integration updated twice is one line, with the earliest time; dismissed ones are left out",
      len(twice) == 1 and twice[0]["since"].startswith("2026-12-30"))
check("installed integrations of the add-on store, by repository", u.store_repos([
    {"full_name": "AlexxIT/SonoffLAN", "category": "integration", "installed": True}, {"full_name": "a/card", "category": "plugin", "installed": True},
    {"full_name": "b/not-installed", "category": "integration", "installed": False}, "junk"]) == {"alexxit/sonofflan"})
MAN = [{"domain": "adaptive_lighting", "is_built_in": False, "documentation": "https://github.com/Basnijholt/adaptive-lighting#readme", "issue_tracker": None},
       {"domain": "frigate", "is_built_in": False, "documentation": "https://github.com/blakeblackshear/frigate", "issue_tracker": "https://github.com/blakeblackshear/frigate-hass-integration/issues"},
       {"domain": "hue", "is_built_in": True, "documentation": "https://github.com/home-assistant/core"}, {"domain": "odd"}, None]
repos = u.custom_repos(MAN)
check("repositories of custom integrations, from either link, built-in ones left out",
      repos == {"basnijholt/adaptive-lighting", "blakeblackshear/frigate", "blakeblackshear/frigate-hass-integration"})
flagged = {r["id"]: r["restart_after"] for r in u.shape([
    ent("update.al", "on", title="Adaptive Lighting", release_url="https://github.com/basnijholt/adaptive-lighting/releases/tag/v1.36.0"),
    ent("update.frigate_update", "on", title="Frigate", release_url="https://github.com/blakeblackshear/frigate-hass-integration/releases/tag/v5"),
    ent("update.card", "on", title="Some Card", release_url="https://github.com/someone/some-card/releases/tag/v7"),
    ent("update.addon", "on", title="Zigbee2MQTT", release_url=None),
    ent("update.fw", "on", friendly_name="Lamp Firmware", device_class="firmware", release_url="https://github.com/basnijholt/adaptive-lighting/x")], repos)}
check("an update needs a restart afterwards only when it is a custom integration", flagged == {
    "update.al": True, "update.frigate_update": True, "update.card": False, "update.addon": False, "update.fw": False})
check("without manifests nothing is flagged", not any(r["restart_after"] for r in rows))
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
def extra(want_repos=True):
    calls["x"] = calls.get("x", 0) + 1
    calls["repos_asked"] = calls.get("repos_asked", 0) + bool(want_repos)
    if calls.get("xfail"): raise OSError("no repairs")
    return calls.get("issues", ISSUES), (calls.get("repos", repos) if want_repos else None)
def notes(eid):
    calls["n"].append(eid)
    if eid.endswith("core_update"): raise TimeoutError
    return "# notes " + "x" * 100_000
up = u.Updates(logging.getLogger("t"), states, notes, now=lambda: clock[0], extra=extra)
d = up.describe()
check("describe says what Home Assistant wants a restart for", d["restart"]["needed"] and [w["name"] for w in d["restart"]["for"]] == ["Adaptive Lighting", "hacs"])
check("describe", d["available"] == 3 and len(d["items"]) == 6 and d["error"] == "")
up.describe(); check("cached 60 s", calls["s"] == 1)
clock[0] = 61; up.describe(); check("refetched after 60 s", calls["s"] == 2)
up.describe(True); check("forced refresh", calls["s"] == 3)
calls["fail"] = True; clock[0] = 200
d = up.describe()
check("HA down → last known list with an error", d["error"] and len(d["items"]) == 6 and d["at"] == 61)
check("…and still says what waited for a restart", d["restart"]["needed"])
calls["fail"] = False
calls["xfail"] = True; clock[0] = 300
d = up.describe()
check("repairs unreadable → the list of updates still comes, the last known restart list stays", d["error"] == "" and d["at"] == 300 and d["restart"]["needed"])
calls["xfail"] = False; calls["issues"] = []; clock[0] = 400
check("after the restart Home Assistant drops the issues and so does Mozok", up.describe()["restart"] == {"needed": False, "for": []} and up.restart_wanted() == [])
calls["issues"] = ISSUES; up.describe(True)
n = calls["s"]
check("the non-blocking view for the overview: last known, no call", [w["name"] for w in up.restart_wanted()] == ["Adaptive Lighting", "hacs"] and calls["s"] == n)
check("the heavy list of repositories is asked for once an hour, not on every refresh", calls["repos_asked"] == 1)
clock[0] = 4100; calls["repos"] = None; calls["issues"] = None; up.describe()
check("a part that did not read keeps its previous value", calls["repos_asked"] == 2 and up.describe()["restart"]["needed"] and up._repos == repos)
for i in range(u.RESTART_MISSES):
    clock[0] += 100; up.describe()
check("…but issues unreadable many times in a row stop being shown", up.describe()["restart"] == {"needed": False, "for": []})
calls["issues"] = ISSUES; calls["fail"] = True; clock[0] += 1000
import threading as _th, time as _t
def settle():
    for _ in range(100):
        if not any(t.name == "updates-warm" for t in _th.enumerate()): return
        _t.sleep(0.02)
n = calls["s"]
for _ in range(50): up.restart_wanted()
settle()
check("a stale list is refreshed in the background once, however often the overview asks, even when it fails", calls["s"] == n + 1)
clock[0] += 30; up.restart_wanted(); up.peek(); settle()
check("…and not again within a minute", calls["s"] == n + 1)
clock[0] += 31; up.restart_wanted(); settle()
check("…then once more", calls["s"] == n + 2)
calls["fail"] = False; up.describe(True); n = calls["s"]
up.forget(); up.restart_wanted(); settle()
check("after an update or a restart the list is read anew at the next look", calls["s"] == n + 1 and up.describe()["restart"]["needed"])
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
