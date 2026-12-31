"""Скільки разів спрацювали б тригери чернетки (AH-233)."""
import datetime, urllib.parse
import _env  # noqa: F401
from aihome_cc import ha_replay as rp, ha_tools as h

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

NOW = datetime.datetime(2026, 5, 14, 12, 0).timestamp()        # четвер
iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()      # noqa: E731
H = {"binary_sensor.m": [(-9000, "off"), (-8000, "on"), (-7990, "off"), (-5000, "on"), (-3000, "unavailable"), (-2900, "on"), (-100, "off")],
     "sensor.t": [(-9000, "25"), (-8000, "20"), (-7000, "26"), (-6000, "27"), (-5000, "unknown"), (-4000, "26"), (-3000, "10")]}
asked = []
def api(method, path, timeout=0):
    asked.append(path); q = urllib.parse.parse_qs(path.split("?")[1])["filter_entity_id"][0].split(",")
    return [[{"entity_id": e if i == 0 else None, "state": s, "last_changed": iso(NOW + t)} for i, (t, s) in enumerate(H[e])] for e in q if e in H]
R = lambda *tr: rp.replay(api, list(tr), NOW)      # noqa: E731
S = lambda **k: {"trigger": "state", "entity_id": "binary_sensor.m", **k}      # noqa: E731
N = lambda **k: {"trigger": "numeric_state", "entity_id": "sensor.t", **k}      # noqa: E731

check("state: to", R(S(to="on"))["times"] == 3)
check("state: from and to", R(S(**{"from": "off"}, to="on"))["times"] == 2)
check("state: for drops the short ones", R(S(to="on", **{"for": "00:01:00"}))["times"] == 2 and R(S(to="on", **{"for": {"minutes": 1}}))["times"] == 2)
check("state: a hold that has not ended yet does not count", R(S(to="off", **{"for": 200}))["times"] == 1)
check("state: not_to, not_from", R(S(not_to=["unavailable"], not_from=["unavailable"]))["times"] == 4)
check("state: without conditions it fires on attributes too, so it is not counted", R(S())["counted"] is False and R(S())["skipped"] == ["state"])
check("state: any state but one that never came is every change", R(S(not_to=["zz"]))["times"] == 6)
check("a history shorter than three days is named so", 0 < R(S(to="on"))["days"] < 3 and h._span(R(S(to="on"))["days"]).endswith("год") and h._span(3) == "3 доби")
check("numeric: only a crossing counts, not every reading inside", R(N(above=24))["times"] == 2)
check("numeric: below", R(N(below=24))["times"] == 2)
check("numeric: a limit from another entity is not counted", R(N(above="sensor.x"))["skipped"] == ["numeric_state"])
check("time: once a day, by weekday", R({"trigger": "time", "at": "07:00:00"})["times"] == 3 and R({"trigger": "time", "at": ["07:00:00", "23:30"]})["times"] == 6 and R({"trigger": "time", "at": "07:00:00", "weekday": ["thu"]})["times"] == 1)
check("time from a helper is not counted", R({"trigger": "time", "at": "input_datetime.x"})["counted"] is False)
r = R(S(to="on"), {"platform": "sun", "event": "sunset"}, {"trigger": "template"})
check("what cannot be counted is named", r["times"] == 3 and r["skipped"] == ["sun", "template"] and r["counted"])
check("no history is not zero times", R({"trigger": "state", "entity_id": "binary_sensor.none", "to": "on"})["counted"] is False)
check("a switched-off trigger does not count", R(S(to="on", enabled=False), S(to="off"))["times"] == 2)
check("the old spelling, one trigger as a dict and nested lists", rp.replay(api, {"platform": "state", "entity_id": "binary_sensor.m", "to": "on"}, NOW)["times"] == 3 and R({"triggers": [S(to="on")]})["times"] == 3)
check("an attribute or a template hold is not counted", R(S(attribute="a"))["counted"] is False and R(S(**{"for": "{{ 1 }}"}))["counted"] is False)
check("the latest times are listed, no more than five", len(R(S(not_to=["zz"]))["last"]) == 5 and abs(R(S(to="on"))["last"][-1] - (NOW - 2900)) < 1)
asked.clear(); r = R({"trigger": "state", "entity_id": [f"light.a{i}" for i in range(30)]})
check("too many entities: the history is not asked for", not asked and r["counted"] is False)
check("nonsense does not break it", rp.replay(api, None, NOW)["counted"] is False and rp.replay(api, ["x", 5], NOW)["times"] == 0)
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
