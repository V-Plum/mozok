"""Тести доступу з мережі: реєстр сеансів і мережевий застосунок (на заглушках, без ядра)."""
import sys, pathlib, tempfile, logging, json
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import web_access as wa
from aihome_cc.web_access import WebAccess, WebAccessError, is_private
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
now = [1000.0]
log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
def mk(): return WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: now[0])
w = mk()
check("off by default", not w.enabled and w.port == 8788)
for ip, exp in (("192.168.1.7", True), ("10.0.0.1", True), ("172.16.3.3", True), ("127.0.0.1", True),
                ("8.8.8.8", False), ("93.184.216.34", False), ("::ffff:192.168.1.2", True), ("fd00::1", True),
                ("2001:4860::1", False), ("abc", False)):
    check("private " + ip, is_private(ip) is exp)
try: w.new_code(); check("code when off", False)
except WebAccessError: check("code when off", True)
for bad in (80, 8787, 70000, "x", True):
    try: w.configure(port=bad); check(f"bad port {bad}", False)
    except WebAccessError: check(f"bad port {bad}", True)
w.configure(enabled=True, port=8790)
check("persist", mk().enabled and mk().port == 8790)
c = w.new_code()["code"]
check("code 6 digits", len(c) == 6 and c.isdigit())
try: w.pair("000000" if c != "000000" else "111111", "x", "192.168.1.5"); check("wrong code", False)
except WebAccessError: check("wrong code", True)
tok, s = w.pair(c, "  Телефон   власника ", "192.168.1.5", "UA")
check("pair", s["name"] == "Телефон власника" and s["can_act"] is True and len(tok) > 30)
check("token not on disk", tok not in (tmp / "ss.json").read_text(encoding="utf-8"))
try: w.pair(c, "y", "192.168.1.6"); check("code single use", False)
except WebAccessError: check("code single use", True)
check("auth", w.auth(tok)["id"] == s["id"] and w.auth("nope") is None and w.auth("") is None)
check("survives restart", mk().auth(tok) is not None)
# код згорає після 5 хибних
c2 = w.new_code()["code"]; wrong = "000000" if c2 != "000000" else "111111"
for i in range(5):
    try: w.pair(wrong, "z", "192.168.1.9")
    except WebAccessError: pass
try: w.pair(c2, "z", "192.168.1.10"); check("code burned", False)
except WebAccessError: check("code burned", True)
# блокування адреси
w2 = mk()
for i in range(8):
    try: w2.pair("1", "z", "192.168.1.77")
    except WebAccessError: pass
c3 = w2.new_code()["code"]
try: w2.pair(c3, "z", "192.168.1.77"); check("ip blocked", False)
except WebAccessError as e: check("ip blocked", "Забагато" in str(e))
now[0] += 601
c3 = w2.new_code()["code"]; t3, s3 = w2.pair(c3, "z", "192.168.1.77"); check("ip unblocked later", bool(t3))
# строк коду
c4 = w2.new_code()["code"]; now[0] += 301
try: w2.pair(c4, "q", "192.168.1.8"); check("code expired", False)
except WebAccessError: check("code expired", True)
w = mk()
check("can_act", w.set_can_act(s["id"], True) == "Телефон власника" and w.auth(tok)["can_act"] is True)
check("disabled → no auth", (w.configure(enabled=False), w.auth(tok))[1] is None)
w.configure(enabled=True)
check("describe hides hash", "hash" not in json.dumps(w.describe()) and len(w.describe()["sessions"]) == 2)
w.revoke(s3["id"]); check("revoke", w.auth(t3) is None and w.auth(tok) is not None)
now[0] += 91 * 86400
check("idle expiry", w.auth(tok) is None)
now[0] -= 91 * 86400

# ---- мережевий застосунок ----
class J:
    def __init__(s): s.rows = []
    def add(s, *a, **k): s.rows.append(a)
    def tail(s, n): return []
class Acts:
    def list(s): return [{"id": "a.safe", "risk": "safe"}, {"id": "a.danger", "risk": "dangerous"}]
    def run(s, aid, actor, params, confirmed):
        if aid != "a.safe" and not confirmed:      # як справжній реєстр: усе, крім безпечного, — лише з підтвердженням
            raise PermissionError("потрібне підтвердження")
        return {"ok": True, "result": "зроблено", "actor": actor}
class Jobs:
    def list(s): return [{"id": "j1", "title": "J", "risk": "safe"}, {"id": "boom", "title": "B", "risk": "dangerous"}]
    def run_now(s, j): return "ok"
    def set_paused(s, j, p): pass
    def log_tail(s, j, n): return "log"
class Tg:
    def describe(s): return {"secret_tail": "…abcd"}
class F: pass
class Ops:
    """План каже, як питати людину (ask); що саме запущено — у started."""
    started = []
    def plan_update(self, eid):
        return {"op": "update", "kind": "core" if eid == "update.core" else "software", "risk": "dangerous" if eid == "update.core" else "confirm",
                "ask": "click", "title": "Оновити", "target": eid, "name": eid}
    def plan_restart(self, kind, target=""):
        if kind == "legacy":                # план без поля ask: небезпечний — лише з назвою
            return {"op": "restart", "kind": "host", "risk": "dangerous", "title": "x", "target": "стара ціль", "name": "x"}
        ask = {"addon": "none", "entry": "none", "core": "click", "host": "type", "pc": "type"}[kind]
        name = {"host": "хост Home Assistant", "pc": "цей комп'ютер"}.get(kind, target or kind)
        return {"op": "restart", "kind": kind, "risk": "dangerous" if ask == "type" else "confirm", "ask": ask, "title": "Перезапустити", "target": name, "name": name}
    def start(self, plan, by): self.started.append((plan["kind"], plan["target"], by))
    def describe(self): return {"current": None, "runs": []}
class Net:
    """Мережа: що саме просили позначити — у marks."""
    marks = []
    def ignore(self, client, on, comment, actor):
        from aihome_cc.network import NetError
        if client == "nobody": raise NetError("Такого пристрою в мережі не знайдено.")
        self.marks.append((client, on, comment, actor)); return {"id": client, "name": "Телевізор", "comment": comment}
    def describe(self): return {"routers": [], "trouble": [], "ignored": [{"id": m[0]} for m in self.marks if m[1]]}
f = F(); f.web = w; f.journal = J(); f.actions = Acts(); f.jobs = Jobs(); f.telegram = Tg(); f.ops = Ops(); f.network = Net()
f.set_mute = lambda m: None; f.telemetry = lambda: {}
http_api.state_mod.build = lambda fac: {"state": "ok", "problems": 0, "mute": {"active": False}, "at": 1}
static = tmp / "web"; static.mkdir(); (static / "index.html").write_text("<html>mozok</html>", encoding="utf-8")
app = http_api.build_app(f, "SHELLTOKEN" * 4, lan=True, static_dir=static)
def cl(ip="192.168.1.50", host="192.168.1.2:8790"):
    return TestClient(app, base_url="http://" + host, client=(ip, 5555))
c = cl()
check("static index", c.get("/").status_code == 200 and "mozok" in c.get("/").text)
check("sec headers", c.get("/").headers.get("x-frame-options") == "DENY")
check("public ip refused", cl(ip="8.8.8.8").get("/").status_code == 403)
check("foreign host refused", cl(host="evil.example.com").get("/").status_code == 403)
check("hostname ok", cl(host=__import__("socket").gethostname() + ":8790").get("/").status_code == 200)
check("unauth state 401", c.get("/api/v1/state").status_code == 401)
check("shell token useless", c.get("/api/v1/state", headers={"Authorization": "Bearer " + "SHELLTOKEN" * 4}).status_code == 401)
check("no v0", c.get("/telemetry").status_code == 404 and c.get("/status").status_code == 404)
check("me 401", c.get("/api/v1/web/me").status_code == 401)
r = c.post("/api/v1/web/pair", json={"code": "999999", "name": "x"})
check("pair wrong 403", r.status_code == 403 and "Код" in r.json()["error"])
check("pair wrong EN", "code" in c.post("/api/v1/web/pair", json={"code": "9"}, headers={"Accept-Language": "en"}).json()["error"])
code = w.new_code()["code"]
r = c.post("/api/v1/web/pair", json={"code": code, "name": "Планшет"}, headers={"Origin": "http://evil.example.com"})
check("cross-origin POST refused", r.status_code == 403)
r = c.post("/api/v1/web/pair", json={"code": code, "name": "Планшет"}, headers={"Origin": "http://192.168.1.2:8790"})
ck = r.headers.get("set-cookie", "")
check("pair ok + cookie flags", r.status_code == 200 and "HttpOnly" in ck and "samesite=strict" in ck.lower() and "token" not in r.text)
check("me", c.get("/api/v1/web/me").json()["name"] == "Планшет")
check("read ok", c.get("/api/v1/state").status_code == 200 and c.get("/api/v1/jobs").status_code == 200)
sid = [x for x in w.describe()["sessions"] if x["name"] == "Планшет"][0]["id"]
check("paired device acts by default", w.describe()["sessions"][0]["can_act"] is True)
w.set_can_act(sid, False)                      # власник перевів пристрій у «лише перегляд»
r = c.post("/api/v1/actions/a.safe/run", json={})
check("view only blocks action", r.status_code == 403 and r.json()["code"] == "view_only")
check("view only blocks mute", c.post("/api/v1/notifications/mute", json={"minutes": 5}).status_code == 403)
check("view only blocks job", c.post("/api/v1/jobs/j1", json={"run": True}).status_code == 403)
check("telegram local only", c.get("/api/v1/notifications/telegram").json().get("code") == "local_only")
check("web mgmt local only", c.get("/api/v1/web").status_code == 403 and c.post("/api/v1/web/code").status_code == 403
      and c.post("/api/v1/web", json={"enabled": True}).status_code == 403)
sid = [x for x in w.describe()["sessions"] if x["name"] == "Планшет"][0]["id"]
check("cannot self-promote", c.post(f"/api/v1/web/sessions/{sid}", json={"can_act": True}).status_code == 403)
w.set_can_act(sid, True)
r = c.post("/api/v1/actions/a.safe/run", json={})
check("act allowed + actor", r.status_code == 200 and r.json()["actor"] == "web:Планшет")
# AH-242: під'єднаний пристрій із правом дій запускає те саме, що й вікно; підтвердження — за планом
check("a dangerous action still needs confirmation, but is no longer refused to a paired device",
      c.post("/api/v1/actions/a.danger/run", json={}).status_code == 409)
check("a dangerous action runs only with the target name in the request — a bare confirmed flag is not enough",
      c.post("/api/v1/actions/a.danger/run", json={"confirmed": True}).status_code == 409
      and c.post("/api/v1/actions/a.danger/run", json={"confirmed": True, "confirm": "не те"}).status_code == 409
      and c.post("/api/v1/actions/a.danger/run", json={"confirmed": 1, "confirm": "a.danger"}).status_code == 409)
rd = c.post("/api/v1/actions/a.danger/run", json={"confirmed": True, "confirm": "a.danger"})
check("with the name it runs for a paired device", rd.status_code == 200 and rd.json().get("ok") is True and rd.json()["actor"] == "web:Планшет")
rj = c.post("/api/v1/jobs/boom", json={"paused": True})
check("a dangerous job can be paused from a paired device", rj.status_code == 200 and rj.json().get("code") is None)
check("a job that asks for confirmation takes only a real true", c.post("/api/v1/jobs/boom", json={"run": True, "confirmed": "no"}).status_code == 409)
op = lambda body: c.post("/api/v1/ops", json=body)
check("a fix (add-on restart, integration reload) starts at once, no confirmation",
      op({"restart": "addon", "target": "z2m", "start": True}).status_code == 200 and op({"restart": "entry", "target": "mqtt", "start": True}).status_code == 200
      and [x[:2] for x in Ops.started] == [("addon", "z2m"), ("entry", "mqtt")] and Ops.started[0][2] == "web:Планшет")
n_ops = len(Ops.started)
r0 = op({"restart": "addon", "target": "z2m"})
check("without an explicit start a fix request only returns the plan (an old page starts nothing by accident)", r0.status_code == 409 and r0.json()["plan"]["ask"] == "none"
      and op({"restart": "addon", "target": "z2m", "start": "yes"}).status_code == 409 and len(Ops.started) == n_ops)
r1 = op({"update": "update.core"})
check("a Core update from a paired device asks once and then starts", r1.status_code == 409 and r1.json()["plan"]["ask"] == "click" and len(Ops.started) == n_ops
      and op({"update": "update.core", "confirmed": "yes"}).status_code == 409
      and op({"update": "update.core", "confirmed": True}).status_code == 200 and Ops.started[-1][0] == "core")
check("a Core restart asks once", op({"restart": "core"}).status_code == 409 and op({"restart": "core", "confirmed": True}).status_code == 200)
n_ops = len(Ops.started)
check("a host reboot needs the typed name, a click is not enough", op({"restart": "host", "confirmed": True}).status_code == 409
      and op({"restart": "host", "confirm": "щось"}).status_code == 409 and len(Ops.started) == n_ops
      and op({"restart": "host", "confirm": "хост Home Assistant"}).status_code == 200)
r2 = op({"restart": "pc", "confirmed": True})
check("for a paired device the server is not «this computer»", r2.status_code == 409 and r2.json()["plan"]["target"] == "комп'ютер із Mozok"
      and op({"restart": "pc", "confirm": "цей комп'ютер"}).status_code == 409
      and op({"restart": "pc", "confirm": "комп'ютер із Mozok"}).status_code == 200 and Ops.started[-1][:2] == ("pc", "комп'ютер із Mozok"))
n_ops = len(Ops.started)
check("a dangerous plan without the ask field never runs on a click", op({"restart": "legacy", "confirmed": True}).status_code == 409 and len(Ops.started) == n_ops)
# AH-245: «обриви цього пристрою — не проблема» з поясненням
ri = c.post("/api/v1/network/ignore", json={"client": "aa:bb", "comment": "телевізор просто вимикають"})
check("a paired device can mark a dropping device as not a problem, with a comment", ri.status_code == 200 and ri.json()["ignored"] == [{"id": "aa:bb"}]
      and Net.marks[-1] == ("aa:bb", True, "телевізор просто вимикають", "web:Планшет"))
check("the journal keeps who marked it; the person's text stays out of the translated journal", any(row[0] == "web:Планшет" and row[1] == "network.ignore" and "Телевізор" in row[3] and "вимикають" not in row[3] for row in f.journal.rows))
n_marks = len(Net.marks)
check("ignore must be a real boolean and the comment a string — nothing is marked otherwise", all(c.post("/api/v1/network/ignore", json=j).status_code == 400 for j in
      ({"client": "aa:bb", "ignore": "false"}, {"client": "aa:bb", "ignore": 0}, {"client": "aa:bb", "ignore": None}, {"client": "aa:bb", "comment": {"a": 1}})) and len(Net.marks) == n_marks)
check("bringing it back is the same route with ignore false", c.post("/api/v1/network/ignore", json={"client": "aa:bb", "ignore": False}).status_code == 200 and Net.marks[-1][1] is False
      and any("знову під наглядом" in row[3] for row in f.journal.rows))
check("an unknown device is a plain refusal, not a crash", c.post("/api/v1/network/ignore", json={"client": "nobody"}).status_code == 400)
n_marks = len(Net.marks)
w.set_can_act(sid, False)
check("a view-only device starts nothing", op({"restart": "addon", "target": "z2m", "start": True}).status_code == 403 and op({"update": "update.core", "confirmed": True}).status_code == 403
      and len(Ops.started) == n_ops)
check("a view-only device marks nothing", c.post("/api/v1/network/ignore", json={"client": "aa:bb"}).status_code == 403 and len(Net.marks) == n_marks)
w.set_can_act(sid, True)
check("job run ok", c.post("/api/v1/jobs/j1", json={"run": True}).json().get("ok") is True)
check("journal actor", any(row[0] == "web:Планшет" for row in f.journal.rows))
with c.websocket_connect("ws://192.168.1.2:8790/api/v1/events") as ws:
    check("ws state", ws.receive_json()["type"] == "state")
try:
    with cl().websocket_connect("ws://192.168.1.2:8790/api/v1/events") as ws: ws.receive_json()
    check("ws unauth", False)
except Exception: check("ws unauth", True)
try:
    with c.websocket_connect("ws://192.168.1.2:8790/api/v1/events", headers={"Origin": "http://evil.example.com"}) as ws: ws.receive_json()
    check("ws cross-origin", False)
except Exception: check("ws cross-origin", True)
check("logout", c.post("/api/v1/web/logout").status_code == 200 and c.get("/api/v1/state").status_code == 401)
check("logout removed session", all(x["id"] != sid for x in w.describe()["sessions"]))
# відкликання
code = w.new_code()["code"]; c.post("/api/v1/web/pair", json={"code": code, "name": "Тел"})
sid = [x for x in w.describe()["sessions"] if x["name"] == "Тел"][0]["id"]
w.revoke(sid); check("revoked → 401", c.get("/api/v1/state").status_code == 401)
# вимкнення доступу
code = w.new_code()["code"]; c.post("/api/v1/web/pair", json={"code": code, "name": "Тел2"})
w.configure(enabled=False); check("disabled → 401", c.get("/api/v1/state").status_code == 401)
w.configure(enabled=True)

# ---- основний застосунок: керування ----
la = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4), base_url="http://127.0.0.1:8787")
H = {"Authorization": "Bearer " + "SHELLTOKEN" * 4}
rb = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4), base_url="http://evil.example:8787", client=("127.0.0.1", 5))
check("main port: a foreign Host is refused before any route, even the token-free ones (DNS rebinding)",
      rb.get("/telemetry").status_code == 403 and rb.get("/health").status_code == 403 and rb.get("/api/v1/web", headers={"Authorization": "Bearer " + "SHELLTOKEN" * 4}).status_code == 403)
try:
    with rb.websocket_connect("ws://evil.example:8787/api/v1/events?token=" + "SHELLTOKEN" * 4) as ws: ws.receive_json()
    ws_refused = False
except Exception as e:      # noqa: BLE001 — будь-яка відмова з'єднання
    ws_refused = getattr(e, "code", None) == 4403
check("main port: a websocket with a foreign Host is closed before the token is even looked at", ws_refused)
check("main port: loopback names pass", all(TestClient(http_api.build_app(f, "S" * 40), base_url=u, client=("127.0.0.1", 5)).get("/health").status_code == 200
                                            for u in ("http://127.0.0.1:8787", "http://localhost:8787")) and http_api.local_host_ok("[::1]:8787", "::1"))
check("main port: a private Host from the loopback client is still foreign (a rebinding name can be private)", not http_api.local_host_ok("192.168.1.5:8787", "127.0.0.1")
      and http_api.local_host_ok("192.168.1.5:8787", "192.168.1.9") and not http_api.local_host_ok("evil.example", "192.168.1.9") and not http_api.local_host_ok("", "127.0.0.1"))
import socket as _socket
_me = _socket.gethostname().lower()
check("main port opened to the network: this computer's name passes alone or with a local suffix, never as a prefix of a foreign name",
      http_api.local_host_ok(_me + ":8787", "192.168.1.9") and http_api.local_host_ok(_me + ".local:8787", "192.168.1.9")
      and not http_api.local_host_ok(_me + ".evil.example:8787", "192.168.1.9"))
check("main port: an IPv4-mapped loopback client is a loopback client", not http_api.local_host_ok("192.168.1.5:8787", "::ffff:127.0.0.1")
      and http_api.local_host_ok("127.0.0.1:8787", "::ffff:127.0.0.1"))
check("local web get", la.get("/api/v1/web", headers=H).json()["enabled"] is True and la.get("/api/v1/web").status_code == 401)
d = la.post("/api/v1/web/code", headers=H).json(); check("local code", len(d["code"]["code"]) == 6)
check("local pair route absent", la.post("/api/v1/web/pair", json={"code": d["code"]["code"]}).status_code == 404)
sid = d["sessions"][0]["id"]
check("local can_act", la.post(f"/api/v1/web/sessions/{sid}", json={"can_act": True}, headers=H).json()["sessions"][0]["can_act"] is True)
check("local revoke", all(x["id"] != sid for x in la.post(f"/api/v1/web/sessions/{sid}", json={"revoke": True}, headers=H).json()["sessions"]))
check("local bad port", la.post("/api/v1/web", json={"port": 80}, headers=H).status_code == 400)
check("local EN error", "port" in la.post("/api/v1/web", json={"port": 80}, headers={**H, "Accept-Language": "en"}).json()["error"].lower())
# ---- режим клієнта (AH-185): представлення й пошук у мережі ----
import asyncio, socket as so
from aihome_cc import discovery
anon = TestClient(app, base_url="http://192.168.1.2:8790", client=("192.168.1.99", 5))
h = anon.get("/api/v1/web/hello")
check("hello without session", h.status_code == 200 and h.json()["product"] == "mozok" and h.json()["name"] == so.gethostname())
check("hello says nothing more", set(h.json()) == {"product", "name", "shell", "ui"} and len(h.json()["ui"]) == 12)
check("hello only on lan app", la.get("/api/v1/web/hello", headers=H).status_code == 404)
out = TestClient(app, base_url="http://192.168.1.2:8790", client=("8.8.8.8", 5))
check("hello not for internet", out.get("/api/v1/web/hello").status_code == 403)
async def find(probe, listen=18788):
    tr = await discovery.start(8790, listen)
    s = so.socket(so.AF_INET, so.SOCK_DGRAM); s.setblocking(False); s.bind(("127.0.0.1", 0))
    try:
        s.sendto(probe, ("127.0.0.1", listen))
        return json.loads(await asyncio.wait_for(asyncio.get_running_loop().sock_recv(s, 2000), 1))
    except asyncio.TimeoutError: return None
    finally: s.close(); tr.close()
got = asyncio.run(find(discovery.PROBE))
check("discover answers", got and got["port"] == 8790 and got["product"] == "mozok")
check("discover ignores noise", asyncio.run(find(b"hello")) is None)
class T:
    sent = []
    def sendto(self, d, a): self.sent.append(a)
r_ = discovery.Responder(1); r_.connection_made(T()); r_.datagram_received(discovery.PROBE, ("8.8.8.8", 1)); check("discover private only", not T.sent)
print(f"{ok} ok, {fail} fail")
