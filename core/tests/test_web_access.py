"""Тести доступу з мережі: реєстр сеансів і мережевий застосунок (на заглушках, без ядра)."""
import sys, pathlib, tempfile, logging, json
import _env  # noqa: F401 — ізольована тека даних
from _web_core import GW, H, Net, Ops, decided, fake, log, now
from aihome_cc import i18n
from aihome_cc.web_access import WebAccess, WebAccessError, is_private
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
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
f = fake(w)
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
check("view only blocks job", c.post("/api/v1/jobs/j1", json={"run": True}).status_code == 403 and c.post("/api/v1/unknown", json={"id": "x"}).status_code == 403)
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
async def find(probe, wait=10):
    with so.socket(so.AF_INET, so.SOCK_DGRAM) as free: free.bind(("0.0.0.0", 0)); listen = free.getsockname()[1]      # вільний: набір ганяють і кілька сесій водночас
    tr = await discovery.start(8790, listen)
    s = so.socket(so.AF_INET, so.SOCK_DGRAM); s.setblocking(False); s.bind(("127.0.0.1", 0))
    try:
        s.sendto(probe, ("127.0.0.1", listen))
        return json.loads(await asyncio.wait_for(asyncio.get_running_loop().sock_recv(s, 2000), wait))
    except asyncio.TimeoutError: return None
    finally: s.close(); tr.close()
got = asyncio.run(find(discovery.PROBE))
check("discover answers", got and got["port"] == 8790 and got["product"] == "mozok")
check("discover ignores noise", asyncio.run(find(b"hello", 1)) is None)
class T:
    sent = []
    def sendto(self, d, a): self.sent.append(a)
r_ = discovery.Responder(1); r_.connection_made(T()); r_.datagram_received(discovery.PROBE, ("8.8.8.8", 1)); check("discover private only", not T.sent)

print(f"{ok} ok, {fail} fail")
