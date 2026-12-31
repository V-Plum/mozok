"""Демо-режим (AH-271): заступник Home Assistant відповідає так, як ядро читає справжній; демо нічого справжнього не чіпає."""
import asyncio, json, os, pathlib, re, socket, subprocess, sys, threading, time
import _env  # noqa: F401 — ізольована тека даних
import yaml

TOOLS = pathlib.Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import demo, demo_home, demo_seed
from aihome_cc import home as hm, updates as up, ha_ops

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

# ---- вигаданий дім ----
for lang in ("uk", "en"):
    h = demo_home.Home(lang)
    ids = [e["entity_id"] for e in h.entities]
    check(f"{lang}: every entity has a state and a unique id", len(ids) == len(set(ids)) == len(h.states) and all(i in h.states for i in ids))
    check(f"{lang}: every device sits in a known room or nowhere", all(d["area_id"] in {a[0] for a in demo_home.AREAS} | {None} for d in h.devices))
    check(f"{lang}: names follow the language", ("Кухня" in json.dumps(h.states, ensure_ascii=False)) == (lang == "uk") and ("Kitchen" in json.dumps(h.states)) == (lang == "en"))
h = demo_home.Home("en")
waiting = [s for s in h.states.values() if s["entity_id"].startswith("update.") and s["state"] == "on"]
check("some updates wait, some do not", len(waiting) == 4 and len([s for s in h.states.values() if s["entity_id"].startswith("update.")]) == 7)
h.call("update", "install", {"entity_id": "update.adaptive_lighting_update"})
check("an installed update is no longer waiting, and a custom integration then asks for a restart",
      h.states["update.adaptive_lighting_update"]["state"] == "off" and [i["issue_id"] for i in h.issues] == ["restart_required_adaptive_lighting"])
h.call("homeassistant", "restart", {})
check("a restart takes the home away for a moment and clears the request", h.down_until > time.time() and h.issues == [])
h.down_until = 0
h.call("light", "turn_off", {"entity_id": ["light.living_ceiling_light"]})
check("a light can be switched in the made-up home", h.states["light.living_ceiling_light"]["state"] == "off")
check("an unknown supervisor path and an unknown command are refused, not invented", h.supervisor("/nope") is None and h.ws({"type": "nope/x"})[0] is False)
check("a supervisor write is noted and changes nothing", h.ws({"type": "supervisor/api", "endpoint": "/addons/zigbee2mqtt/restart", "method": "post"})[0] and h.calls[-1]["method"] == "post")

# ---- справжній сервер: ядро читає його своїми ж функціями ----
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
home = demo_home.Home("en")
server = demo_home.serve(port, "en", home)
threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True).start()
url = f"http://127.0.0.1:{port}"
for _ in range(100):
    try: socket.create_connection(("127.0.0.1", port), timeout=0.2).close(); break
    except OSError: time.sleep(0.1)
try:
    p = hm.probe(url, demo_home.TOKEN)
    check("the core takes it for Home Assistant OS with an administrator token", p["kind"] == "os" and p["admin"] is True and p["version"] == demo_home.VERSION and not p["old"])
    try: hm.probe(url, "wrong"); check("a wrong token is refused", False)
    except hm.HomeError as e: check("a wrong token is refused", "токен" in str(e))
    states = hm.request(url, demo_home.TOKEN, "GET", "/api/states")
    check("states come as Home Assistant gives them", isinstance(states, list) and all({"entity_id", "state", "attributes", "last_changed"} <= set(x) for x in states))
    entries = hm.request(url, demo_home.TOKEN, "GET", "/api/config/config_entries/entry")
    check("one integration is not working, the rest are loaded", [e["domain"] for e in entries if e["state"] != "loaded"] == ["demo_tv"])
    notes, addons, health, issues = hm.ws_call(url, demo_home.TOKEN, {"type": "update/release_notes", "entity_id": "update.home_assistant_core_update"},
                                               {"type": "supervisor/api", "endpoint": "/addons", "method": "get"}, {"type": "system_health/info"}, {"type": "repairs/list_issues"})
    check("release notes, add-ons, system health and repairs answer over WebSocket", "Breaking changes" in notes and len(addons["addons"]) == 6
          and health["data"]["homeassistant"]["info"]["installation_type"] == "Home Assistant OS" and issues == {"issues": []})
    check("an unknown command gives None, like a failed one in Home Assistant", hm.ws_call(url, demo_home.TOKEN, {"type": "nope/x"}) == [None])
    hist = hm.request(url, demo_home.TOKEN, "GET", "/api/history/period/2026-01-01T00:00:00+00:00?filter_entity_id=sensor.power_now,sensor.solar_power")
    check("a day of history: 96 points per sensor, the last one is the current state", [len(r) for r in hist] == [96, 96] and hist[0][-1]["state"] == home.states["sensor.power_now"]["state"])
    api = lambda m, path, body=None: hm.request(url, demo_home.TOKEN, m, path, body)   # noqa: E731
    def refused(m, path, body=None):
        try: api(m, path, body); return 0
        except Exception as e: return getattr(e, "code", -1)
    check("every automation of the home has a text that names only entities the home has", len(home.automations) == 5
          and all(api("GET", f"/api/config/automation/config/{s['attributes']['id']}")["alias"] == s["attributes"]["friendly_name"] for s in states if s["entity_id"].startswith("automation."))
          and set(re.findall(r"\b(?:light|switch|climate|cover|person|binary_sensor)\.\w+(?=[\"'])", json.dumps(home.automations))) - {"light.turn_on", "light.turn_off", "switch.turn_on", "switch.turn_off", "climate.set_temperature", "cover.close_cover"} <= set(home.states))
    run = hm.ws_call(url, demo_home.TOKEN, {"type": "trace/list", "domain": "automation", "item_id": "leak_alarm"})[0]
    one = hm.ws_call(url, demo_home.TOKEN, {"type": "trace/get", "domain": "automation", "item_id": "leak_alarm", "run_id": run[0]["run_id"]})[0]
    check("its runs can be listed and opened", len(run) == 1 and "trace" not in run[0] and list(one["trace"]) == ["trigger/0", "action/0", "action/1"])
    api("POST", "/api/config/automation/config/1364734554758", {"alias": "Porch", "triggers": [], "actions": []})
    new = home.states.get("automation.porch")
    api("DELETE", "/api/config/automation/config/1364734554758")
    check("an automation can be written and removed, in the made-up home only", new and new["attributes"]["id"] == "1364734554758" and "automation.porch" not in home.states
          and refused("GET", "/api/config/automation/config/1364734554758") == 404)
    api("POST", "/api/config/automation/config/night_mode", {**home.automations["night_mode"], "triggers": {"trigger": "time", "at": "23:00:00"}, "actions": {"action": "light.turn_off"}})
    lone = hm.ws_call(url, demo_home.TOKEN, {"type": "trace/list", "domain": "automation", "item_id": "night_mode"})[0]
    check("a trigger and an action written without a list still give a run", lone[0]["trigger"] == "time" and lone[0]["last_step"] == "action/0")
    api("POST", "/api/config/config_entries/entry/entry_tv/reload", {})
    check("reloading the integration that is not working brings it back; an unknown one is refused",
          all(e["state"] == "loaded" for e in api("GET", "/api/config/config_entries/entry")) and refused("POST", "/api/config/config_entries/entry/nope/reload", {}) == 404)
    api("POST", "/api/services/update/install", {"entity_id": "update.zigbee2mqtt_update"})
    z = next(a for a in hm.ws_call(url, demo_home.TOKEN, {"type": "supervisor/api", "endpoint": "/addons", "method": "get"})[0]["addons"] if a["slug"] == "zigbee2mqtt")
    check("an updated add-on has the new version", z["version"] == "2.14.4" and z["update_available"] is False)
    home.down_until = time.time() + 30
    try: hm.request(url, demo_home.TOKEN, "GET", "/api/"); check("while 'restarting' the home does not answer", False)
    except Exception: check("while 'restarting' the home does not answer", True)
    home.down_until = 0
    check("the configuration check before a restart passes", hm.request(url, demo_home.TOKEN, "POST", "/api/config/core/check_config", {})["result"] == "valid")
    hm.request(url, demo_home.TOKEN, "POST", "/api/services/hassio/host_reboot", {})
    try: hm.ws_call(url, demo_home.TOKEN, {"type": "get_config"}); gone = False
    except hm.HomeError: gone = False
    except Exception: gone = True
    check("a host reboot takes the home away too, and WebSocket then drops instead of blaming the token", home.down_until > time.time() and gone)
    home.down_until = 0
finally:
    server.should_exit = True

# ---- вигаданий роутер: ядро працює з ним як зі справжнім ----
import logging, types
import demo_router
from aihome_cc import network as nw, routers
from aihome_cc import default_gateway
real_types, real_gw = dict(routers.TYPES), default_gateway.gateways
demo_router.install(); check("the demo does not look for this computer's own router", default_gateway.gateways() == [] and "default_gateway.gateways()" in pathlib.Path(nw.__file__).read_text(encoding="utf-8"))
default_gateway.gateways = real_gw; routers.TYPES.clear(); routers.TYPES.update(real_types)
os.environ["MOZOK_DEMO_LANG"] = "en"
rec = yaml.safe_load(demo.config_text(8797, "en"))["network"]["routers"][0]
quiet = logging.getLogger("demo-router-test"); quiet.addHandler(logging.NullHandler()); quiet.propagate = False
clock = [time.time()]
class Conf:
    def get(self, k, d=None): return [rec] if k == "network.routers" else d
class Boxed(demo_router.DemoRouter):
    def __init__(self, *a_, **kw): super().__init__(*a_, now=lambda: clock[0], **kw)
fac = types.SimpleNamespace(config=Conf(), journal=types.SimpleNamespace(add=lambda *a_, **k_: None), run_engine_now=lambda n_: None)
state_dir = pathlib.Path(__import__("tempfile").mkdtemp())
net = nw.Network(fac, quiet, state=state_dir / "network.json", now=lambda: clock[0], types={"demo": Boxed})
check("the made-up router keeps the contract of a real one", routers.check(demo_router.DemoRouter) == [] and rec["type"] == "demo")
net.tick(); shown = net.describe()
row = shown["routers"][0]
check("the network page has devices, clients and a working internet; the garage sensor is the one that drops, for its weak signal",
      row["error"] == "" and len(row["devices"]) == 4 and len(row["clients"]) == 10 and row["wan"][0]["up"] and [(x["name"], x["drops"], bool(x["reason"])) for x in shown["trouble"]] == [("Garage sensor", 4, True)])
check("every address is from the ranges for examples", all(c["id"].startswith("00:00:5e:00:53:") for c in row["clients"] + row["devices"]) and row["wan"][0]["ip"].startswith("203.0.113."))
r_ = net._router(rec)
was = r_.radio_set(demo_router.AP2, "2.4", {"min_signal": None, "channel": 6})
r_.client_pin(demo_router.SENSOR, demo_router.AP1); clock[0] += 60
now_ = net._refresh(rec, 0)["data"]
check("changes work in the made-up network", was["channel"] == 11 and next(d for d in now_["devices"] if d["id"] == demo_router.AP2)["radios"][0]["channel"] == 6
      and next(c for c in now_["clients"] if c["id"] == demo_router.SENSOR)["device"] == demo_router.AP1)
r_.device_restart(demo_router.AP2)
off_ = next(d for d in net._refresh(rec, 0)["data"]["devices"] if d["id"] == demo_router.AP2)["state"]; clock[0] += 60
back_ = next(d for d in net._refresh(rec, 0)["data"]["devices"] if d["id"] == demo_router.AP2)
check("a restarted access point goes away and comes back", off_ == "offline" and back_["state"] == "online" and back_["uptime"] < 60)
r_.device_restart(demo_router.SW)
dark = net._refresh(rec, 0)["data"]; clock[0] += 60; lit = net._refresh(rec, 0)["data"]
sw_ = lambda d_: next(x for x in d_["devices"] if x["id"] == demo_router.SW)   # noqa: E731
check("the switch takes down everything it feeds, and all of it comes back at once", [x["state"] for x in dark["devices"]] == ["online", "offline", "offline", "offline"] and dark["clients"] == []
      and not any(p_["up"] or p_["watts"] for p_ in sw_(dark)["ports"]) and len(dark["known"]) == 11 and len(lit["clients"]) == 10 and all(c["uptime"] < 60 for c in lit["clients"])
      and sum(p_["up"] for p_ in sw_(lit)["ports"]) == 6 and len(r_.events(0.02, None, ("disconnected",))) == 10)
r_.device_restart(demo_router.AP1); clock[0] += 10; r_.device_restart(demo_router.SW); clock[0] += 20      # комутатор — поки точка ще не повернулась
mid_ = net._refresh(rec, 0)["data"]; early_ = r_.events(0.008, None, ("connected",)); clock[0] += 10; end_ = net._refresh(rec, 0)["data"]
check("a switch restarted while its access point is still down keeps the times in agreement", mid_["clients"] == [] and early_ == [] and len(end_["clients"]) == 10
      and {x["uptime"] for x in end_["devices"] if x["id"] != demo_router.GW} == {5} == {c["uptime"] for c in end_["clients"]})
clock[0] += 60; net.describe(); net.restart_device("demo", demo_router.AP2, "ui")
check("a restart from the window shows on the page at once", next(x for x in net.describe()["routers"][0]["devices"] if x["id"] == demo_router.AP2)["state"] == "offline")
clock[0] += 120
laptop = demo_router._mac(22)
r_.device_restart(demo_router.AP1); clock[0] += 5; r_.client_pin(laptop, demo_router.AP2); clock[0] += 5; r_.device_restart(demo_router.AP1)
check("a client moved away in the meantime is not pulled back into the restart", next(c for c in net._refresh(rec, 0)["data"]["clients"] if c["id"] == laptop)["uptime"] == 5)
clock[0] += 60; r_.client_pin(laptop, None)
r_.client_pin(laptop, demo_router.AP2)
check("a client pinned to an access point without its band moves to another band", next(c for c in net._refresh(rec, 0)["data"]["clients"] if c["id"] == laptop)["band"] == "5")
r_.radio_set(demo_router.AP2, "2.4", {"power_mode": "high"})
check("a new power mode changes the power too", next(x for x in net._refresh(rec, 0)["data"]["devices"] if x["id"] == demo_router.AP2)["radios"][0]["power"] == 20)
import http.client
def no_wire(*_a, **_k): raise AssertionError("the demo router went to the network")
keep_, http.client.HTTPConnection.connect = http.client.HTTPConnection.connect, no_wire
keep2_, http.client.HTTPSConnection.connect = http.client.HTTPSConnection.connect, no_wire
class Store:
    def set_password(self, *_a): pass
net2 = nw.Network(types.SimpleNamespace(config=types.SimpleNamespace(get=lambda k, d=None: [], set=lambda *_a: None), journal=fac.journal, run_engine_now=fac.run_engine_now), quiet,
                  state=state_dir / "n2.json", keyring_fn=Store, types={"demo": demo_router.DemoRouter})
try: made = net2.connect("demo", "https://192.168.1.1", "", "anything")
except Exception as e: made = {"error": repr(e)}
finally: http.client.HTTPConnection.connect, http.client.HTTPSConnection.connect = keep_, keep2_
check("connecting the demo router again reaches no real address", made.get("type") == "demo" and made.get("pin") == "ca")

# ---- демо нічого справжнього не чіпає ----
cfg = yaml.safe_load(demo.config_text(8797))
check("the demo core: its own port, loopback only, no agents, no MQTT, no notifications",
      cfg["http"] == {"enabled": True, "host": "127.0.0.1", "port": 8797} and cfg["agents"] == {"enabled": False, "host_port": 8799} and cfg["mqtt"]["enabled"] is False
      and cfg["engines"]["watchdog"]["notify"] is False)
os.environ.update(MOZOK_OWNER_KEY="k", MOZOK_SHELL_PID="1", CC_CORE_URL="x", HA_URL="http://real", HA_TOKEN="real", AIHOME_HA_CREDENTIALS="c")
try:
    os.environ["CLAUDE_CODE_TEST"] = "x"
    env = demo.child_env(pathlib.Path("D:/demo"), 8798)
    os.environ.pop("CLAUDE_CODE_TEST")
    check("the demo never sees the real Claude Code settings", pathlib.Path(env["CLAUDE_CONFIG_DIR"]) == pathlib.Path("D:/demo/no-claude") and "CLAUDE_CODE_TEST" not in env)
finally:
    for k in ("MOZOK_OWNER_KEY", "MOZOK_SHELL_PID", "CC_CORE_URL", "HA_URL", "HA_TOKEN", "AIHOME_HA_CREDENTIALS"): os.environ.pop(k, None)
check("the demo core's environment: its own data and home, nothing inherited from a real Mozok", env["MOZOK_DATA"] == str(pathlib.Path("D:/demo")) and env["HA_URL"] == "http://127.0.0.1:8798"
      and env["HA_TOKEN"] == demo_home.TOKEN and env["MOZOK_HOUSE"] == str(pathlib.Path("D:/demo/demo-house")) and not {"MOZOK_OWNER_KEY", "MOZOK_SHELL_PID", "CC_CORE_URL", "AIHOME_HA_CREDENTIALS"} & set(env))
code = ("import sys; sys.path[:0] = [r'%s', r'%s']; import demo; demo.memory_keyring(); import keyring; from aihome_cc import seal, telegram, network, home, assistant\n"
        "keyring.set_password('MozokDemoSelfTest', 'probe', 'v')\n"
        "import aihome_cc.voice, aihome_cc.speech\n"
        "kinds = {type(m._keyring()).__name__ if m is seal else type(m._keyring().get_keyring()).__name__ for m in (seal, telegram, network, home, assistant)}\n"
        "seal._keyring().set_password('MozokDemoSelfTest', 'seal', 'v')\n"
        "print(sorted(kinds), keyring.get_password('MozokDemoSelfTest', 'probe'), seal._keyring().get_password('MozokDemoSelfTest', 'seal'))") % (TOOLS, TOOLS.parent)
r = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, timeout=60)
check("inside the demo core every road to the password store ends in memory", r.stdout.strip() == "['Memory'] v v")
if sys.platform == "win32":
    from keyring.backends.Windows import WinVaultKeyring
    check("...and nothing of it reached the real Windows store", WinVaultKeyring().get_password("MozokDemoSelfTest", "probe") is None and WinVaultKeyring().get_password("MozokDemoSelfTest", "seal") is None)
    for name in ("probe", "seal"):                       # якби перенаправлення зламалось — не лишати слідів у справжньому сховищі
        try: WinVaultKeyring().delete_password("MozokDemoSelfTest", name)
        except Exception: pass
os.environ.pop("MOZOK_DEMO", None)
try:
    demo.run_core(); check("the core-in-demo entry refuses to run outside the demo launcher", False)
except SystemExit: check("the core-in-demo entry refuses to run outside the demo launcher", True)
import tempfile

# ---- з якою текою демо-ядро не запуститься ----
t0 = pathlib.Path(tempfile.mkdtemp(prefix="mozok-demo-test-"))
def folder(text, mark=True):
    d_ = pathlib.Path(tempfile.mkdtemp(dir=t0)); (d_ / "config.yaml").write_text(text, encoding="utf-8")
    if mark: (d_ / demo.MARK).write_text("x", encoding="utf-8")
    return d_
good = demo.config_text(8797)
check("a demo folder passes", demo.refusal(folder(good)) is None)
check("a relative path, a folder without the mark or without settings does not", demo.refusal(pathlib.Path("demo")) and demo.refusal(folder(good, mark=False)) and demo.refusal(pathlib.Path(tempfile.mkdtemp(dir=t0))))
check("the real Mozok's ports, agents left on, or the real terminal host port do not", all(demo.refusal(folder(x)) for x in (
    good.replace("port: 8797", "port: 8787"), good.replace("enabled: false\n  host_port", "enabled: true\n  host_port"), good.replace("host_port: 8799", "host_port: 8791"),
    good.replace("host: 127.0.0.1", "host: 0.0.0.0"), "", "http: [")))
for bad_port in (8787, 8786, 8789, 8791, 80):
    try: demo.start(bad_port, "en", pathlib.Path(tempfile.mkdtemp(dir=t0))); check(f"port {bad_port} is refused", False)
    except SystemExit as e: check(f"port {bad_port} is refused", "8787" in str(e))
mine = pathlib.Path(tempfile.mkdtemp(dir=t0)); (mine / "precious.txt").write_text("real data", encoding="utf-8")
try: demo.start(8797, "en", mine); check("a folder with someone's data is not taken for the demo", False)
except SystemExit as e: check("a folder with someone's data is not taken for the demo", "не порожня" in str(e) and not (mine / "config.yaml").exists())

# ---- справжнє демо-ядро від початку до кінця (вільні порти, одноразова тека) ----
from aihome_cc.adapters import http_api
check("without agents: every change in their sections and any MCP request is refused; reading lists is not",
      all(http_api.agent_path(p_, m_) for p_, m_ in (("/api/v1/chats", "POST"), ("/api/v1/chats/abc", "POST"), ("/api/v1/agents", "POST"), ("/api/v1/errands", "POST"),
                                                       ("/api/v1/updates/review", "POST"), ("/api/v1/mcp", "GET"), ("/api/v1/mcp/x/y", "POST"), ("/api/v1/voice/turn", "POST")))
      and not any(http_api.agent_path(p_, m_) for p_, m_ in (("/api/v1/chats", "GET"), ("/api/v1/agents", "GET"), ("/api/v1/updates", "POST"), ("/api/v1/chatsx", "POST"), ("/api/v1/backups", "POST"))))
import urllib.request, urllib.error
def free3():
    first = os.getpid() % 400                             # інша сесія може ганяти цей набір одночасно: у кожного процесу свої порти
    for base in (18100 + 3 * ((first + k) % 400) for k in range(400)):
        if not any(demo.busy(base + k) for k in range(3)): return base
port = free3()
os.chdir(t0)
proc, stop, data, token = demo.start(port, "en", "rel-demo", demo_seed.seed)        # відносна тека — як її вкаже людина
def api(method, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as f: return f.status, json.loads(f.read() or b"null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
try:
    check("a relative data folder is resolved once, by the launcher", data == (t0 / "rel-demo").resolve() and (data / "state" / "api_token").is_file() and not (data / "rel-demo").exists())
    st, homeinfo = api("GET", "/api/v1/home")
    check("the demo core sees the made-up home and says it has no agents", st == 200 and homeinfo["name"] == "Demo home" and homeinfo["features"]["agents"] is False)
    st, lan = api("GET", "/api/v1/network")
    check("the network page shows the made-up router, and no real kind of router can be connected", st == 200 and len(lan["routers"][0]["devices"]) == 4 and [x["id"] for x in lan["types"]] == ["demo"] and homeinfo["features"]["network"] is True)
    m_, c_ = api("GET", "/api/v1/data/model")[1], api("GET", "/api/v1/data/collector")[1]
    check("the data page has a model of the made-up home and a collector that is not a process", m_["available"] and pathlib.Path(m_["root"]).is_relative_to(data) and c_["enabled"] and not (data / "state" / "collector_proc.json").exists())
    a_, b_, c_ = api("GET", "/api/v1/home/login"), api("POST", "/api/v1/home/login", {"url": "http://127.0.0.1:1"}), api("POST", "/api/v1/home/login", {"cancel": True})
    check("browser sign-in route: state, a clear refusal where the address comes from the environment, cancel", a_ == (200, {"state": "none", "error": ""}) and b_[0] == 400 and "HA_URL" in b_[1]["error"] and c_ == a_)
    a_, b_ = api("POST", "/api/v1/profile/export", {"password": "short"}), api("POST", "/api/v1/profile/export", {"password": "a long password"})
    c_ = api("POST", "/api/v1/profile/import", {"data": b_[1].get("data"), "password": "a long password"})
    check("profile routes: a short password is refused, a file comes out, a set-up home takes none", a_[0] == 400 and b_[0] == 200 and b_[1]["name"].endswith(".mozok") and c_[0] == 400 and api("POST", "/api/v1/profile/x", {})[0] == 404)
    codes = [api("POST", "/api/v1/chats", {"create": {"title": "x"}}), api("POST", "/api/v1/updates/review", {"id": "update.zigbee2mqtt_update"}),
             api("GET", "/api/v1/mcp"), api("POST", "/api/v1/agents", {"open": {}}), api("POST", "/api/v1/errands", {"create": {}})]
    check("everything that would start Claude Code or the terminal host is refused", all(c == 403 and b.get("code") == "agents_off" for c, b in codes))
    check("...and nothing listens on the demo's terminal host port", not demo.busy(port + 2))
    codes = [api("POST", "/api/v1/setup", {"action": a_}) for a_ in http_api.AGENT_SETUP]
    check("wizard steps that would start an agent or write to its settings are refused too", all(c == 403 and b.get("code") == "agents_off" for c, b in codes))
    req_ = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chats", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
    try: urllib.request.urlopen(req_, timeout=10); bare = 0
    except urllib.error.HTTPError as e: bare = e.code
    check("without the token the answer is still 'unauthorized', not a hint about agents", bare == 401)
    engines_ = (data / "logs").glob("*.log")
    log_ = "".join(f_.read_text(encoding="utf-8", errors="replace") for f_ in engines_)
    check("the assistant engine is not started without agents", "'assistant'" not in log_ and "'jobs' стартував" in log_)
    st, upd = api("GET", "/api/v1/updates")
    check("updates come from the made-up home", st == 200 and sum(1 for x in upd["items"] if x["available"]) == 4)
    check("seeding through the core's own API works: two copies made in the demo folder", demo_seed.warm(port, token, data, "en") == [] and ((data / "demo-copies" / "mirror").is_dir())
          and any((data / "demo-copies" / "archives").glob("*.tar.gz")))
finally:
    stop()
    os.chdir(pathlib.Path(__file__).parent)
check("the demo core stops with the launcher", proc.poll() is not None and not demo.busy(port))

# ---- демо з вигаданим агентом (AH-284): розмови працюють, справжнього Claude Code ніхто не торкається ----
port = free3()
proc, stop, data, token = demo.start(port, "en", pathlib.Path(tempfile.mkdtemp(dir=t0)), demo_seed.seed, agent=True)
def until(cond, sec=30):
    end = time.time() + sec
    while time.time() < end:
        got = cond()
        if got: return got
        time.sleep(0.3)
    return None
try:
    st, homeinfo = api("GET", "/api/v1/home")
    if "features" not in (homeinfo or {}): print("відповідь ядра:", st, str(homeinfo)[:300])
    check("with the stand-in agent the window shows the agents page", st == 200 and homeinfo["features"]["agents"] is True and homeinfo["features"]["demo"] is True)
    codes = [api("GET", "/api/v1/mcp"), api("POST", "/api/v1/agents", {"open": {}}), api("POST", "/api/v1/updates/review", {"id": "x"})] + [api("POST", "/api/v1/setup", {"action": a_}) for a_ in http_api.AGENT_SETUP]
    check("...but terminals, MCP servers and the wizard's agent steps stay closed", all(c == 403 and b.get("code") == "agents_off" for c, b in codes) and not demo.busy(port + 2))
    st, su = api("GET", "/api/v1/setup")
    steps = {x["id"]: x["state"] for x in su["steps"]}
    check("the wizard sees a made-up computer, not this one", steps["agent"] == "done" and steps["vm"] == "na" and steps["autostart"] == ("todo" if os.name == "nt" else "na") and su["preflight"]["state"] == "ok"
          and next(x for x in su["preflight"]["items"] if x["id"] == "disk")["detail"].count("212") == 1)
    st, su = api("POST", "/api/v1/setup", {"action": "autostart"})
    check("...and 'start with Windows' only pretends", os.name != "nt" and st in (400, 409) or st == 200 and next(x for x in su["steps"] if x["id"] == "autostart")["state"] == "done")
    check("three conversations are seeded", demo_seed.chats(port, token, data, "en") == [])
    listed = lambda: {c["title"]: c for c in api("GET", "/api/v1/chats")[1]["chats"]}
    check("their folder is the made-up one", api("GET", "/api/v1/chats")[1]["default_cwd"] == str(data / "demo-home-files"))
    check("one ends its turn, two wait for the person", until(lambda: (lambda c: not c["Boiler pressure"]["busy"] and c["Evening lights"]["waiting"] == 1 and c["Night heating"]["waiting"] == 1)(listed())))
    cid = listed()["Evening lights"]["id"]
    view = lambda: api("GET", f"/api/v1/chats/{cid}?after=0")[1]
    before = (data / "demo-home-files" / "automations.yaml").read_bytes()
    st, _ = api("POST", f"/api/v1/chats/{cid}", {"answer": {"req": view()["pending"][0], "allow": True}})
    check("the permission reaches the stand-in agent and it finishes", st == 200 and until(lambda: view()["events"][-1]["kind"] == "result") and "Done" in [e for e in view()["events"] if e["kind"] == "text"][-1]["text"])
    check("...without touching the file: the edit exists only in the feed", (data / "demo-home-files" / "automations.yaml").read_bytes() == before)
    hid = listed()["Night heating"]["id"]
    api("POST", f"/api/v1/chats/{hid}", {"interrupt": True})
    check("a turn can be stopped", until(lambda: not listed()["Night heating"]["busy"], 12))
finally:
    stop()
import shutil
shutil.rmtree(t0, ignore_errors=True)

d = pathlib.Path(tempfile.mkdtemp(prefix="mozok-demo-test-"))
demo_seed.seed(d, "en")
rows = json.loads((d / "state" / "health_history.json").read_text(encoding="utf-8"))
check("the seed leaves made-up home files and a day of history", (d / "demo-home-files" / "automations.yaml").is_file() and rows[0][0] < time.time() - 80000 and {r[1] for r in rows} == {"ok", "warn"})
import shutil; shutil.rmtree(d, ignore_errors=True)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
