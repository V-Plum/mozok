"""Демо-режим (AH-271): заступник Home Assistant відповідає так, як ядро читає справжній; демо нічого справжнього не чіпає."""
import asyncio, json, os, pathlib, socket, subprocess, sys, threading, time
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
    home.down_until = time.time() + 30
    try: hm.request(url, demo_home.TOKEN, "GET", "/api/"); check("while 'restarting' the home does not answer", False)
    except Exception: check("while 'restarting' the home does not answer", True)
    home.down_until = 0
finally:
    server.should_exit = True

# ---- демо нічого справжнього не чіпає ----
cfg = yaml.safe_load(demo.config_text(8797))
check("the demo core: its own port, loopback only, no agents, no MQTT, no collector, no notifications",
      cfg["http"] == {"enabled": True, "host": "127.0.0.1", "port": 8797} and cfg["agents"]["enabled"] is False and cfg["mqtt"]["enabled"] is False
      and cfg["engines"]["collector"]["enabled"] is False and cfg["engines"]["watchdog"]["notify"] is False)
os.environ.update(MOZOK_OWNER_KEY="k", MOZOK_SHELL_PID="1", CC_CORE_URL="x", HA_URL="http://real", HA_TOKEN="real", AIHOME_HA_CREDENTIALS="c")
try:
    env = demo.child_env(pathlib.Path("D:/demo"), 8798)
finally:
    for k in ("MOZOK_OWNER_KEY", "MOZOK_SHELL_PID", "CC_CORE_URL", "HA_URL", "HA_TOKEN", "AIHOME_HA_CREDENTIALS"): os.environ.pop(k, None)
check("the demo core's environment: its own data and home, nothing inherited from a real Mozok", env["MOZOK_DATA"] == str(pathlib.Path("D:/demo")) and env["HA_URL"] == "http://127.0.0.1:8798"
      and env["HA_TOKEN"] == demo_home.TOKEN and env["MOZOK_HOUSE"] == "" and not {"MOZOK_OWNER_KEY", "MOZOK_SHELL_PID", "CC_CORE_URL", "AIHOME_HA_CREDENTIALS"} & set(env))
code = ("import sys; sys.path[:0] = [r'%s', r'%s']; import demo; demo.memory_keyring(); import keyring; from aihome_cc import seal, telegram, network, home, assistant\n"
        "keyring.set_password('MozokDemoSelfTest', 'probe', 'v')\n"
        "kinds = {type(m._keyring()).__name__ if m is seal else type(m._keyring().get_keyring()).__name__ for m in (seal, telegram, network, home, assistant)}\n"
        "seal._keyring().set_password('MozokDemoSelfTest', 'seal', 'v')\n"
        "print(sorted(kinds), keyring.get_password('MozokDemoSelfTest', 'probe'), seal._keyring().get_password('MozokDemoSelfTest', 'seal'))") % (TOOLS, TOOLS.parent)
r = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, timeout=60)
check("inside the demo core every road to the password store ends in memory", r.stdout.strip() == "['Memory'] v v")
if sys.platform == "win32":
    from keyring.backends.Windows import WinVaultKeyring
    check("...and nothing of it reached the real Windows store", WinVaultKeyring().get_password("MozokDemoSelfTest", "probe") is None and WinVaultKeyring().get_password("MozokDemoSelfTest", "seal") is None)
try:
    demo.run_core(); check("the core-in-demo entry refuses to run outside the demo launcher", False)
except SystemExit: check("the core-in-demo entry refuses to run outside the demo launcher", True)
import tempfile
d = pathlib.Path(tempfile.mkdtemp(prefix="mozok-demo-test-"))
demo_seed.seed(d, "en")
rows = json.loads((d / "state" / "health_history.json").read_text(encoding="utf-8"))
check("the seed leaves made-up home files and a day of history", (d / "demo-home-files" / "automations.yaml").is_file() and rows[0][0] < time.time() - 80000 and {r[1] for r in rows} == {"ok", "warn"})
import shutil; shutil.rmtree(d, ignore_errors=True)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
