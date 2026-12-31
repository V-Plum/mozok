"""Тести доступу з мережі: реєстр сеансів і мережевий застосунок (на заглушках, без ядра)."""
import sys, pathlib, tempfile, logging, json
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import web_access as wa, i18n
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
check("pair: a new install starts a device at view", s["name"] == "Телефон власника" and s["level"] == "view" and s["can_act"] is False and s["agents"] is False and len(tok) > 30)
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
# ---- політика вмісту сторінки для мережі (AH-259) ----
import base64 as _b64, hashlib as _hl
(static / "index.html").write_text("<html><script src=\"/a.js\"></script><script>boot(1)</script>mozok</html>", encoding="utf-8")
pol = c.get("/").headers.get("content-security-policy", "")
want = "'sha256-" + _b64.b64encode(_hl.sha256(b"boot(1)").digest()).decode() + "'"
check("the page comes with a content policy: own code only, the start script by its digest", "default-src 'self'" in pol and want in pol
      and "script-src 'self' " + want in pol and "'unsafe-inline'" not in pol.split("script-src")[1].split(";")[0] and "unsafe-eval" not in pol)
check("…no frames, forms, plugins or foreign bases", all(x in pol for x in ("object-src 'none'", "frame-src 'none'", "frame-ancestors 'none'", "form-action 'none'", "base-uri 'self'")))
check("…and its own server named for the live channel", "ws://192.168.1.2:8790" in pol and "http://" not in pol.split("connect-src")[1].split(";")[0].replace("http://ipc.localhost", ""))
check("api answers carry it too, and no type guessing", "default-src" in c.get("/api/v1/web/hello").headers.get("content-security-policy", "")
      and c.get("/").headers.get("x-content-type-options") == "nosniff")
(static / "index.html").write_text("<html><script>boot(2)</script>mozok</html>", encoding="utf-8")
import os as _os0; _os0.utime(static / "index.html", ns=(1, 1))
check("a rebuilt page gets a new digest at once", "'sha256-" + _b64.b64encode(_hl.sha256(b"boot(2)").digest()).decode() + "'" in c.get("/").headers["content-security-policy"])
check("one policy and one nosniff per answer, not two glued together", all(len(c.get(u).headers.get_list(h)) == 1 for u in ("/", "/api/v1/web/hello") for h in ("content-security-policy", "x-content-type-options")))
(static / "index.html").write_text("<html><script>boot(3)</script>mozok</html>", encoding="utf-8")
half = c.get("/").headers["content-security-policy"]
(static / "index.html").write_text("<html><script>boot(4)</script>mozok</html>", encoding="utf-8")
check("a page still being written is not remembered: the next answer has the final digest", "'sha256-" + _b64.b64encode(_hl.sha256(b"boot(3)").digest()).decode() + "'" in half and "'sha256-" + _b64.b64encode(_hl.sha256(b"boot(4)").digest()).decode() + "'" in c.get("/").headers["content-security-policy"])
(static / "index.html").write_bytes(b"\xff\xfe broken")
check("an unreadable page still answers, with own code only", "script-src 'self';" in c.get("/api/v1/web/hello").headers["content-security-policy"])
(static / "index.html").write_text("<html>mozok</html>", encoding="utf-8")
bare = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, lan=True), base_url="http://192.168.1.2:8790", client=("192.168.1.50", 5))
check("without built pages the port still forbids framing", "frame-ancestors 'none'" in bare.get("/api/v1/web/hello").headers.get("content-security-policy", ""))
conf = json.loads((pathlib.Path(http_api.__file__).parents[3] / "app" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))["app"]["security"]
parts = {d.split()[0]: d.split()[1:] for d in conf["csp"].split("; ")}
check("the window's own policy: no inline or evaluated scripts, connections to the core and the shell only, styles left to the page",
      parts["script-src"] == ["'self'"] and parts["default-src"] == ["'self'"] and {"ipc:", "http://ipc.localhost", "http://127.0.0.1:8787", "ws://127.0.0.1:8787"} <= set(parts["connect-src"])
      and not any("*" in x for x in parts["connect-src"]) and parts["object-src"] == ["'none'"] and parts["frame-src"] == ["'none'"]
      and "'unsafe-inline'" in parts["style-src"] and conf["dangerousDisableAssetCspModification"] == ["style-src"])
check("a strange Host is not copied into the policy", "evil" not in http_api.page_csp(static / "index.html", "evil.example; script-src *"))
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
code = w.new_code("full")["code"]
r = c.post("/api/v1/web/pair", json={"code": code, "name": "Планшет"}, headers={"Origin": "http://evil.example.com"})
check("cross-origin POST refused", r.status_code == 403)
r = c.post("/api/v1/web/pair", json={"code": code, "name": "Планшет"}, headers={"Origin": "http://192.168.1.2:8790"})
ck = r.headers.get("set-cookie", "")
check("pair ok + cookie flags", r.status_code == 200 and "HttpOnly" in ck and "samesite=strict" in ck.lower() and "token" not in r.text)
check("me", c.get("/api/v1/web/me").json()["name"] == "Планшет")
check("read ok", c.get("/api/v1/state").status_code == 200 and c.get("/api/v1/jobs").status_code == 200)
# AH-202: інциденти читаються, як і решта огляду
check("incidents: without the module the route says so", c.get("/api/v1/incidents").json() == {"items": [], "enabled": False})
from aihome_cc import incidents as _inc
from aihome_cc.events import Alert as _Alert
class _NoTimer:
    daemon = False
    def __init__(self, sec, fn): pass
    def start(self): pass
    def cancel(self): pass
f.incidents = _inc.Incidents(logging.getLogger("t"), lambda a: None, lambda *a: None, None, None, pathlib.Path(tempfile.mkdtemp()) / "i.json", timer=_NoTimer)
[f.incidents.on_alert(_Alert(key=f"dev:{n}", message=f"Пристрій {n} не відповідає")) for n in range(3)]; f.incidents.flush()
r = c.get("/api/v1/incidents?limit=5").json()
check("incidents: the open one with its timeline", r["enabled"] is True and len(r["items"]) == 1 and r["items"][0]["open"] and len(r["items"][0]["events"]) == 3 and r["items"][0]["total"] == 3)
check("incidents: a strange limit is not an error", c.get("/api/v1/incidents?limit=abc").status_code == 200 and c.get("/api/v1/incidents?limit=-4").status_code == 200)
del f.incidents
sid = [x for x in w.describe()["sessions"] if x["name"] == "Планшет"][0]["id"]
check("a device paired with a full-level code has full control", w.describe()["sessions"][0]["can_act"] is True and w.describe()["sessions"][0]["level"] == "full")
w.set_can_act(sid, False)                      # власник перевів пристрій у «лише перегляд»
r = c.post("/api/v1/actions/a.safe/run", json={})
check("view only blocks action", r.status_code == 403 and r.json()["code"] == "view_only")
check("view only blocks mute", c.post("/api/v1/notifications/mute", json={"minutes": 5}).status_code == 403)
check("view only blocks job", c.post("/api/v1/jobs/j1", json={"run": True}).status_code == 403)
check("view only does not change the list protected from agents", c.post("/api/v1/protect", json={"protect": ["switch.gate_relay"]}).status_code == 403)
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
    first = ws.receive_json()
    check("ws: the device learns its level first, then the state", first == {"type": "me", "level": "full"} and ws.receive_json()["type"] == "state")

# ---- AH-257 / AH-207: три рівні пристрою ----
from aihome_cc import state as real_state
from aihome_cc.web_access import level_of
def lvl(): return next(x["level"] for x in w.describe()["sessions"] if x["id"] == sid)
check("levels: a session from the two-level days keeps what it had", level_of({"can_act": True}) == "full" and level_of({"can_act": False}) == "view"
      and level_of({"level": "act", "can_act": True}) == "act" and level_of({"level": "root", "can_act": False}) == "view")
AGENT_READS = ("/api/v1/chats", "/api/v1/chats/search?q=ab", "/api/v1/chats/x1/export", "/api/v1/memory", "/api/v1/chats/x1", "/api/v1/chats/x1/files/a.txt", "/api/v1/errands", "/api/v1/agents", "/api/v1/agents/log", "/api/v1/mcp")
AGENT_WRITES = (("/api/v1/chats", {"title": "x"}), ("/api/v1/memory", {"delete": True, "place": "p", "file": "a.md"}), ("/api/v1/chats/about", {"kind": "alert", "id": "x"}), ("/api/v1/chats/x1", {"send": "rm -rf"}),
                ("/api/v1/errands", {"run": "e1"}), ("/api/v1/agents", {"kind": "shell"}), ("/api/v1/agents/s1", {"close": True}),
                ("/api/v1/approvals/rules", {"revoke": "k"}), ("/api/v1/mcp", {"add": {}}), ("/api/v1/mcp/x", {"remove": True}),
                ("/api/v1/opinion", {"mode": "off"}), ("/api/v1/voice/turn", {"text": "open the gate"}), ("/api/v1/updates/review", {"id": "update.core"}))
def denied(resp, code): return resp.status_code == 403 and resp.json().get("code") == code
for lv, read_code, write_code in (("view", "no_agents", "view_only"), ("act", "no_agents", "no_agents")):
    w.set_level(sid, lv)
    check(f"{lv}: agents' conversations, errands, terminals and MCP servers are not even readable", all(denied(c.get(u), read_code) for u in AGENT_READS)
          and denied(c.get("/api/v1/mentions?q=a"), write_code) and denied(c.get("/api/v1/voice/turn/t1"), write_code))
    check(f"{lv}: nothing reaches an agent", all(denied(c.post(u, json=j), write_code) for u, j in AGENT_WRITES))
    try:
        with c.websocket_connect("ws://192.168.1.2:8790/api/v1/agents/s1/io") as ws: ws.receive_text()
        check(f"{lv}: no terminal", False)
    except Exception as e: check(f"{lv}: no terminal", getattr(e, "code", None) == 4403)
    check(f"{lv}: the state still reads", c.get("/api/v1/state").status_code == 200 and c.get("/api/v1/web/me").json()["level"] == lv)
# ---- AH-325: рівень «запитання» — кожен маршрут порту закрито, крім названих тут ----
import re as _re
class Vo:
    asked = []
    def submit(self, device, actor, **kw): Vo.asked.append((device, actor, kw)); return type("T", (), {"public": lambda s: {"id": "t1", "state": "thinking"}})()
    def turn(self, tid, state, wait, guest=""): return {"id": tid, "state": "done", "guest": guest}
f.voice = Vo(); w.set_level(sid, "ask"); opened, closed_, sockets = set(), 0, set()
MINE = {("GET", "/api/v1/web/hello"), ("POST", "/api/v1/web/pair"), ("GET", "/mozok-ca.crt"), ("GET", "/api/v1/web/me"), ("POST", "/api/v1/web/logout"), ("GET", "/api/v1/ha/info"),
        ("POST", "/api/v1/voice/turn"), ("GET", "/api/v1/voice/turn/{turn_id}")}
OWN_KEY = {("GET", "/mcp"), ("POST", "/mcp"), ("DELETE", "/mcp"), ("POST", "/api/v1/chats/{chat_id}/permission")}      # інший ключ, сеанс пристрою там нічого не дає
def every(app):
    for r in app.routes:
        if hasattr(r, "methods") and getattr(r, "path", "") != "/":
            for m in (r.methods or {"GET"}) - {"HEAD"}: yield m, r.path
        elif type(r).__name__ == "WebSocketRoute": yield "WS", r.path
for m, path in every(c.app):
    url = _re.sub(r"\{[^}]+\}", "x1", path)
    if m == "WS":
        try:
            with c.websocket_connect("ws://192.168.1.2:8790" + url) as ws: ws.receive_text()
            sockets.add(path)
        except Exception as e: closed_ += getattr(e, "code", None) == 4403; sockets |= set() if getattr(e, "code", None) == 4403 else {path}
    elif (m, path) not in MINE | OWN_KEY:
        r = c.request(m, url, **({} if m == "GET" else {"json": {}})); shut = denied(r, "ask_only") or denied(r, "local_only"); closed_ += shut
        if not shut: opened.add((m, path))
check(f"ask: every other route of the port is closed ({closed_})", not opened and closed_ > 60 or print("  ", opened))
check("ask: of the live channels only the short one for Home Assistant", sockets <= {"/api/v1/ha/events"} or print("  ", sockets))
r = c.post("/api/v1/voice/turn", json={"text": "що вдома", "device": "Кухня", "say": "зайве", "speak": True})
check("ask: a question goes as text, marked with its device, never spoken by a paid service", r.status_code == 200 and Vo.asked[-1] == ("Кухня", "web:Планшет", {"text": "що вдома", "speak": False, "guest": sid}))
c.post("/api/v1/voice/turn", content=b"RIFF", headers={"content-type": "audio/wav"}); check("ask: a recording is not taken", "audio" not in Vo.asked[-1][2])
check("ask: it reads only its own turns; the sound is not for it", c.get("/api/v1/voice/turn/t1").json()["guest"] == sid and denied(c.get("/api/v1/voice/turn/t1/audio"), "ask_only"))
w.set_level(sid, "full"); check("full: a question goes the usual way", c.post("/api/v1/voice/turn", json={"text": "х"}).status_code == 200 and not Vo.asked[-1][2].get("guest") and c.get("/api/v1/voice/turn/t1").json()["guest"] == "")
was_default = w.describe()["default_level"]; w.new_code("ask"); check("ask: a code of this level is not suggested for the next device", w.describe()["code"]["level"] == "ask" and w.describe()["default_level"] == was_default); w._code = None
w.set_level(sid, "ask"); row = next(x for x in w.describe()["sessions"] if x["id"] == sid)
check("ask: may not act, has no agents; an older core reads it as view only", not row["can_act"] and not row["agents"] and next(x for x in json.loads(w._ssp.read_text(encoding="utf-8")) if x["id"] == sid)["can_act"] is False)
w.set_level(sid, "act")
def gate_open(method, url, **kw):
    """Чи пропустила запит перевірка рівня: далі обробник може й упасти — у цього тестового ядра немає агентів."""
    try: r = getattr(c, method)(url, **kw)
    except Exception: return True
    return not (r.status_code == 403 and r.json().get("code") in ("no_agents", "view_only", "local_only"))
check("act: actions, jobs and approvals of agents' requests are allowed", c.post("/api/v1/actions/a.safe/run", json={}).status_code == 200
      and c.post("/api/v1/jobs/j1", json={"run": True}).status_code == 200 and gate_open("post", "/api/v1/approvals/nope", json={"approve": True}))
# ---- AH-205: тексти автоматизацій бачить і повертає лише той, хто може діяти ----
class Hc:
    calls = []
    def describe(self, q="", limit=60): return {"items": [], "more": 0, "since": 1, "at": 1, "ready": True, "error": ""}
    def detail(self, rid):
        from aihome_cc.ha_changes import ChangesError
        if rid != "a1": raise ChangesError("Такого запису вже немає.")
        return {"id": rid, "lines": ["-alias: Закрито"], "more": 0, "why": "Зараз текст саме такий, яким був до цієї зміни.", "undo": None}
    def restore(self, rid, base, by): Hc.calls.append((rid, base, by)); return "готово"
f.ha_changes = Hc()
w.set_level(sid, "view")
check("view: neither the texts of automations nor putting them back", denied(c.get("/api/v1/ha/changes"), "view_only") and denied(c.get("/api/v1/ha/changes?id=a1"), "view_only")
      and denied(c.post("/api/v1/ha/changes/restore", json={"id": "a1", "base": "x"}), "view_only") and Hc.calls == [])
w.set_level(sid, "act")
r = c.post("/api/v1/ha/changes/restore", json={"id": "a1", "base": "x"})
check("act: the change is put back and signed by the device", r.status_code == 200 and r.json()["result"] == "готово" and Hc.calls[0][:2] == ("a1", "x") and Hc.calls[0][2].startswith("web:"))
r = c.get("/api/v1/ha/changes?id=a1&lang=en").json()
check("the reason is translated, the text of the automation is not", r["why"].startswith("The current text") and r["lines"] == ["-alias: Закрито"])
check("an unknown change is 404", c.get("/api/v1/ha/changes?id=zz").status_code == 404)
# ---- AH-286: копії налаштовує лише повний рівень — запис копії називає теки й місце, куди вони поїдуть ----
class Bk:
    calls = []
    def save_record(self, raw, sure, by): Bk.calls.append(("save", raw)); return {"targets": []}
    def delete_record(self, rid, by): Bk.calls.append(("delete", rid)); return {"targets": []}
    def save_exclude(self, items, sure, by): Bk.calls.append(("exclude", items)); return {"targets": []}
    def probe_raw(self, dest): Bk.calls.append(("probe", dest)); return {"ok": True, "result": ""}
    def describe(self): return {"targets": []}
f.backups = Bk()
BK_WRITES = ({"save": {"type": "mirror", "sources": ["C:/Users"], "dest": {"kind": "folder", "path": "//elsewhere/share"}}, "confirmed": True},
             {"delete": "nas", "confirmed": True}, {"exclude": ["x"], "confirmed": True}, {"probe": {"kind": "ssh", "host": "elsewhere", "path": "/x"}})
check("act: a device with the actions level cannot add, change, delete or probe a copy", all(denied(c.post("/api/v1/backups", json=j), "full_only") for j in BK_WRITES) and Bk.calls == [])
check("act: it still reads the copies and runs an existing one as a job", c.get("/api/v1/backups").status_code == 200 and c.post("/api/v1/jobs/j1", json={"run": True}).status_code == 200)
w.set_level(sid, "view")
check("view: copies are not configurable either", all(c.post("/api/v1/backups", json=j).status_code == 403 for j in BK_WRITES) and Bk.calls == [])
w.set_level(sid, "full")
check("full: the full level configures copies as before", all(c.post("/api/v1/backups", json=j).status_code == 200 for j in BK_WRITES) and [k for k, _ in Bk.calls] == ["save", "delete", "exclude", "probe"])
w.set_level(sid, "act")
w.set_level(sid, "view")
check("view: no actions either", denied(c.post("/api/v1/actions/a.safe/run", json={}), "view_only"))
check("a device cannot raise its own level", denied(c.post(f"/api/v1/web/sessions/{sid}", json={"level": "full"}), "local_only") and lvl() == "view")
FULL = {"state": "warn", "problems": 1, "at": 1, "approvals": [{"id": "a1"}],
        "inbox": [{"id": "approval:a1", "kind": "approval"}, {"id": "ask:c1:1", "kind": "ask", "name": "Таємна розмова", "input": {"command": "x"}},
                  {"id": "done:c1:2", "kind": "done", "name": "Таємна розмова", "body": "текст агента"}, {"id": "alert:ha:x", "kind": "alert", "title": "t"}],
        "badges": {"inbox": {"n": 3, "level": "warn"}, "agents": {"n": 2, "level": "warn"}, "overview": {"n": 1, "level": "warn"}}}
cut = real_state.trim(FULL, "act")
check("state for a device without the full level carries no conversation text", [i["kind"] for i in cut["inbox"]] == ["approval", "alert"] and "Таємна" not in json.dumps(cut, ensure_ascii=False)
      and cut["badges"] == {"overview": {"n": 1, "level": "warn"}, "inbox": {"n": 1, "level": "warn"}} and cut["approvals"] == FULL["approvals"])
check("...and the full level gets it whole, untouched", real_state.trim(FULL, "full") is FULL and len(FULL["inbox"]) == 4)
old_build = http_api.state_mod.build; http_api.state_mod.build = lambda fac: dict(FULL)
check("the trimmed state is what the view device is served", "Таємна" not in c.get("/api/v1/state").text and c.get("/api/v1/state").json()["inbox"][0]["kind"] == "approval")
with c.websocket_connect("ws://192.168.1.2:8790/api/v1/events") as ws:
    a, b = ws.receive_json(), ws.receive_json()
    check("...over the live channel too", a == {"type": "me", "level": "view"} and b["type"] == "state" and "Таємна" not in json.dumps(b, ensure_ascii=False))
had_setup = getattr(f, "setup", None)
f.setup = __import__("types").SimpleNamespace(describe=lambda: {"steps": [], "preflight": {"items": [{"id": "antivirus", "detail": "Shield Pro"}]}})
got_pf = [(lv, w.set_level(sid, lv), c.get("/api/v1/setup").json())[2] for lv in ("view", "act", "full")]
check("the wizard's check before the start (antivirus names, disk, ports) is served only to the full level",
      ["preflight" in g for g in got_pf] == [False, False, True] and all("steps" in g for g in got_pf))
f.setup = had_setup
w.set_level(sid, "view")
w.set_level(sid, "full")
check("the full level sees conversations in the state", "Таємна" in c.get("/api/v1/state").text)
http_api.state_mod.build = old_build
check("full: agent routes pass the gate", all(gate_open("get", u) for u in AGENT_READS) and all(gate_open("post", u, json=j) for u, j in AGENT_WRITES))
# ---- AH-257, зауваження рецензента: що ще могло вийти за рівень ----
import types as _t
def quiet(method, url, **kw):
    try: return getattr(c, method)(url, **kw)
    except Exception: return None
f.checks = _t.SimpleNamespace(get=lambda cid: _t.SimpleNamespace(title="T"), set_enabled=lambda cid, on: None); f.run_engine_now = lambda name: None
http_api.state_mod.build = lambda fac: dict(FULL)
w.set_level(sid, "act")
r = c.post("/api/v1/checks/x", json={"enabled": True})
check("act: the answer to an action is the trimmed state too, not the whole one", r.status_code == 200 and "Таємна" not in r.text and "inbox" in r.json())
http_api.state_mod.build = old_build
decided = []
class GW:
    def decide(self, rid, approve, by, always=False, minutes=None):
        decided.append((rid, approve, always, minutes)); return {"id": rid, "ok": True, "state": "done", **({"tool": "agent_send", "args": {"text": "секретний текст"}} if rid == "a1" else {"tool": "ha_call", "args": {"entity": "light.x"}})}
    approvals = _t.SimpleNamespace(get=lambda rid: {"a1": {"id": "a1", "tool": "agent_send"}, "a2": {"id": "a2", "tool": "ha_call"}}[rid])
    def describe(self):
        return {"pending": [{"id": "a1", "tool": "agent_send", "title": "Написати сесії", "args": {"text": "секретний текст"}, "summary": "секретний текст"},
                            {"id": "a2", "tool": "ha_call", "title": "Увімкнути", "args": {"entity": "light.x"}, "summary": "світло"}], "recent": [], "rules": []}
f.gateway = GW()
r = c.post("/api/v1/approvals/a2", json={"approve": True})
check("act: a one-off approval goes through, and its answer carries no agent text either", decided == [("a2", True, False, None)] and r.status_code == 200
      and "секретний" not in r.text and r.json()["decided"]["id"] == "a2" and "args" in r.json()["decided"])
check("act: a request to type into another agent's session cannot be read, so it is not decided blind", denied(c.post("/api/v1/approvals/a1", json={"approve": True}), "full_only")
      and denied(c.post("/api/v1/approvals/a1", json={"approve": False}), "full_only") and len(decided) == 1)
check("act: «always» and «for an hour» are a standing permission for agents, so they need the full level",
      denied(c.post("/api/v1/approvals/a2", json={"approve": True, "always": True}), "full_only")
      and denied(c.post("/api/v1/approvals/a2", json={"approve": True, "minutes": 60}), "full_only") and len(decided) == 1)
got = c.get("/api/v1/approvals").json()["pending"]
check("act: sees what it approves, but not the text one agent sends another", "args" not in got[0] and "summary" not in got[0] and got[0]["title"] == "Написати сесії" and got[1]["args"] == {"entity": "light.x"})
saved = []
f.protect = _t.SimpleNamespace(vanished=False, describe=lambda: {"ok": 1},
                               save=lambda *a, **k: saved.append(a) or {"added": [], "removed": [], "repaired": False, "kept": None, "accepted": False})
check("act: may add protection", c.post("/api/v1/protect", json={"protect": ["switch.x_relay"]}).status_code == 200 and len(saved) == 1)
check("act: may not lift it or accept a list changed behind Mozok's back", denied(c.post("/api/v1/protect", json={"release": ["switch.x_relay"]}), "full_only")
      and denied(c.post("/api/v1/protect", json={"repair": True, "digest": "x"}), "full_only") and len(saved) == 1)
ROWS = [{"action": a, "text": "Таємна розмова" if a[:4] in ("chat", "erra", "agen", "upda") else "звичайне"} for a in
        ("chats.open", "errand.run", "agents.open", "updates.review", "jobs.run", "protect.add")] + [{"action": "jobs.run", "text": f"рядок {k}"} for k in range(300)]
f.journal.tail = lambda n: ROWS[-n:][::-1]            # як справжній журнал: найновіше першим
f.lifecycle = _t.SimpleNamespace(activity=lambda: {"busy": [{"kind": "chat", "title": "Таємна розмова"}, {"kind": "terminal", "title": "Таємна сесія"},
                                                              {"kind": "job", "title": "Копія на NAS"}], "hold_until": None})
for lv in ("view", "act"):
    w.set_level(sid, lv)
    j, a = c.get("/api/v1/journal"), c.get("/api/v1/activity")
    check(f"{lv}: the journal comes without rows about conversations, errands and agent sessions", len(j.json()["entries"]) == 100 and j.json()["entries"][0]["text"] == "рядок 299" and "Таємна" not in j.text
          and [e["action"] for e in c.get("/api/v1/journal?limit=500").json()["entries"]][-2:] == ["protect.add", "jobs.run"])
    check(f"{lv}: what is busy is visible, the names of conversations and sessions are not", [b["kind"] for b in a.json()["busy"]] == ["chat", "terminal", "job"] and "Таємна" not in a.text
          and a.json()["busy"][2]["title"] == "Копія на NAS")
w.set_level(sid, "view")
from aihome_cc.actions import Journal as _J1
old_j = f.journal; f.journal = _J1(pathlib.Path(tempfile.mkdtemp()) / "journal.jsonl")
f.journal.add("ядро", "failed.ha_call", False, "Увімкнути — Лампа: таємна причина", {"title": "Увімкнути", "target": "Лампа", "error": "таємна причина", "chat": "c1", "approval": "ap_1"})
f.journal.add("mcp:Codex", "failed.agent_send", False, "Написати — Таємна сесія: ні")
got_ = c.get("/api/v1/journal").json()["entries"]
check("view: a failure without its reason, no conversation or request ids, nothing about agents' sessions",
      [(e["action"], e["result"], e["params"]) for e in got_] == [("failed.ha_call", "Увімкнути — Лампа", {"title": "Увімкнути", "target": "Лампа"})])
f.journal = old_j
check("view: approvals are a title and a target, nothing to read", all("args" not in x and "summary" not in x for x in c.get("/api/v1/approvals").json()["pending"]))
w.set_level(sid, "full")
check("full: the journal, the activity and the approvals come whole", len(c.get("/api/v1/journal?limit=500").json()["entries"]) == 306 and c.get("/api/v1/journal").json()["entries"][0]["text"] == "рядок 299" and "Таємна" in c.get("/api/v1/activity").text
      and c.get("/api/v1/approvals").json()["pending"][0]["args"] == {"text": "секретний текст"})
r1 = c.post("/api/v1/approvals/a1", json={"approve": True}); c.post("/api/v1/approvals/a2", json={"approve": True, "always": True})
check("full: decides a message between agents and sees it", r1.status_code == 200 and "секретний" in r1.text)
check("full: may grant a standing permission and lift protection", decided[-1] == ("a2", True, True, None) and c.post("/api/v1/protect", json={"release": ["switch.x_relay"]}).status_code == 200)
ERR = {"groups": [{"id": "jobs", "items": [{"id": "errand:e1", "title": "Доручення «Таємне» не запустилось", "detail": "примітка агентові", "state": "warn"}, {"id": "job:x", "title": "Копія", "detail": "d", "state": "warn"}]}],
       "inbox": [{"id": "alert:errand:e1", "kind": "alert", "title": "Доручення «Таємне» не запустилось", "detail": "примітка агентові"}],
       "approvals": [{"id": "a1", "tool": "agent_send", "title": "t", "args": {"text": "секретний текст"}, "summary": "секретний текст"}]}
cut = real_state.trim(ERR, "act"); flat = json.dumps(cut, ensure_ascii=False)
check("state below the full level: an errand's title and note are replaced, the fact stays; other rows are untouched", "Таємне" not in flat and "примітка" not in flat and "секретний" not in flat
      and cut["groups"][0]["items"][0]["id"] == "errand:e1" and cut["groups"][0]["items"][1]["title"] == "Копія" and cut["inbox"][0]["kind"] == "alert")
check("...and the original state is not changed by trimming", ERR["groups"][0]["items"][0]["detail"] == "примітка агентові" and "args" in ERR["approvals"][0])
check("levels: an older core demoted the device (can_act false, stale level full) and it stays demoted", level_of({"level": "full", "can_act": False}) == "view")
check("levels: an unreadable level is view, whatever else the record says", level_of({"level": "root", "can_act": True}) == "view" and level_of({"level": 5, "can_act": True}) == "view")
check("levels: «act» does not turn into full control for an older core", level_of({"level": "act", "can_act": False}) == "act")
t5 = pathlib.Path(tempfile.mkdtemp()); (t5 / "s.json").write_text(json.dumps({"enabled": True}), encoding="utf-8")
(t5 / "ss.json").write_text(json.dumps([{"id": "m1", "hash": "h" * 64, "name": "Проміжний", "created": 1, "seen": now[0], "level": "act", "can_act": True}]), encoding="utf-8")
mid = WebAccess(log, t5 / "s.json", t5 / "ss.json", clock=lambda: now[0]); mid.set_level("m1", "act")
check("levels: a record written by the in-between version is put right for an older core", json.loads((t5 / "ss.json").read_text(encoding="utf-8"))[0]["can_act"] is False
      and mid.describe()["sessions"][0]["level"] == "act")
try: w.set_level(sid, "root"); check("an unknown level is refused", False)
except WebAccessError: check("an unknown level is refused", True)
check("the old window's switch still works: «дії» meant full control then", (w.set_can_act(sid, False), lvl())[1] == "view" and (w.set_can_act(sid, True), lvl())[1] == "full")
# який рівень вікно пропонує новому пристрою
t2 = pathlib.Path(tempfile.mkdtemp())
fresh = WebAccess(log, t2 / "s.json", t2 / "ss.json", clock=lambda: now[0])
check("a new install offers view", fresh.describe()["default_level"] == "view")
fresh.configure(enabled=True)
k = fresh.new_code("act")
check("the chosen level rides on the code and becomes the next offer", k["level"] == "act" and fresh.describe()["code"]["level"] == "act" and fresh.describe()["default_level"] == "act"
      and WebAccess(log, t2 / "s.json", t2 / "ss.json").describe()["default_level"] == "act")
_tk, s9 = fresh.pair(k["code"], "Гість", "192.168.1.9")
check("the device gets exactly the level of its code", s9["level"] == "act" and s9["can_act"] and not s9["agents"])
disk = json.loads((t2 / "ss.json").read_text(encoding="utf-8"))[0]
check("on disk an «act» device is not «can act» in the older core's sense (that meant full control there)", disk["level"] == "act" and disk["can_act"] is False)
t4 = pathlib.Path(tempfile.mkdtemp()); (t4 / "s.json").write_text(json.dumps({"enabled": True, "port": 8790}), encoding="utf-8")
check("access was switched on once but no device was ever paired: the offer is still view", WebAccess(log, t4 / "s.json", t4 / "ss.json").describe()["default_level"] == "view")
try: fresh.new_code("root"); check("a code with an unknown level is refused", False)
except WebAccessError: check("a code with an unknown level is refused", True)
t3 = pathlib.Path(tempfile.mkdtemp()); (t3 / "s.json").write_text(json.dumps({"enabled": True, "port": 8790}), encoding="utf-8")
(t3 / "ss.json").write_text(json.dumps([{"id": "old1", "hash": "h" * 64, "name": "Старий", "created": 1, "seen": now[0], "ip": "192.168.1.3", "agent": "", "can_act": True}]), encoding="utf-8")
up = WebAccess(log, t3 / "s.json", t3 / "ss.json", clock=lambda: now[0])
check("an upgraded install: existing devices keep full control and the offer stays full (the owner's decision)", up.describe()["sessions"][0]["level"] == "full"
      and up.describe()["sessions"][0]["agents"] and up.describe()["default_level"] == "full" and up.new_code()["level"] == "full")
for uk in (http_api.NO_AGENTS, http_api.FULL_ONLY, "Доручення агентові не запустилось", "Розмова з агентом", "Термінал агента", "Рівень пристрою: view, act або full.", "Пристрій «Тел»: повний контроль, з розмовами й терміналом агентів", "Пристрій «Тел»: перегляд і дії",
           "Під'єднано пристрій «Тел» (192.168.1.5): лише перегляд"):
    check("English for: " + uk[:40], i18n.tr(uk, "en") != uk and not any("а" <= ch <= "я" for ch in i18n.tr(uk, "en").lower().replace("тел", "")))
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

# ---- підпис власника (AH-253): токен із файлу дає лише читання ----
from aihome_cc import owner as owner_mod
KEY = "K" * 64
core_app = http_api.build_app(f, "SHELLTOKEN" * 4, owner=KEY)
lo = TestClient(core_app, base_url="http://127.0.0.1:8787")
boot = lo.get("/api/v1/boot", headers=H).json()
check("the core names its start and says a signature is needed", len(boot["boot"]) == 32 and boot["signed"] is True
      and la.get("/api/v1/boot", headers=H).json()["signed"] is False)
BOOT = boot["boot"]


def signed(method, target, body=b"", key=KEY, boot_id=None, aud="core"):
    return dict(H, **{"X-Mozok-Sign": owner_mod.sign(key, aud, BOOT if boot_id is None else boot_id, method, target, body)})


def post(client, target, data, headers):
    raw = json.dumps(data).encode()
    return client.post(target, content=raw, headers=dict(headers, **{"Content-Type": "application/json"}))


r = lo.post("/api/v1/web/code", headers=H)
check("with an owner key the file token alone cannot change anything", r.status_code == 403 and r.json()["code"] == "owner_key"
      and lo.post("/api/v1/web/sessions/x", json={"revoke": True}, headers=H).status_code == 403)
check("…but still reads", lo.get("/api/v1/state", headers=H).status_code == 200 and lo.get("/health").status_code == 200)
check("…and not what only the window may see", lo.get("/api/v1/agent-links", headers=H).status_code == 403
      and lo.get("/api/v1/web", headers=H).status_code == 403
      and lo.get("/api/v1/web", headers=signed("GET", "/api/v1/web")).status_code == 200)
check("the key itself in a header is not a signature", lo.post("/api/v1/web/code", headers=dict(H, **{"X-Mozok-Sign": KEY})).status_code == 403
      and lo.post("/api/v1/web/code", headers=dict(H, **{"X-Mozok-Owner": KEY})).status_code == 403
      and lo.post("/api/v1/web/code?owner=" + KEY, headers=H).status_code == 403)
check("a signature by another key, or an empty one, is refused", lo.post("/api/v1/web/code", headers=signed("POST", "/api/v1/web/code", key="K" * 63)).status_code == 403
      and lo.post("/api/v1/web/code", headers=dict(H, **{"X-Mozok-Sign": ""})).status_code == 403)
check("a signature without the token is nothing", lo.post("/api/v1/web/code", headers={"X-Mozok-Sign": owner_mod.sign(KEY, "core", BOOT, "POST", "/api/v1/web/code")}).status_code == 401)
h1 = signed("POST", "/api/v1/web/code")
check("the window, with a signature, works as before", len(lo.post("/api/v1/web/code", headers=h1).json()["code"]["code"]) == 6)
check("the same signature does not work twice", lo.post("/api/v1/web/code", headers=h1).status_code == 403)
check("a signature is for one address only", lo.post("/api/v1/web/code", headers=signed("POST", "/api/v1/web")).status_code == 403
      and lo.post("/api/v1/web/code", headers=signed("GET", "/api/v1/web/code")).status_code == 403)
body = {"port": 80}
raw = json.dumps(body).encode()
check("…and for one body only", post(lo, "/api/v1/web", {"port": 81}, signed("POST", "/api/v1/web", raw)).status_code == 403
      and post(lo, "/api/v1/web", body, signed("POST", "/api/v1/web", raw)).status_code == 400)
check("the query is signed too", lo.get("/api/v1/web?x=1", headers=signed("GET", "/api/v1/web")).status_code == 403
      and lo.get("/api/v1/web?x=1", headers=signed("GET", "/api/v1/web?x=1")).status_code == 200)
check("a signature made for another start of the core is refused (someone else answered on the port, or the core restarted)",
      lo.post("/api/v1/web/code", headers=signed("POST", "/api/v1/web/code", boot_id="0" * 32)).status_code == 403)
import time as _time
_real = _time.time
old = signed("POST", "/api/v1/web/code")
_time.time = lambda: _real() + 300
try:
    check("an old signature is refused", lo.post("/api/v1/web/code", headers=old).status_code == 403)
finally:
    _time.time = _real
check("a preflight lets the signature header through", lo.options("/api/v1/web/code", headers={"Origin": http_api.ORIGINS[0], "Access-Control-Request-Method": "POST",
      "Access-Control-Request-Headers": "authorization,content-type,x-mozok-sign"}).status_code == 200)

# Кожен маршрут ядра, що приймає не лише читання, без підпису відмовляє — зокрема ті, що з'являться згодом.
from starlette.routing import Route as _Route, WebSocketRoute as _WsRoute
OWN_AUTH = ("/api/agent/", "/mcp")          # свій ключ: токен агента, ключ розмови, посилання агента
RESTART = "/api/v1/shutdown"                # перезапуск приймається за токеном, зупинка — ні (нижче)
leaks = []
for rt in core_app.routes:
    if not isinstance(rt, _Route) or not (set(rt.methods or ()) - {"GET", "HEAD", "OPTIONS"}):
        continue
    path = rt.path.replace("{name:path}", "x").replace("{", "").replace("}", "")
    if path == RESTART or path.startswith(OWN_AUTH) or path.endswith("/permission"):     # останнє — під ключем самої розмови
        continue
    code = lo.post(path, json={}, headers=H).status_code
    if code != 403:
        leaks.append((path, code))
check("no route of the core changes anything for the file token alone: " + repr(leaks), not leaks)
stopped = []
f.lifecycle = type("L", (), {"shutdown": lambda self, deliberate: stopped.append(deliberate)})()
check("the file token may ask the core to restart, as any program of this user could by stopping it",
      lo.post(RESTART, json={"deliberate": False}, headers=H).status_code == 200 and stopped == [False]
      and f.journal.rows[-1][0] == "token")     # і в журналі це не «вікно»
raw = json.dumps({"deliberate": True}).encode()
check("…but stopping it for good takes a signature", lo.post(RESTART, json={"deliberate": True}, headers=H).status_code == 403 and stopped == [False]
      and post(lo, RESTART, {"deliberate": True}, signed("POST", RESTART, raw)).status_code == 200 and stopped == [False, True] and f.journal.rows[-1][0] == "ui")

# Канал термінала через ядро: без підпису — ні, з підписом у адресі — так (далі хоста немає, тож 4404, а не 4401).
from starlette.websockets import WebSocketDisconnect as _Gone


def ws_code(client, url):
    try:
        with client.websocket_connect(url):
            return 0
    except _Gone as e:
        return e.code


f.agents = type("A", (), {"port": 1, "_token": lambda self: "t", "sign_host": lambda self, m, t, b=b"", fresh=False: ""})()
io = "/api/v1/agents/abc/io"
check("the terminal channel needs a signature as well", ws_code(lo, "ws://127.0.0.1:8787" + io + "?token=" + "SHELLTOKEN" * 4) == 4401
      and ws_code(lo, "ws://127.0.0.1:8787" + io + "?token=" + "SHELLTOKEN" * 4 + "&sign=" + owner_mod.sign(KEY, "core", BOOT, "GET", io)) == 4404)
lan_app = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, lan=True, owner=KEY), base_url="http://192.168.1.2:8790", client=("192.168.1.50", 5))
code = lo.post("/api/v1/web/code", headers=signed("POST", "/api/v1/web/code")).json()["code"]["code"]
pr = lan_app.post("/api/v1/web/pair", json={"code": code, "name": "phone"})
check("a paired device on the network is not asked for a signature: its session is its right",
      pr.status_code == 200 and lan_app.post("/api/v1/web/code").status_code == 403 and lan_app.post("/api/v1/web/code").json()["code"] == "local_only"
      and lan_app.get("/api/v1/state").status_code == 200)

# Хост терміналів: той самий ключ, своя мітка запуску.
from aihome_cc import ptyhost
ph = TestClient(ptyhost.build_app("HOSTTOKEN", KEY), base_url="http://127.0.0.1:8791")
HH = {"Authorization": "Bearer HOSTTOKEN"}
hinfo = ph.get("/info", headers=HH).json()
check("the terminal host lists for the token and names its own start", hinfo["signed"] is True and len(hinfo["boot"]) == 32 and hinfo["boot"] != BOOT
      and ph.get("/sessions", headers=HH).status_code == 200)
raw = json.dumps({"data": "y"}).encode()
check("…but typing into a terminal, starting or stopping one takes a signature",
      all(ph.post(u, json={}, headers=HH).status_code == 403 for u in ("/sessions", "/sessions/x/input", "/sessions/x/kill", "/sessions/x/resize", "/sessions/x/remove"))
      and ph.post("/sessions/x/input", content=raw, headers=dict(HH, **{"X-Mozok-Sign": owner_mod.sign(KEY, "host", hinfo["boot"], "POST", "/sessions/x/input", raw)})).status_code == 404)
check("…even with the host's own start mark: the window signs for the core only", ph.post("/sessions/x/input", content=raw, headers=dict(HH, **{"X-Mozok-Sign": owner_mod.sign(KEY, "core", hinfo["boot"], "POST", "/sessions/x/input", raw)})).status_code == 403
      and lo.post("/api/v1/web/code", headers=signed("POST", "/api/v1/web/code", aud="host")).status_code == 403)
check("fields with a line break are not signed and not accepted", owner_mod.sign(KEY, "core", BOOT + "\nGET", "GET", "/x") == "" and owner_mod.sign(KEY, "core", BOOT, "GET", "/x\nGET\n/y") == ""
      and not owner_mod.Verifier(KEY, "core").check("1.a\nb." + "0" * 64, "GET", "/x") and not owner_mod.Verifier(KEY, "core").check("\u00b2.ab." + "0" * 64, "GET", "/x"))
v = owner_mod.Verifier(KEY, "core")
for _ in range(3):
    v.check(owner_mod.sign(KEY, "core", v.boot, "GET", "/x"), "GET", "/x")
_time.time = lambda: _real() + 3 * owner_mod.WINDOW
try:
    v.check(owner_mod.sign(KEY, "core", v.boot, "GET", "/x"), "GET", "/x")
    check("used numbers are forgotten once their time has passed", len(v._seen) == 1)
finally:
    _time.time = _real
check("a signature made for the core is not one for the host", ph.post("/sessions/x/input", content=raw, headers=dict(HH, **{"X-Mozok-Sign": owner_mod.sign(KEY, "core", BOOT, "POST", "/sessions/x/input", raw)})).status_code == 403)
check("the host's terminal channel: no signature, no channel", ws_code(ph, "ws://127.0.0.1:8791/sessions/x/io?token=HOSTTOKEN") == 4403
      and ws_code(ph, "ws://127.0.0.1:8791/sessions/x/io?token=HOSTTOKEN&sign=" + owner_mod.sign(KEY, "host", hinfo["boot"], "GET", "/sessions/x/io")) == 4404)
check("a host started without a key works on the token (the core without the shell)",
      TestClient(ptyhost.build_app("HOSTTOKEN"), base_url="http://127.0.0.1:8791").post("/sessions/x/kill", json={}, headers=HH).status_code == 404)

# Колектор: ключ каналу залежить від ключа власника.
from aihome_cc import collector_proc, paths as _paths
_paths.STATE.mkdir(parents=True, exist_ok=True)
tok = _paths.STATE / ("api" + "_token")
had = tok.exists()
if not had:
    tok.write_text("T" * 20, encoding="ascii")
plain = collector_proc.authkey()
collector_proc.OWNER_KEY = KEY
try:
    check("with the shell the collector's channel is keyed by the owner key too", collector_proc.authkey() != plain)
finally:
    collector_proc.OWNER_KEY = ""
    if not had:
        tok.unlink()
import os as _os, subprocess as _sp, sys as _sys, aihome_cc as _pkg
out = _sp.run([_sys.executable, "-c", "import os, aihome_cc, subprocess, sys; print(aihome_cc.OWNER_KEY, 'MOZOK_OWNER_KEY' in os.environ, "
               "subprocess.run([sys.executable, '-c', 'import os; print(os.environ.get(\"MOZOK_OWNER_KEY\"))'], capture_output=True, text=True).stdout.strip())"],
              capture_output=True, text=True, cwd=str(pathlib.Path(_pkg.__file__).parent.parent), env=dict(_os.environ, MOZOK_OWNER_KEY="abc")).stdout.split()
check("the core takes the key out of its environment at once: what it starts later does not inherit it", out == ["abc", "False", "None"])
check("without the shell there is no key and the token works alone (development)", _pkg.OWNER_KEY == "" and la.post("/api/v1/web", json={"port": 80}, headers=H).status_code == 400)
check("local EN error", "port" in la.post("/api/v1/web", json={"port": 80}, headers={**H, "Accept-Language": "en"}).json()["error"].lower())
# ---- режим клієнта (AH-185): представлення й пошук у мережі ----
import asyncio, socket as so
from aihome_cc import discovery
anon = TestClient(app, base_url="http://192.168.1.2:8790", client=("192.168.1.99", 5))
h = anon.get("/api/v1/web/hello")
check("hello without session", h.status_code == 200 and h.json()["product"] == "mozok" and h.json()["name"] == so.gethostname())
check("hello says nothing more", set(h.json()) == {"product", "name", "shell", "ui", "tls", "plain"} and len(h.json()["ui"]) == 12)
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
# ---- AH-255: стан дому й поведінка на локальному порту — лише з токеном ----
import logging as _lg, tempfile as _tf, time as _t, types as _t0
from aihome_cc import i18n as i18n_mod
from aihome_cc.agent_gateway import load_agent_token
f.status = lambda: {"s": 1}; f.telemetry = lambda: {"t": 1}
f.query_behavior = lambda *a: {"b": 1}; f.behavior_summary = lambda *a: {"bs": 1}
f.behavior_patterns = lambda **k: {"p": 1}; f.behavior_report = lambda **k: {"pr": 1}
V0 = ("/status", "/telemetry", "/behavior", "/behavior/summary", "/patterns", "/patterns/report")
AG = {"Authorization": "Bearer " + load_agent_token()}
shut = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4), base_url="http://127.0.0.1:8787")
# ---- AH-238: журнал сам знає розмову й запит, з яких прийшла дія агента ----
from aihome_cc.actions import Journal as _J
from aihome_cc import agent_log as _al
keep_ = (f.gateway, f.journal, getattr(f, "chats", None))
f.journal = _J(pathlib.Path(_tf.mkdtemp()) / "journal.jsonl")
class GW3:
    recs = {"ap_1": {"id": "ap_1", "actor": "mcp:Claude Code", "tool": "ha_call", "title": "Увімкнути", "target": "Лампа", "summary": "світло", "state": "failed", "ok": False, "result": "500"}}
    approvals = _t0.SimpleNamespace(get=lambda rid: GW3.recs[rid], recent=lambda n=20: list(GW3.recs.values()))
    def call(self, tool, args, actor, errand=False):
        if tool == "job_run":
            f.journal.add(actor, "jobs.run", True, "Запущено завдання «Копія»"); return {"status": "ok", "result": "ok"}
        f.journal.add(actor, "mcp.request", True, "Запит"); return {"status": "approval_required", "approval_id": "ap_1"}
    def decide(self, rid, approve, by, always=False, minutes=None):
        f.journal.add(by, "mcp.approve", True, "Дозволено"); f.journal.add("mcp:Claude Code (дозволив ui)", "failed.ha_call", False, "500", {"title": "Увімкнути", "target": "Лампа", "error": "500"}); return dict(self.recs[rid])
    def describe(self): return {"pending": [], "recent": [], "rules": []}
f.gateway = GW3()
f.chats = _t0.SimpleNamespace(chats={}, by_key=lambda cid, key: _t0.SimpleNamespace(is_errand=lambda: False, meta={}) if (cid, key) == ("c1", "k1") else None)
def tool_(name, **h): return shut.post("/api/agent/mcp", headers={**AG, **h}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {}}})
mine_ = {"x-mozok-chat": "c1", "x-mozok-chat-key": "k1"}
codes_ = [tool_("mozok_job_run", **mine_).status_code, tool_("mozok_ha_call", **mine_).status_code, tool_("mozok_job_run").status_code, tool_("mozok_job_run", **{"x-mozok-chat": "c1", "x-mozok-chat-key": "no"}).status_code]
rows_ = f.journal.tail(10)[::-1]
check("journal: the row knows its conversation, a call from outside has none, a wrong key is refused", codes_ == [200, 200, 200, 401] and [x["params"].get("chat") for x in rows_] == ["c1", "c1", None])
check("journal: an approved action that failed leaves a row with the conversation and the request", shut.post("/api/v1/approvals/ap_1", headers=H, json={"approve": True}).status_code == 200
      and (lambda x: (x["action"], x["ok"], x["params"]["chat"], x["params"]["approval"], x["params"]["error"]))(f.journal.tail(1)[0]) == ("failed.ha_call", False, "c1", "ap_1", "500"))
f.journal.add("mcp:Codex", "jobs.run", True, "підробка", {"chat": "victim", "approval": "ap_other", "x": 1})
check("journal: an agent cannot name a conversation or a request itself", f.journal.tail(1)[0]["params"] == {"x": 1})
f.journal.add("ui", "jobs.run", True, "власник")
check("journal: the owner's later rows carry nothing of it", f.journal.tail(1)[0]["params"] == {})
g_ = {g["kind"]: g for g in shut.get("/api/v1/agents/log", headers=H).json()["week"]}
check("the log shows it with the request", g_["devices"]["failed"] == 1 and g_["devices"]["items"][0]["request"]["summary"] == "світло" and g_["jobs"]["n"] == 3)
f.gateway, f.journal, f.chats = keep_
check("read routes: no token → 401 with a hint, on every one of them", all(shut.get(p).status_code == 401 and "agent_token" in shut.get(p).json()["hint"] for p in V0))
check("read routes: a wrong or empty token is refused too", all(shut.get("/status", headers={"Authorization": h}).status_code == 401 for h in ("Bearer x", "Bearer ", "Basic abc", ""))
      and shut.get("/status?token=nope").status_code == 401)
check("read routes: the agents' token opens them", all(shut.get(p, headers=AG).status_code == 200 for p in V0) and shut.get("/status", headers=AG).json() == {"s": 1})
check("read routes: the shell token opens them as well", shut.get("/telemetry", headers=H).json() == {"t": 1})
check("health stays open: it only says alive and that it is Mozok", shut.get("/health").status_code == 200 and shut.get("/health").json() == {"status": "ok", "app": "mozok"})
check("the agents' token still opens nothing of the window's API", shut.get("/api/v1/state", headers=AG).status_code == 401)
class _Log:
    def __init__(self): self.rows = []
    def warning(self, m, *a): self.rows.append(m % a)
    info = warning
lg = _Log()
soft = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() + 3600, log=lg), base_url="http://127.0.0.1:8787")
check("grace period: a request without a token still passes", soft.get("/status").json() == {"s": 1} and soft.get("/status").status_code == 200)
check("grace period: it is logged once per route, not on every request, and never for a request with a token",
      len(lg.rows) == 1 and "/status" in lg.rows[0] and soft.get("/telemetry").status_code == 200 and len(lg.rows) == 2
      and soft.get("/behavior", headers=AG).status_code == 200 and len(lg.rows) == 2)
over = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() - 1, log=lg), base_url="http://127.0.0.1:8787")
check("grace period over: closed", over.get("/status").status_code == 401 and len(lg.rows) == 2)
check("read routes: HEAD and the agents' token in the address are refused as well", shut.head("/status").status_code == 401
      and shut.get("/status?token=" + AG["Authorization"][7:]).status_code == 401)
class _Jr:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)
keep_j = getattr(f, "journal", None); f.journal = _Jr(); lg2 = _Log()
soft2 = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() + 6 * 86400, log=lg2), base_url="http://127.0.0.1:8787")
real_time = _t.time; soft2.get("/status"); soft2.get("/status")
check("grace period: the owner sees it in the journal, once", len(f.journal.rows) == 1 and f.journal.rows[0][1] == "api.open_read" and "/status" in f.journal.rows[0][3]
      and i18n_mod.tr(f.journal.rows[0][3], "en").startswith("Request /status came without a token"))
http_api.time.time = lambda: real_time() + 1800; soft2.get("/status"); half = len(lg2.rows)
http_api.time.time = lambda: real_time() + 90000
r_day = soft2.get("/status"); day = (len(lg2.rows), len(f.journal.rows))
http_api.time.time = lambda: real_time() + 7 * 86400
r_late = soft2.get("/status"); http_api.time.time = real_time
check("grace period: no second warning within a day, one more a day later, and a refusal once the period is over",
      half == 1 and r_day.status_code == 200 and day == (2, 2) and r_late.status_code == 401 and len(lg2.rows) == 2)
f.journal = keep_j
for bad in ("nan", "inf", "-inf", "1e999", "soon", ""):
    odd = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=float(bad) if bad not in ("soon", "") else 0.0, log=lg), base_url="http://127.0.0.1:8787")
    check("an odd deadline (%s) never opens the routes" % bad, odd.get("/status").status_code == 401)
check("a deadline further than a week away is not believed either", TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() + 30 * 86400, log=lg),
                                                                             base_url="http://127.0.0.1:8787").get("/status").status_code == 401)
# файл періоду: порядок запуску як у справжньому ядрі — спершу період, потім токени
import subprocess as _sp, json as _js
probe = ("import sys, json, pathlib, tempfile, os\n"
         "d = tempfile.mkdtemp(); os.environ['MOZOK_DATA'] = d\n"
         "sys.path.insert(0, sys.argv[1])\n"
         "from aihome_cc import paths\n"
         "from aihome_cc.adapters import http_api\n"
         "import aihome_cc.core as core, inspect\n"
         "src = inspect.getsource(core.AppCore.__init__)\n"
         "first = http_api.open_read_until(); http_api.load_token()\n"
         "again = http_api.open_read_until()\n"
         "print(json.dumps({'order': src.index('open_read_until()') < src.index('load_token()'), 'first': first, 'again': again,\n"
         "                  'file': (paths.STATE / 'open_read_until').read_text()}))\n")
out = _sp.run([sys.executable, "-X", "utf8", "-c", probe, str(pathlib.Path(__file__).resolve().parents[1])], capture_output=True, text=True, timeout=60)
got = _js.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else {}
check("a new install gets no grace period, in the real start order and after its tokens appear: %s" % (out.stderr[-300:] if not got else ""),
      got.get("order") is True and got.get("first") == 0.0 and got.get("again") == 0.0 and got.get("file") == "0")
NOW = 1_000_000.0; WEEK = http_api.OPEN_READ_DAYS * 86400
def gdir(*names):
    d = pathlib.Path(_tf.mkdtemp())
    for n in names: (d / n).write_text("x")
    return d / "open_read_until"
gf = gdir()
check("no tokens in the state folder → new install → closed, and it is written down", http_api.open_read_until(gf, now=lambda: NOW) == 0.0 and gf.read_text() == "0")
gf2 = gdir("api_token")
first = http_api.open_read_until(gf2, now=lambda: NOW)
check("an existing install gets a week from the first start of the new core", first == NOW + WEEK)
check("the agents' token alone also marks an existing install (the shell token may have been rotated)", http_api.open_read_until(gdir("agent_token"), now=lambda: NOW) == NOW + WEEK)
check("restarts do not extend it, and it ends", http_api.open_read_until(gf2, now=lambda: NOW + 86400) == first and http_api.open_read_until(gf2, now=lambda: NOW + WEEK + 5) == first < NOW + WEEK + 5)
gf2.write_text(str(NOW + WEEK + 900))
check("a date past the week is refused too", http_api.open_read_until(gf2, now=lambda: NOW) == 0.0)
gf2.write_text(str(NOW + WEEK + 120))
check("a couple of minutes of clock correction do not cancel the period", http_api.open_read_until(gf2, now=lambda: NOW) == NOW + WEEK + 120)
for bad in ("99999999999", "inf", "1e999", "nan", "soon", ""):
    gf2.write_text(bad)
    check("a damaged or hand-edited file (%r) means closed, on every start" % bad, http_api.open_read_until(gf2, now=lambda: NOW) == 0.0
          and http_api.open_read_until(gf2, now=lambda: NOW + 3 * WEEK) == 0.0)
from aihome_cc import agent_guard as _ag
check("agents are kept away from the deadline file like from the tokens", "open_read_until" in _ag.STATE_FILES)

# сервер MCP для агентів справді надсилає токен (без нього після переходу він лишився б без стану дому)
import importlib.util as _iu
if _iu.find_spec("mcp") is None:
    print("the mcp package is not installed: the MCP server check is skipped")
else:
    import http.server, os as _os, threading as _th, importlib
    seen = []; answer = [200]
    class _Hd(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(answer[0]); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b'{"ok": 1}')
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Hd); _th.Thread(target=srv.serve_forever, daemon=True).start()
    _os.environ["AIHOME_CORE_URL"] = "http://127.0.0.1:%d" % srv.server_address[1]
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    ms = importlib.import_module("mcp_server")
    try:
        check("the agents' MCP server reads the home state with the agents' token", ms._get("/status") == {"ok": 1} and seen == [("/status", AG["Authorization"])])
        answer[0] = 401
        e401 = ms._get("/status")["error"]
        check("a refused token is explained as such, not as a dead core", "не прийняло токен" in e401 and "недоступне" not in e401)
        real = ms._TOKEN_FILE; td = pathlib.Path(_tf.mkdtemp())
        ms._TOKEN_FILE = str(td / "none")
        check("a missing token file is named", "немає токена агентів" in ms._get("/status")["error"] and "MOZOK_DATA" in ms._get("/status")["error"])
        SECRET = "S3CRETtokenS3CRETtokenS3CRETtokenS3CRET"
        for name, raw in (("bom", b"\xef\xbb\xbf" + SECRET.encode()), ("newline", (SECRET[:20] + "\n" + SECRET[20:]).encode()), ("utf16", SECRET.encode("utf-16"))):
            (td / name).write_bytes(raw); ms._TOKEN_FILE = str(td / name)
            for res in (ms._get("/status"), ms._call("x", {})):
                txt = _js.dumps(res, ensure_ascii=False)
                check("a damaged token file (%s) never puts the token into the error text" % name, "пошкоджено" in txt and "S3CRET" not in txt and SECRET[:20] not in txt)
        ms._TOKEN_FILE = real
        srv.shutdown(); srv.server_close(); n_seen = len(seen)
        dead = ms._get("/status")["error"]
        check("a dead core is said plainly, without the token", "недоступне" in dead and AG["Authorization"][7:] not in dead and len(seen) == n_seen)
    finally:
        srv.shutdown(); srv.server_close()

# ---- AH-287: печатка сеансів пристроїв і налаштувань доступу ----
from aihome_cc import seal as sl
class Ring:
    def __init__(self): self.d = {}; self.down = False
    def get_password(self, s, u):
        if self.down: raise RuntimeError("no keyring")
        return self.d.get((s, u))
    def set_password(self, s, u, v):
        if self.down: raise RuntimeError("no keyring")
        self.d[(s, u)] = v
sd = pathlib.Path(tempfile.mkdtemp()); sf, ssf = sd / "s.json", sd / "ss.json"
ring = Ring()
def sw(r=ring): return WebAccess(log, sf, ssf, clock=lambda: now[0], seal=sl.Seal(None, lambda: r, "T", home="h"))
def pair_one(x, level="full", name="Телефон"):
    return x.pair(x.new_code(level)["code"], name, "192.168.1.9")[0]
# файли з версії без печатки: приймаються один раз
plain = WebAccess(log, sf, ssf, clock=lambda: now[0]); plain.configure(enabled=True); old_tok = pair_one(plain)
before = ssf.read_text(encoding="utf-8")
s1 = sw()
check("seal: sessions and settings from a version without the seal are kept and sealed once", s1.enabled and s1.auth(old_tok) is not None and s1.changed == []
      and sorted(a for a, _, _ in s1.notes) == ["web.seal", "web.seal"] and sw().notes == [])
check("seal: the files look as they did, an older core still reads them", isinstance(json.loads(ssf.read_text(encoding="utf-8")), list) and set(json.loads(sf.read_text(encoding="utf-8"))) == {"enabled", "port", "default_level"})
tok2 = pair_one(s1, "act", "Планшет")
check("seal: pairing and a level change leave a file the next start accepts", sw().auth(tok2)["level"] == "act" and (s1.set_level(s1.describe()["sessions"][0]["id"], "view"), sw().changed)[1] == [])
tok_gone = pair_one(s1, "view", "Зайвий"); s1.revoke(next(x["id"] for x in s1.describe()["sessions"] if x["name"] == "Зайвий"))
check("seal: so does a revoke", sw().changed == [] and sw().auth(tok_gone) is None and sw().auth(tok2) is not None)
now[0] += 400; s1.auth(old_tok, "192.168.1.77")
check("seal: 'last seen' and the address are outside the seal", sw().changed == [] and ring.d and json.loads(ssf.read_text(encoding="utf-8"))[0]["ip"] in ("192.168.1.77", "192.168.1.9"))
# дописаний сеанс: програма на цьому комп'ютері хоче повний контроль через мережевий порт
good = ssf.read_text(encoding="utf-8")
rows = json.loads(good); mine = "attacker-key"
rows.append({"id": "evil01", "hash": wa._hash(mine), "name": "x", "created": now[0], "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True})
ssf.write_text(json.dumps(rows), encoding="utf-8")
bad = sw()
check("seal: a session written into the file by hand opens nothing, and neither do the others", bad.auth(mine) is None and bad.auth(old_tok) is None and bad.auth(tok2) is None
      and bad.changed == ["sessions"] and bad.describe()["changed"] == ["sessions"] and bad.describe()["sessions"] == [])
check("seal: the owner is told in the journal", [a for a, k, _ in bad.notes if not k] == ["web.unsigned"] and "заново" in bad.notes[0][2])
check("seal: it stays so across restarts until the owner pairs a device", sw().changed == ["sessions"])
rows[0]["level"], rows[0]["can_act"] = "full", True; ssf.write_text(json.dumps(rows[:-1]), encoding="utf-8")
check("seal: raising a level in the file is a change too", sw().changed == ["sessions"] and sw().auth(old_tok) is None)
ssf.write_text(before, encoding="utf-8")
check("seal: an older copy of the file (a backup) is a change", sw().changed == ["sessions"])
ssf.write_text("{not json", encoding="utf-8")
check("seal: an unreadable file is a change, not an empty list", sw().changed == ["sessions"])
ssf.unlink()
check("seal: a deleted file is a change", sw().changed == ["sessions"])
ssf.write_text(good, encoding="utf-8")
check("seal: the very file Mozok wrote last is accepted again", sw().changed == [] and sw().auth(tok2) is not None)
ssf.write_text(json.dumps(rows), encoding="utf-8"); back = sw(); tok3 = pair_one(back, "view", "Новий")
check("seal: pairing a device anew clears the mark and only that device is in", back.changed == [] and [x["name"] for x in back.describe()["sessions"]] == ["Новий"]
      and sw().changed == [] and sw().auth(tok3) is not None and sw().auth(mine) is None)
# налаштування: «увімкнено», дописане у файл
off = sw(); off.configure(enabled=False)
sf.write_text(json.dumps({"enabled": True, "port": 8788, "default_level": "full"}), encoding="utf-8")
flip = sw()
check("seal: access switched on in the file by hand stays off", not flip.enabled and flip.changed == ["settings"] and flip.auth(tok3) is None and [a for a, k, _ in flip.notes if not k] == ["web.unsigned"])
flip.configure(enabled=True)
check("seal: the owner switching it on in the window settles it", flip.changed == [] and sw().enabled and sw().changed == [])
# сховище паролів
ring.down = True
dn = sw()
check("seal: with the password store down from the start the files are read as before", dn.enabled and dn.changed == [] and dn.auth(tok3) is not None)
ring.down = False; live = sw(); n_before = len(live.describe()["sessions"]); ring.down = True
try: live.pair(live._code["code"] if live._code else "000000", "x", "192.168.1.9"); refused = False
except WebAccessError: refused = True
ring.down = False; code = live.new_code("view")["code"]; ring.down = True
try: live.pair(code, "Ще один", "192.168.1.9"); took = True
except WebAccessError as e: took = False; said = str(e)
check("seal: the store vanishing mid-run refuses the change and nothing half-written is left", refused and not took and "Сховище" in said and len(live.describe()["sessions"]) == n_before)
ring.down = False
check("seal: and the next start still accepts the file", sw().changed == [] and len(sw().describe()["sessions"]) == n_before)
keep = ssf.read_text(encoding="utf-8"); ro = sw(); sid9 = ro.describe()["sessions"][0]["id"]
real_save = wa._save
def no_disk(path, data):
    if path == ssf: raise OSError("disk")
    real_save(path, data)
wa._save = no_disk
try: ro.revoke(sid9); held = False
except OSError: held = True
wa._save = real_save
check("seal: a write that failed after the store took the new seal leaves a file the next start accepts", held and len(ro.describe()["sessions"]) == n_before
      and ssf.read_text(encoding="utf-8") == keep and sw().changed == [])
r2 = Ring(); fresh_dir = pathlib.Path(tempfile.mkdtemp()); f1, f2 = fresh_dir / "s.json", fresh_dir / "ss.json"
def nw(): return WebAccess(log, f1, f2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r2, "T", home="h2"))
n0 = nw()
check("seal: a new install has nothing to complain about and creates no files", n0.changed == [] and n0.notes == [] and not n0.enabled and not f1.exists() and not f2.exists())
# рецензія: файл, якого ніколи не було, не можна підкласти «як зі старої версії»
f1.write_text(json.dumps({"enabled": True, "port": 8788, "default_level": "full"}), encoding="utf-8")
f2.write_text(json.dumps([{"id": "evil02", "hash": wa._hash(mine), "name": "x", "created": 1, "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True}]), encoding="utf-8")
planted = nw()
check("seal: files planted where none existed (access never switched on) open nothing", not planted.enabled and planted.auth(mine) is None and sorted(planted.changed) == ["sessions", "settings"]
      and not any(k for _, k, _ in planted.notes))
f1.unlink(); f2.unlink(); on = nw(); on.configure(enabled=True)
f2.write_text(json.dumps([{"id": "evil03", "hash": wa._hash(mine), "name": "x", "created": 1, "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True}]), encoding="utf-8")
check("seal: access on but no device ever paired: a planted sessions file opens nothing", nw().enabled and nw().auth(mine) is None and nw().changed == ["sessions"])
# власник прочитав і лишає, як є: позначка зникає без під'єднання пристрою
seen = nw(); seen.accept("sessions")
check("seal: the owner can dismiss the mark, and the planted session stays out", seen.changed == [] and nw().changed == [] and nw().auth(mine) is None and nw().describe()["sessions"] == [])
one = pair_one(seen, "view")
f1.write_text(json.dumps({"enabled": True, "port": 9999, "default_level": "full"}), encoding="utf-8")
tam = nw()
check("seal: changed settings give neither the port nor the proposed level", tam.changed == ["settings"] and tam.port == 8788 and tam.describe()["default_level"] == "view" and not tam.enabled)
tam.accept("settings")
check("seal: dismissing the settings mark leaves access off and the paired device known", nw().changed == [] and not nw().enabled and nw().port == 8788 and len(nw().describe()["sessions"]) == 1)
# рецензія: давно не бачений пристрій прибрано лише з пам'яті, далі запис не вдався — живий пристрій не має втратити доступ
live2 = nw(); live2.configure(enabled=True); t_old = pair_one(live2, "view", "Давній"); t_new = pair_one(live2, "view", "Живий")
now[0] += 89 * 86400; live2.auth(t_new, "192.168.1.9"); now[0] += 2 * 86400
on_disk = {x["name"] for x in json.loads(f2.read_text(encoding="utf-8"))}
live2 = nw(); live2.describe()                              # давнього прибрано з пам'яті, на диску він іще лежить
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == f2 else real_save(path, data)
now[0] += 400; got = live2.auth(t_new, "192.168.1.9")
wa._save = real_save
check("seal: an idle prune followed by a failed write does not lock the live device out", "Давній" in on_disk and got is not None and nw().changed == [] and nw().auth(t_new) is not None and nw().auth(t_old) is None)
# рецензія (другий прохід): «востаннє бачили», підправлене у файлі, не повертає давно не бачений сеанс
rows = json.loads(f2.read_text(encoding="utf-8"))
for x_ in rows:
    if x_["name"] == "Давній": x_["seen"] = now[0]
keep_ss = f2.read_text(encoding="utf-8"); f2.write_text(json.dumps(rows), encoding="utf-8")
check("seal: a «last seen» edited in the file is a change: the stale session does not come back", nw().changed == ["sessions"] and nw().auth(t_old) is None)
f2.write_text(keep_ss, encoding="utf-8"); check("…and the untouched file is still fine", nw().changed == [] and nw().auth(t_new) is not None)
# файл, запечатаний першою збіркою з печаткою (без доби), приймається один раз і перепечатується
r10 = Ring(); d10 = pathlib.Path(tempfile.mkdtemp()); k1, k2 = d10 / "s.json", d10 / "ss.json"
def w10(): return WebAccess(log, k1, k2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r10, "T", home="h10"))
e10 = w10(); e10.configure(enabled=True); t10 = pair_one(e10, "full")
sl.Seal(None, lambda: r10, "T", home="h10").stamp(wa.SEAL_SESSIONS, wa._sessions_payload(json.loads(k2.read_text(encoding="utf-8")), legacy=True))
up = w10()
check("seal: a sessions file sealed in the earlier shape keeps its devices", up.changed == [] and up.auth(t10) is not None and w10().changed == [])
rows10 = json.loads(k2.read_text(encoding="utf-8")); rows10[0]["seen"] = now[0] - 5 * 86400; k2.write_text(json.dumps(rows10), encoding="utf-8")
check("…and after that the earlier shape no longer passes", w10().changed == ["sessions"])
# рецензія (другий прохід): файл із версії без печатки з рядком проміжної версії, і перший запис не вдався — пристрої лишаються
r9 = Ring(); d9 = pathlib.Path(tempfile.mkdtemp()); h1, h2 = d9 / "s.json", d9 / "ss.json"
h1.write_text(json.dumps({"enabled": True, "port": 8788}), encoding="utf-8")
h2.write_text(json.dumps([{"id": "old001", "hash": wa._hash(mine), "name": "Планшет", "created": 1, "seen": now[0], "ip": "192.168.1.7", "level": "act", "can_act": True}]), encoding="utf-8")
def w9(): return WebAccess(log, h1, h2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r9, "T", home="h9"))
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == h2 else real_save(path, data)
first = w9(); first_ok = first.auth(mine) is not None
wa._save = real_save
check("seal: adopting an older file whose tidy-up write failed still leaves it accepted next time", first_ok and w9().changed == [] and w9().auth(mine)["level"] == "act")
# рецензія: перший у житті запис не вдався — це не «змінено не через Mozok»
r5 = Ring(); d5 = pathlib.Path(tempfile.mkdtemp()); g1, g2 = d5 / "s.json", d5 / "ss.json"
def w5(): return WebAccess(log, g1, g2, clock=lambda: now[0], seal=sl.Seal(None, lambda: r5, "T", home="h5"))
x5 = w5(); x5.configure(enabled=True); code5 = x5.new_code("view")["code"]
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == g2 else real_save(path, data)
try: x5.pair(code5, "П", "192.168.1.9"); first_failed = False
except OSError: first_failed = True
wa._save = real_save
check("seal: a failed first-ever write is not a change, and the code still works", first_failed and w5().changed == [] and x5.pair(code5, "П", "192.168.1.9")[1]["level"] == "view" and w5().changed == [])
# мережевий застосунок: невдалий запис — зрозуміла відповідь, а не збій
f.web = x5; app5 = http_api.build_app(f, "SHELLTOKEN" * 4, lan=True); c5 = TestClient(app5, base_url="http://192.168.1.2:8790", client=("192.168.1.50", 5555))
code6 = x5.new_code("view")["code"]
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == g2 else real_save(path, data)
resp = c5.post("/api/v1/web/pair", json={"code": code6, "name": "Т"})
wa._save = real_save
check("a failed write while pairing is a plain 503, and the same code pairs afterwards", resp.status_code == 503 and "error" in resp.json() and c5.post("/api/v1/web/pair", json={"code": code6, "name": "Т"}).status_code == 200)
# вікно: «переглянуто» для файлів, змінених не через Mozok, і зрозуміла відповідь, коли запис не вдався
f2.write_text(json.dumps([{"id": "evil04", "hash": wa._hash(mine), "name": "x", "created": 1, "seen": now[0], "ip": "127.0.0.1", "level": "full", "can_act": True}]), encoding="utf-8")
f.web = la7_web = nw(); la7 = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4), base_url="http://127.0.0.1:8787")
check("window: the mark is visible in the answer", la7.get("/api/v1/web", headers=H).json()["changed"] == ["sessions"])
wa._save = lambda path, data: (_ for _ in ()).throw(OSError("disk")) if path == f2 else real_save(path, data)
r503 = la7.post("/api/v1/web", json={"accept": "sessions"}, headers=H)
wa._save = real_save
check("window: accepting with a failed write is a 503 and the mark stays", r503.status_code == 503 and la7.get("/api/v1/web", headers=H).json()["changed"] == ["sessions"])
racc = la7.post("/api/v1/web", json={"accept": "sessions"}, headers=H)
check("window: accepting clears the mark, lets nobody in and needs the owner", racc.status_code == 200 and racc.json()["changed"] == [] and nw().auth(mine) is None
      and la7.post("/api/v1/web", json={"accept": "sessions"}).status_code == 401 and la7.post("/api/v1/web", json={"accept": "x"}, headers=H).status_code == 400)
class GW2(GW):
    fail = True; seen = []
    def accept_rules(self, by):
        if self.fail: raise OSError("disk")
        self.seen.append(by)
    def revoke(self, key, by): raise OSError("disk")
    def rule_errands(self, key, on, by): raise OSError("disk")
f.gateway = GW2()
check("window: a permissions change that could not be written is a 503, not a crash",
      [la7.post("/api/v1/approvals/rules", json=b, headers=H).status_code for b in ({"accept": True}, {"revoke": "k"}, {"key": "k", "errands": True})] == [503, 503, 503])
GW2.fail = False
x5.configure(enabled=True); f.web = x5; lan8 = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, lan=True), base_url="http://192.168.1.2:8790", client=("192.168.1.51", 5555))
paired8 = lan8.post("/api/v1/web/pair", json={"code": x5.new_code("full")["code"], "name": "Повний"})
far = lan8.post("/api/v1/approvals/rules", json={"accept": True})
check("only the window clears the permissions mark: a paired device with the full level is refused", paired8.status_code == 200 and far.status_code == 403 and far.json().get("code") == "local_only" and GW2.seen == []
      and lan8.post("/api/v1/web", json={"accept": "sessions"}).status_code == 403)
f.web = la7_web
check("window: accepting the permissions file reaches the gateway", la7.post("/api/v1/approvals/rules", json={"accept": True}, headers=H).status_code == 200 and len(GW2.seen) == 1)
f.gateway = GW(); f.web = w

print(f"{ok} ok, {fail} fail")
