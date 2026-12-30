"""Ланцюг MQTT → Zigbee → Thread (AH-180): яку ланку названо, що чекає, коли сповіщати."""
import json, logging, pathlib, tempfile, types
import _env  # noqa: F401
from aihome_cc import radio, checks, state

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
tmp = pathlib.Path(tempfile.mkdtemp())
TEXTS = set()
SENS = {"Sensors": {"esp32_temp": "45.3", "uptime": 90000, "socket_uptime": 0, "socket2_uptime": 80000}}


class Mqtt:
    t_loop = "aihome/cc/loop"; enabled = True
    def __init__(self): self.connected, self.refused, self.echo, self.watch = True, "", True, None
    def publish_loop(self, n):
        if self.echo: self.watch.on_message(self.t_loop, n.encode())
        return True


class World:
    def __init__(self, name="a"):
        self.t = 1_000_000.0; self.hub = True; self.otbr = {"State": 3, "NumOfRouter": 3}; self.addons = {}; self.dead = []
        self.urls = []; self.addon_calls = 0; self.runs = 0
        radio.LOOP_WAIT = 0.01
        self.file = tmp / f"{name}.json"
        self.w = self.make()
    def make(self):
        w = radio.RadioWatch(types.SimpleNamespace(run_engine_now=lambda n: setattr(self, "runs", self.runs + 1)), log, http=self.http,
                             addons=self.get_addons, otbr_url=lambda: "http://hub:8080", ha_dead=lambda: self.dead, now=lambda: self.t, state=self.file)
        w.mqtt = Mqtt(); w.mqtt.watch = w
        return w
    def get_addons(self): self.addon_calls += 1; return self.addons
    def http(self, url):
        self.urls.append(url)
        if url.endswith("/node"):
            if self.otbr is None: raise OSError("down")
            return self.otbr
        if not self.hub: raise OSError("timeout")
        return SENS
    def put(self, topic, body): self.w.on_message("zigbee2mqtt/" + topic, body if isinstance(body, bytes) else json.dumps(body).encode())
    def health(self, total, up=99999): self.put("bridge/health", {"response_time": self.t * 1000, "process": {"uptime_sec": up},
                                                                "devices": {f"0x{i}": {"messages": total // 10} for i in range(10)}})
    def up(self):
        self.put("bridge/info", {"version": "2.14.4", "config": {"serial": {"port": "tcp://10.0.0.5:7638"}, "health": {"interval": 10}}})
        self.put("bridge/state", {"state": "online"})
        for i in range(10): self.put(f"D{i}/availability", {"state": "online"})
        self.health(1000)
        return self
    def tick(self, n=1):
        for _ in range(n):
            r = self.w.tick(); self.t += 60
            for l in r["links"]: TEXTS.update((l["title"], l["detail"]))
        return {x["id"]: x for x in r["links"]}

# --- усе гаразд і навантаження ---
a = World().up(); L = a.tick()
check("all links ok", [x["state"] for x in L.values()] == ["ok"] * 5 and list(L) == ["mqtt:broker", "radio:hub", "zigbee:bridge", "zigbee:net", "thread:otbr"])
for i in range(1, 60):
    if i % 10 == 0: a.health(1000 + i * 100)
    a.tick()
check("an hour costs about 12 requests to the hub and 12 to OTBR", len(a.urls) <= 26)
check("Supervisor is not asked while healthy", a.addon_calls == 0)
check("no problems, no extra watchdog runs", not a.w.confirmed and a.runs == 0)
check("message rate from two reports", "100 повідомлень/хв" in a.tick()["zigbee:net"]["detail"])
check("never talks to the coordinator port", not any("7638" in u for u in a.urls))

# --- брокер ---
b = World("b").up(); b.tick(); b.w.mqtt.connected = False; b.addons = {"core_mosquitto": "stopped"}
L = b.tick()
check("broker stopped is named", "зупинено" in L["mqtt:broker"]["title"])
check("zigbee waits, is not a second problem", L["zigbee:bridge"]["blocked"] and L["zigbee:bridge"]["state"] == "unknown")
check("not reported at once", not b.w.confirmed)
b.tick(2); check("confirmed after ~2 min, only the root", list(b.w.confirmed) == ["mqtt:broker"] and b.runs == 1)
b.addons = {"core_mosquitto": "started"}; check("running but not accepting", "не приймає" in b.tick()["mqtt:broker"]["title"])
b.w.mqtt.refused = "Not authorized"; check("refused login", "відмовляє" in b.tick()["mqtt:broker"]["title"])
b.w.mqtt.connected, b.w.mqtt.refused = True, ""; b.tick(); check("one good tick is not enough", b.w.confirmed)
b.health(1500); b.tick(); check("cleared after two", not b.w.confirmed and b.runs == 2)

f = World("f").up(); f.tick(); f.w.mqtt.echo = False; f.tick(); L = f.tick()
check("messages do not flow", L["mqtt:flow"]["state"] == "warn" and "mqtt:broker" not in L and L["zigbee:bridge"]["blocked"])

# --- хаб і міст ---
c = World("c").up(); c.tick(); c.hub = False; c.otbr = None; c.put("bridge/state", {"state": "offline"}); L = c.tick()
check("hub down is the root at once", L["radio:hub"]["state"] == "warn" and L["zigbee:bridge"]["blocked"] and L["thread:otbr"]["blocked"])
c.tick(2); check("one problem for the whole chain", list(c.w.confirmed) == ["radio:hub"])
d = World("d").up(); d.tick(); d.hub = False; d.tick(12); L = d.tick()
check("hub web page dead but Zigbee alive is not a problem", L["radio:hub"]["state"] == "unknown" and not d.w.confirmed)
e = World("e").up(); e.tick(); e.put("bridge/state", b"offline"); e.addons = {"45df_zigbee2mqtt": "stopped"}
check("z2m add-on stopped", "зупинено" in e.tick()["zigbee:bridge"]["title"])
e.addons = {"45df_zigbee2mqtt": "started"}; check("z2m runs without the network", "не піднято" in e.tick()["zigbee:bridge"]["title"])
SENS["Sensors"]["socket2_uptime"] = 0; check("coordinator socket is idle", "не під'єднано до координатора" in e.tick()["zigbee:bridge"]["title"]); SENS["Sensors"]["socket2_uptime"] = 80000
e.tick(3); check("bridge confirmed", list(e.w.confirmed) == ["zigbee:bridge"])
e.w.mqtt.connected = False; e.tick(3); check("no false recovery while the broker is down", "zigbee:bridge" in e.w.confirmed)

# --- тиша й розсинхрон ---
g = World("g").up(); g.tick(); g.t += 600; g.health(1000); L = g.tick()
check("silent network", L["zigbee:silent"]["state"] == "warn" and "жодного" in L["zigbee:silent"]["title"])
g.health(5, up=30); g.t += 1; check("counters reset on restart are not silence", "zigbee:net" in g.tick())
h = World("h").up(); h.tick(); h.t += 1700; check("report is overdue", "не звітує" in h.tick()["zigbee:silent"]["title"])
h.put("bridge/state", {"state": "offline"}); h.t += 7200; h.put("bridge/state", {"state": "online"})
check("just restarted bridge gets time for its first report", "zigbee:silent" not in h.tick())
i = World("i").up(); i.dead = ["D1", "D2", "D3", "Asleep"]; L = i.tick(); check("one comparison is not a verdict", "zigbee:desync" not in L)
L = i.tick(); check("desync names devices alive in the broker only", "3" in L["zigbee:desync"]["title"] and "Asleep" not in L["zigbee:desync"]["detail"])
i.dead = []; i.tick(4); check("desync cleared", not i.w.confirmed)

# --- Thread ---
j = World("j").up(); j.tick(); j.otbr = {"State": 1, "NumOfRouter": 0}; j.t += 300; L = j.tick()
check("detached", "мережі Thread немає" in L["thread:otbr"]["title"])
j.otbr = {"State": "leader", "NumOfRouter": 1}; j.t += 300; check("text role of newer OTBR", j.tick()["thread:otbr"]["state"] == "ok")
j.otbr = None; j.t += 300; j.tick(); check("OTBR down while the hub is up", j.tick()["thread:otbr"]["state"] == "warn")

# --- інший дім, пам'ять, огляд ---
k = World("k"); k.w._otbr_fn = lambda: ""; k.w.mqtt.enabled = False
check("no MQTT — no rows", k.tick() == {})
k.w.mqtt.enabled = True; check("a home with only a broker", list(k.tick()) == ["mqtt:broker"])
b2 = World("b"); L = b2.tick(); check("after a restart the absence is noticed, not forgotten", "zigbee:bridge" in L)
b2.tick(3); check("Zigbee2MQTT removed from the home is forgotten", "zigbee:bridge" not in b2.tick())
check("foreign topics are left to the adapter", a.w.on_message("aihome/cc/cmd/set/x", b"1") is False)
a.put("bridge/health", b"{broken"); check("broken payload is survived", a.tick()["mqtt:broker"]["state"] == "ok")
reg = checks.CheckRegistry(tmp / "checks.json"); radio.register(reg, c.w)
res = {x.id: {"status": "ok"} for x in reg.all()}
rows = state.check_items(reg, res, {})["radio"]
check("overview shows live links", [r["id"] for r in rows] == list(c.tick()) and rows[0]["check"] == "mqtt")
check("watchdog gets confirmed ones", reg.get("zigbee").run(None, {}, True) == [("radio:hub", c.w.confirmed["radio:hub"])])
reg.set_enabled("zigbee", False); check("paused", any(r["paused"] for r in state.check_items(reg, res, {})["radio"]))
import re
from aihome_cc.i18n import tr
TEXTS |= {t for _, title, _, o, s in radio.CHECKS for t in (title, o, s)} | {radio.GROUP_TITLE}
left = [t for t in TEXTS if re.search("[А-Яа-яіїєґ]", tr(t, "en"))]
check(f"every line has an English text: {left}", not left)
print(f"{ok} ok, {fail} fail")
raise SystemExit(bool(fail))
