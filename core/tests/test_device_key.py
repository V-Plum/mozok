"""Ключ пристрою з двох половин (AH-317): cookie сама не діє, бо її дістає кожен порт того самого комп'ютера."""
import logging, pathlib, tempfile, time
import _env  # noqa: F401
from aihome_cc import ha_link, i18n, seal as sl, web_access as wa
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1; print("  ok ", name)
    else: fail += 1; print("FAIL", name, extra)

tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
class J:
    def __init__(s): s.rows = []
    def add(s, *a, **k): s.rows.append(a)
    def tail(s, n): return []
class Ring:
    def __init__(s): s.d = {}
    def get_password(s, a, b): return s.d.get((a, b))
    def set_password(s, a, b, v): s.d[(a, b)] = v
    def delete_password(s, a, b): s.d.pop((a, b), None)
class F: pass
http_api.state_mod.build = lambda f: {"state": "ok", "problems": 0, "mute": {"active": False}, "at": 1}
ha_link.summary = lambda *a: {"type": "state"}

def install(name, need):
    f = F(); f.journal = J(); f.network = f.telegram = f.jobs = f.actions = f.ops = f.agents = f.chats = None
    ring = Ring()
    def web(): return wa.WebAccess(log, tmp / f"{name}s.json", tmp / f"{name}ss.json", seal=sl.Seal(None, lambda: ring, "T", home=name), need_key=need)
    f.lifecycle = None; f.web = web(); f.web.configure(True)
    app = http_api.build_app(f, "SHELL" * 8, lan=True)
    def client(scheme="https"): return TestClient(app, base_url=f"{scheme}://192.168.1.10:8788", client=("192.168.1.5", 5000))
    return f, web, client

def pair(f, c, **body): return c.post("/api/v1/web/pair", json={"code": f.web.new_code("full")["code"], "name": "Tab", **body})
H = "X-Mozok-Device"

# ---- Windows: нові пристрої отримують другу половину, давні живуть далі ----
f, web, client = install("w", False)
c = client(); r = pair(f, c, device_key=True); key = r.json().get("device_key", "")
cookie = c.cookies.get("__Host-mozok_session")
check("a page that asks gets a second half, and the cookie does not hold it", r.status_code == 200 and len(key) > 30 and key not in r.headers["set-cookie"] and cookie not in r.text)
check("the cookie alone opens nothing", c.get("/api/v1/web/me").status_code == 401 and c.get("/api/v1/state").status_code == 401 and c.get("/api/v1/ha/info").status_code == 401)
check("a wrong second half opens nothing", c.get("/api/v1/state", headers={H: key[:-1] + "!"}).status_code == 401 and c.get("/api/v1/state", headers={H: ""}).status_code == 401)
check("the second half alone opens nothing", client().get("/api/v1/state", headers={H: key}).status_code == 401)
check("both open", c.get("/api/v1/web/me", headers={H: key}).status_code == 200 and c.get("/api/v1/state", headers={H: key}).status_code == 200)
def channel(c, path="/api/v1/events", **k):
    try:
        with c.websocket_connect("wss://192.168.1.10:8788" + path, **k) as ws: return ws.accepted_subprotocol, ws.receive_json()["type"]
    except WebSocketDisconnect as e: return e.code
check("the live channel: the cookie alone is refused", channel(c) == 4401 and channel(c, subprotocols=["mozok", "nope"]) == 4401 and channel(c, subprotocols=[key]) == 4401)
check("the live channel: the key is among the protocols, only the name comes back", channel(c, subprotocols=["mozok", key]) == ("mozok", "me"), channel(c, subprotocols=["mozok", key]))
check("the channel of Home Assistant: a header", channel(c, "/api/v1/ha/events", headers={H: key})[1] == "state" and channel(c, "/api/v1/ha/events") == 4401)
check("the terminal: the cookie alone is refused, with the key the device is known", channel(c, "/api/v1/agents/x1/io") == 4401 and channel(c, "/api/v1/agents/x1/io", subprotocols=["mozok", key]) == 4404)
check("neither half is on disk or in what the window sees", all(x not in t for x in (key, cookie) for t in ((tmp / "wss.json").read_text(encoding="utf-8"), str(f.web.describe()))))
f.web = again = web()
check("a restart keeps the device, the file is not «changed outside Mozok»", again.auth(wa.joined(cookie, key)) and again.auth(cookie) is None and not again.changed)
f, web, client = install("w2", False)
c = client(); r = pair(f, c)
check("one that does not ask is paired as before", r.status_code == 200 and "device_key" not in r.json() and c.get("/api/v1/web/me").status_code == 200)
check("…even if its page still keeps an older second half", c.get("/api/v1/web/me", headers={H: "older"}).status_code == 200 and channel(c, subprotocols=["mozok", "older"]) == ("mozok", "me"))
c = client("http"); r = pair(f, c, device_key=True)
check("without encryption no second half: the storage of an http page does not move to https", r.status_code == 200 and "device_key" not in r.json() and c.get("/api/v1/web/me").status_code == 200)
c = client(); r = pair(f, c, device_key=True); H1 = {H: r.json()["device_key"]}; n = len(f.web.describe()["sessions"])
check("leaving with the cookie alone removes nobody", c.post("/api/v1/web/logout", headers={"Cookie": c.cookies and f"__Host-mozok_session={c.cookies.get('__Host-mozok_session')}"}).status_code == 200 and len(f.web.describe()["sessions"]) == n)

# ---- втрачене сховище лишає сеанс-привид: місць від цього не меншає ----
f, web, client = install("w3", False); clock = [time.time()]; f.web._now = lambda: clock[0]
keys = [pair(f, client(), device_key=True).status_code for _ in range(wa.MAX_SESSIONS)]; first = f.web._sessions[0]; first["name"] = "Ghost"; first["seen"] -= 10
check("the limit holds while every device was here this week", set(keys) == {200} and pair(f, client(), device_key=True).status_code == 403 and any(s["name"] == "Ghost" for s in f.web.describe()["sessions"]))
first["seen"] -= 8 * 86400
r = pair(f, client(), device_key=True)
check("a device not seen for a week gives its place, and the journal says so", r.status_code == 200 and len(f.web._sessions) == wa.MAX_SESSIONS and not any(s["name"] == "Ghost" for s in f.web._sessions) and any("Ghost" in str(x) for x in f.journal.rows))

# ---- Linux: без другої половини нікого ----
f, web, client = install("l", True)
c = client(); code = f.web.new_code("full")["code"]
r = c.post("/api/v1/web/pair", json={"code": code, "name": "Old"}, headers={"accept-language": "en"})
check("Linux: a client of the old kind is told to update", r.status_code == 403 and "second key" in r.json()["error"] and not f.web.describe()["sessions"], r.text)
r = c.post("/api/v1/web/pair", json={"code": code, "name": "New", "device_key": True}); key = r.json().get("device_key", "")
check("…and its code still works for an updated one", r.status_code == 200 and c.get("/api/v1/state", headers={H: key}).status_code == 200 and c.get("/api/v1/state").status_code == 401)
check("Linux: leaving removes the device", c.post("/api/v1/web/logout", headers={H: key}).status_code == 200 and not f.web.describe()["sessions"])
c = client("http"); r = pair(f, c, device_key=True)
check("Linux: without encryption the second half is still required", r.status_code == 200 and c.get("/api/v1/state").status_code == 401 and c.get("/api/v1/state", headers={H: r.json()["device_key"]}).status_code == 200)
f, web, client = install("l2", False); c = client(); pair(f, c); f.web.need_key = True
check("Linux: a session of one half, wherever it came from, opens nothing", c.get("/api/v1/state").status_code == 401 and c.get("/api/v1/state", headers={H: "x"}).status_code == 401)
check("the refusal is translated", i18n.tr(wa.OLD_CLIENT, "en") != wa.OLD_CLIENT)

print("RESULT", ok, "ok,", fail, "failed"); raise SystemExit(1 if fail else 0)
