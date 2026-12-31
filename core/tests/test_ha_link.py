"""Місток для Home Assistant (AH-186): підсумок за рівнем пристрою, прощання, оголошення в мережі. Справжнього mDNS немає."""
import logging, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import ha_link as hl, state as state_mod, web_access as wa
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp()); log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
web = wa.WebAccess(log, tmp / "s.json", tmp / "ss.json"); web.configure(True)
def pair(level): return web.pair(web.new_code(level)["code"], "Home Assistant", "192.168.1.5")
STATE = {"state": "warn", "problems": 3, "mute": {"active": False, "until": None}, "approvals": [], "badges": {},
         "groups": [{"id": "ha", "title": "HA", "items": [{"id": "a", "title": "Копія стара", "state": "warn"}, {"id": "b", "title": "ok", "state": "ok"}, {"id": "c", "title": "x", "state": "crit", "paused": True}]},
                    {"id": "jobs", "title": "J", "items": [{"id": "errand:1", "title": "Доручення «Таємне» не запустилось", "detail": "s", "state": "warn"}]}],
         "inbox": [{"id": "approval:1", "kind": "approval"}, {"id": "ask:1", "kind": "ask"}, {"id": "done:1", "kind": "done"}]}
state_mod.build = lambda f: STATE
life = types.SimpleNamespace(closing=None)
facade = types.SimpleNamespace(web=web, lifecycle=life, agents_on=True, journal=types.SimpleNamespace(add=lambda *a, **k: None), config=types.SimpleNamespace(get=lambda k, d=None: {"mqtt.enabled": True}.get(k, d)))
hl.TICK = hl.STATE_SEC = 0.02
app = TestClient(http_api.build_app(facade, "x" * 40, lan=True), base_url="https://192.168.1.2:8788", client=("192.168.1.5", 5000))
def H(tok): return {"Cookie": f"{http_api.COOKIE_TLS}={tok}"}
def closed(ws):
    try:
        while True: ws.receive_json()
    except WebSocketDisconnect as e: return e.code

v, vs = pair("view"); f, _ = pair("full")
s = hl.summary(facade, "full"); check("the summary counts what is wrong now", s["problems"] == 2 and s["waiting"] == 2 and s["mqtt"] is True and s["titles"][0] == "Копія стара")
s = hl.summary(facade, "view"); check("a view-only device sees no conversations and no errand names", s["waiting"] == 1 and "Таємне" not in str(s))
check("info needs pairing", app.get("/api/v1/ha/info").status_code == 401)
i = app.get("/api/v1/ha/info", headers=H(v)).json(); check("info", i["level"] == "view" and i["api"] == 1 and i["id"] == hl.install_id() and len(i["id"]) == 16 and i["mqtt"] is True)
check("the id is stable and differs between installs", hl.install_id("A") == hl.install_id("a") != hl.install_id("b"))
try:
    with app.websocket_connect("wss://192.168.1.2:8788/api/v1/ha/events"): stranger = True
except WebSocketDisconnect: stranger = False
check("the channel needs pairing", not stranger)
with app.websocket_connect("wss://192.168.1.2:8788/api/v1/ha/events", headers=H(v)) as ws:
    first = ws.receive_json(); STATE["mute"] = {"active": True, "until": 0}; second = ws.receive_json()
    check("state at once, then on change", first["type"] == "state" and first["level"] == "view" and second["mute"]["active"] is True)
    web.revoke(vs["id"]); check("revoked: closed with its own code", closed(ws) == 4401)
for how in ("stopped", "restarting"):
    life.closing = None
    with app.websocket_connect("wss://192.168.1.2:8788/api/v1/ha/events", headers=H(f)) as ws:
        ws.receive_json(); life.closing = how; bye = ws.receive_json()
        check(f"goodbye: {how}", bye == {"type": "bye", "state": how} and closed(ws) == 1001)
life.closing = None

# ---- оголошення ----
class Z:
    live = []
    def __init__(s): s.info = None
    def register_service(s, info): s.info = info; Z.live.append(s)
    def close(s): Z.live.remove(s) if s in Z.live else None
ips = ["192.168.1.2"]; tls = types.SimpleNamespace(context=None)
w = types.SimpleNamespace(tls=tls, listening=True, port=8788); a = hl.Advert(w, log, lambda: list(ips), Z)
a.tick(); check("not encrypted: not announced", not Z.live)
tls.context = object(); a.tick(); a.tick()
check("announced once, with the id and the port", len(Z.live) == 1 and Z.live[0].info.port == 8788 and Z.live[0].info.properties[b"id"].decode() == hl.install_id() and Z.live[0].info.parsed_addresses() == ips)
ips[:] = ["192.168.1.9"]; a.tick(); check("a new address: announced again", len(Z.live) == 1 and Z.live[0].info.parsed_addresses() == ips)
w.listening = False; a.tick(); check("access off: withdrawn", not Z.live)
def broken(): raise OSError("no network")
b = hl.Advert(w, log, lambda: list(ips), broken); w.listening = True; b.tick(); b.tick(); check("mDNS that does not work breaks nothing", b._shown is None)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
