"""Звіт прогону за інтеграціями (AH-293): групи, час інтеграції, кнопка перезавантаження. Home Assistant — заступник."""
import datetime, json, logging, pathlib, tempfile, time, types
import _env  # noqa: F401
from aihome_cc import ha_groups as g, ha_ops as o, ha_ops_mcp as m
from aihome_cc.ha_compare import shrink

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

# ---- групи ----
OWN = {"s1": ("inv", "solarman"), "s2": ("inv", "solarman"), "s3": ("inv", "solarman"), "y": ("", "template"), "z": ("zb", "mqtt")}
ENT = {"inv": {"name": "solarman: Інвертор", "state": "setup_retry"}, "zb": {"name": "mqtt: Broker", "state": "loaded"}}
got = g.group(["free", "s1", "s2", "y", "z"], OWN, ENT, {"inv": 420.4, "zb": 901.0}.get, 900)
check("by integration, the largest first, those with no integration last", [(x["id"], x["name"], x["entities"]) for x in got] ==
      [("inv", "solarman: Інвертор", ["s1", "s2"]), ("zb", "mqtt: Broker", ["z"]), (None, "template", ["y"]), (None, "", ["free"])] or print(got))
check("the usual time, or «slow», or nothing", [(x["typical"], x["slow"]) for x in got] == [(420, False), (None, True), (None, False), (None, False)])
check("the time of an integration is the middle one of its entities: one odd sensor changes nothing", g.usual([40] * 29 + [580], 900, 30) == 40 and g.usual([100, 901], 900, 3) == 100 and g.usual([], 900, 5) is None)
check("…and a few troublemakers say nothing about the rest of it", g.usual([901.0], 900, 300) is None and g.usual([580], 900, 300) is None and g.usual([901.0] * 6, 900, 10) == 901 and g.usual([901.0] * 4, 900, 10) is None)
check("entities switched off in Home Assistant do not count", g.owners(types.SimpleNamespace(registry=lambda: [{"entity_id": "a", "platform": "p"}, {"entity_id": "b", "platform": "p", "disabled_by": "user"}])) == {"a": ("", "p")})
check("what came back leaves its group, an empty group goes away", [x["entities"] for x in g.narrow(got, ["s2", "free"])] == [["s2"], ["free"]] and got[0]["entities"] == ["s1", "s2"])
row = lambda i, state, **k: {"entry_id": i, "state": state, "supports_unload": True, "disabled_by": None, **k}      # noqa: E731
rep = {"groups": [{"id": "a"}, {"id": None}], "entries": [{"id": "b"}, {"name": "old"}]}
check("only our own ones that failed and can be reloaded", g.stuck(rep, [row("a", "setup_retry"), row("b", "setup_error"), row("c", "setup_retry")]) == ["a", "b"]
      and g.stuck(rep, [row("a", "loaded"), row("b", "setup_retry", supports_unload=False)]) == [] and g.stuck(rep, [row("a", "setup_retry", disabled_by="user")]) == [])
old = {"newly_unavailable": ["s1"], "worse": 1}; check("a report from before the groups shrinks as it did", "groups" not in shrink(old, {"unavailable": []}))

# ---- прогін ----
class Ha:
    """sensor.s0…s9 — інвертор, sensor.z0…z9 — Zigbee; back: сутність → через скільки секунд після перезапуску оживає (None — ніколи)."""
    def __init__(self): self.t, self.down, self.back, self.state, self.asked, self.mute, self.boot = 0.0, None, {}, "loaded", 0, False, -1000.0; self.shy = self.deaf = 0
    def up(self): return self.down is None or self.t >= self.down + 30
    def get(self, path, timeout=30):
        if not self.up(): raise ConnectionError("down")
        if path == "/api/config": return {"version": "1", "state": "RUNNING"}
        if path == "/api/states":
            since = self.t - self.down - 30 if self.down is not None else 1e9
            dead = {e for e, s in self.back.items() if self.down is not None and (s is None or since < s)}
            lu = datetime.datetime.fromtimestamp(self.boot, datetime.timezone.utc).isoformat()
            return [{"entity_id": e, "state": "unavailable" if e in dead else "1", "last_updated": lu} for e in self.registry(False)]
        if path.endswith("config_entries/entry") and self.deaf and self.down is not None and self.t > self.down + 3000: self.deaf -= 1; raise ConnectionError("busy")
        if path.endswith("config_entries/entry"):
            return [dict(row("inv", self.state if self.down is not None else "loaded"), domain="solarman", title="Інвертор"), dict(row("zb", "loaded"), domain="mqtt", title="Broker")]
        raise KeyError(path)
    def registry(self, count=True):
        ids = [f"sensor.{k}{i}" for k in "sz" for i in range(10)]
        if not count: return ids
        self.asked += 1
        if self.mute or self.asked <= self.shy: raise o.OpsError("no")
        return [{"entity_id": e, "config_entry_id": "inv" if ".s" in e else "zb", "platform": "solarman" if ".s" in e else "mqtt"} for e in ids]
    def post(self, path, body=None, timeout=30):
        if path.endswith("check_config"): return {"result": "valid"}
        self.down = self.boot = self.t; return []
    def sup(self, endpoint, timeout=30): raise KeyError(endpoint)

dirs = pathlib.Path(tempfile.mkdtemp())
def restart(ha, follow=False):
    fac = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a, **k: None), updates=types.SimpleNamespace(forget=lambda: None), run_engine_now=lambda n: None)
    def sleep(s): ha.t += s; time.sleep(0.0002)
    ops = o.HaOps(fac, logging.getLogger("t"), ha=ha, directory=dirs, quiet=lambda n: None, pc_reboot=lambda: None, sleep=sleep, now=lambda: ha.t, watch=False, follow=follow, resume=False)
    fac.ops = ops; t0 = ha.t; ops.start({"op": "restart", "kind": "core", "title": "Перезапустити Home Assistant", "target": "Home Assistant Core", "name": "x"}, "ui")
    for _ in range(5000):
        r = ops.runs[-1]
        if r["state"] != "running" and not (follow and "follow_until" in r): break
        time.sleep(0.002)
    with ops._lock: ops._save()          # прогін у пам'яті вже скінчився, а на диск ще пишеться: наступний читає той самий файл
    return ops, r, fac
inv = [f"sensor.s{i}" for i in range(10)]
ha = Ha(); ha.back = {e: 400 for e in inv[:9]}; ops, r, _ = restart(ha)
check("the first time nothing is known: the report has a group", [(x["id"], x["name"], len(x["entities"]), x["typical"]) for x in r["report"]["groups"]] == [("inv", "solarman: Інвертор", 9, None)] or print(r["report"]))
check("whose entities they are is asked once a run", ha.asked == 1)
ops._learn("core", {e: 400.0 for e in inv[:9]}, late=True)
ha = Ha(); ha.back = {inv[9]: 400}; ops, r, _ = restart(ha)
check("a new entity of a known integration is given the time of the integration", r["state"] == "done" or print(r["result"], r.get("report")))
ha = Ha(); ha.back = {"sensor.z1": 400}; ops, r, _ = restart(ha)
check("…and one of another integration is not", r["state"] == "warn" and r["report"]["groups"][0]["id"] == "zb")
ha = Ha(); ha.back = {e: None for e in inv}; ha.state = "setup_retry"; ops, r, fac = restart(ha, follow=True)
x = r["report"]["groups"][0]; check("the report says how long it usually takes", len(x["entities"]) == 10 and abs(x["typical"] - 400) < 60 or print(x))
check("the wait is over: the integration that did not load is offered for a reload", r["report"].get("stuck") == ["inv"] and r["state"] == "warn" and "follow_until" not in r)
ops.targets(); ops._targets_probe = ops._targets; ops._finish(ops.runs[-1], "warn", "x"); check("the list of integrations is read afresh after a run", ops._targets_probe is not None and ops._targets is None)
seen = m.mcp_read(fac, "ops_status", {})["runs"][0]["report"]; check("an agent gets the numbers, not the same list twice", seen["groups"][0]["n"] == 10 and "entities" not in seen["groups"][0] and len(seen["newly_unavailable"]) == 10 and "entities" in r["report"]["groups"][0])
ha = Ha(); ha.back = {**{e: None for e in inv[:3]}, **{e: 2000 for e in inv[3:]}}; ops, r, _ = restart(ha, follow=True)
check("while it is watched the group shrinks with the report; a loaded one is not offered", [len(x["entities"]) for x in r["report"]["groups"]] == [3] and r["report"]["stuck"] == [] or print(r["report"]))
ha = Ha(); ha.deaf = 2; ha.back = {e: None for e in inv}; ha.state = "setup_retry"; ops, r, _ = restart(ha, follow=True)
check("HA does not answer just when the wait is over: asked again", ha.deaf == 0 and r["report"].get("stuck") == ["inv"] or print(ha.deaf, ha.t, r["report"].get("stuck")))
ops.runs[-1]["report"].pop("stuck"); ops.runs[-1]["follow_until"] = ha.t - 5; ops._save()
late = o.HaOps(fac, logging.getLogger("t"), ha=ha, directory=dirs, quiet=lambda n: None, pc_reboot=lambda: None, sleep=lambda s: time.sleep(0.001), now=lambda: ha.t, watch=False, follow=True, resume=True)
for _ in range(500):
    if "follow_until" not in late.runs[-1]: break
    time.sleep(0.005)
check("the wait ran out while the core was down: it still looks what did not load", late.runs[-1]["report"].get("stuck") == ["inv"] and "follow_until" not in late.runs[-1])
(dirs / "recovery.json").unlink(); ops._times.clear()
ha = Ha(); ha.back = {"sensor.z1": None}; restart(ha); ha = Ha(); ha.back = {"sensor.z1": None}; restart(ha)
ha = Ha(); ha.back = {"sensor.z1": None, "sensor.z5": 60}; ops, r, _ = restart(ha)
check("one sleepy device does not make its integration slow: its neighbour is waited for", r["report"]["newly_unavailable"] == ["sensor.z1"] and r["report"]["groups"][0]["slow"] is False and ops._times["core"]["sensor.z5"][-1] < 200 or print(r["result"], ops._times))
ha = Ha(); ha.shy = 1; ha.back = {inv[0]: None}; ops, r, _ = restart(ha); check("the registry fails once: asked again in the same run", ha.asked == 2 and r["report"]["groups"][0]["id"] == "inv")
ha = Ha(); ha.mute = True; ha.back = {inv[0]: None}; ops, r, _ = restart(ha)
check("the registry is silent: the same report, one group without a name", r["state"] == "warn" and [(x["id"], x["name"]) for x in r["report"]["groups"]] == [(None, "")])
ha = Ha(); ops, r, _ = restart(ha); check("nothing is missing: nobody is asked, no groups", r["state"] == "done" and ha.asked == 0 and "groups" not in r["report"])
json.dumps(ops.runs)
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
