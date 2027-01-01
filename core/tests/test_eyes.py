"""Очі агента (AH-230). HA — заступник на 127.0.0.1; браузер справжній (невидимий Edge), вікно — чуже власне, не Mozok."""
import base64, http.server, json, logging, pathlib, struct, sys, tempfile, threading, time, types, urllib.error, zlib
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_gateway as gw, agent_roles as ro, eyes, eyes_browser, home, i18n, mcp_http as mh

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part="", **k):
    try: fn(*a, **k)
    except (eyes.EyesError, gw.GatewayError) as e: return part in str(e) or print("  текст:", e) or False
    return False

KEY = "ab" * 32
JPEG = b"\xff\xd8\xff" + b"0" * 500
SEEN = []
PAGE = """<!doctype html><meta name="viewport" content="width=device-width"><title>x</title><body style="margin:0"><script>
fetch('/told?'+(localStorage.getItem('hassTokens')?'key':'none')+'&'+location.pathname);
if(location.pathname==='/lovelace/alert')setTimeout(()=>alert('x'),500);
if(location.pathname==='/lovelace/storm')setTimeout(()=>{for(;;)alert('x')},500);
if(location.pathname!=='/never')setTimeout(()=>{const r=document.createElement('home-assistant');document.body.append(r);const s=r.attachShadow({mode:'open'});
s.innerHTML='<hui-view style="display:block;height:'+(location.pathname==='/lovelace/tall'?2000:300)+'px;background:linear-gradient(red,blue)">x</hui-view><iframe src="http://127.0.0.1:PORT2/frame"></iframe>'},300)</script>"""
class Ha(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        SEEN.append((self.server.server_port, self.path, self.headers.get("Authorization")))
        body, kind = PAGE.replace("PORT2", str(other.server_port)).encode(), "text/html"
        if self.path.startswith("/api/camera_proxy/camera.yard"): body, kind = JPEG, "image/jpeg"
        elif self.path.startswith("/api/camera_proxy/camera.odd"): body = b"<html>"
        elif self.path.startswith("/api/camera_proxy/camera.moved"):
            self.send_response(302); self.send_header("Location", f"http://127.0.0.1:{other.server_port}/stolen"); self.end_headers(); return
        elif self.path.startswith("/api/camera_proxy"): self.send_response(500); self.end_headers(); return
        elif self.path == "/api/": body, kind = b"{}", "application/json"
        elif self.path.startswith("/told"): body = b""
        self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
main, other = (http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ha) for _ in range(2))
for srv in (main, other): threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{main.server_port}"
def st(e, state="idle", **a): return {"entity_id": e, "state": state, "attributes": a}
class Link:
    rows = [st("camera.yard", friendly_name="Двір", access_token=KEY), st("camera.off", "unavailable"), st("camera.odd"), st("camera.moved"), st("camera.bad"), st("light.a", "on")]
    def states(self, age=20): return self.rows
    def ws(self, *c): return [{"lovelace": {"component_name": "lovelace", "title": None}, "never": {"component_name": "lovelace", "title": "Ніколи"}, "config": {"component_name": "config"}}]
    def _with_token(self, call, timeout): return call(URL, "TOKEN")
eyes.link = Link()
rows = []
fac = types.SimpleNamespace(journal=types.SimpleNamespace(add=lambda *a, **k: rows.append(a)), config=types.SimpleNamespace(get=lambda k, d=None: d), telegram=None)
tmp = pathlib.Path(tempfile.mkdtemp())
tempfile.tempdir = str(tmp)      # теки браузера — лише наші: поруч можуть іти тести іншої копії коду чи справжній Mozok
G = gw.AgentGateway(fac, logging.getLogger("t"), approvals=gw.Approvals(tmp / "a.json"), rules=gw.Rules(tmp / "r.json")); G._effects = lambda *a: []
fac.gateway = G
def rpc(name, _g=None, _who="mcp:t", **a): return mh.handle(_g or G, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "mozok_" + name, "arguments": a}}, _who, sleep=lambda s: None)["result"]
def data(r): return json.loads(r["content"][0]["text"])
def pics(r): return [c for c in r["content"] if c["type"] == "image"]

from aihome_cc.actions import ORIGIN
from aihome_cc.adapters.http_api import _FromChat
from aihome_cc.approval_origin import origin_of
def allow(rid):
    mark = ORIGIN.set(origin_of(G.approvals, rid))      # так вирішує вікно (approval_post)
    try: return G.decide(rid, True, "власник")
    finally: ORIGIN.reset(mark)

# ---- камера: лише з дозволу, зображення — у відповіді, на диску — ні ----
r = rpc("camera_look", entity="camera.yard"); rid = data(r)["approval_id"]
check("a frame is a request first, and the camera is not touched", data(r)["status"] == "approval_required" and not pics(r) and not SEEN)
p = G.approvals.pending()[0]
check("the request names the camera and says who will see the picture", p["target"] == "Двір (camera.yard)" and "сервіс його моделі" in p["summary"] and p["rule"]["key"] == "camera_look:camera.yard")
check("while it waits there is no picture", not pics(rpc("approval_status", id=rid)))
allow(rid); r = rpc("approval_wait", id=rid, timeout_sec=1)
check("allowed: the picture comes with the state of the request", len(pics(r)) == 1 and base64.b64decode(pics(r)[0]["data"]) == JPEG and pics(r)[0]["mimeType"] == "image/jpeg")
check("…without structuredContent, which would hide it; other answers keep it", "structuredContent" not in r and "structuredContent" in rpc("ha_states"))
check("the picture is not in the request file, the journal has only words", base64.b64encode(JPEG).decode()[:40] not in (tmp / "a.json").read_text(encoding="utf-8") and any(x[1] == "eyes.look" and "camera.yard" in x[3] and "pic_" not in x[3] for x in rows))
check("somebody else with the number of the request gets words only", not pics(rpc("approval_status", _who="mcp:other", id=rid)) and len(pics(rpc("approval_status", id=rid))) == 1)
A, B, W = _FromChat(G, "chat-a"), _FromChat(G, "chat-b"), _FromChat(G, "chat-w", role="watcher")
mine = data(rpc("camera_look", _g=A, entity="camera.yard"))["approval_id"]
allow(mine)
check("a conversation sees its own picture; another one, a watcher and a client of the same name do not", len(pics(rpc("approval_status", _g=A, id=mine))) == 1
      and not pics(rpc("approval_status", _g=B, id=mine)) and not pics(rpc("approval_status", _g=W, id=mine)) and not pics(rpc("approval_status", id=mine)))
# власник вирішив ще до кінця виклику; ядро перезапустилось між запитом і рішенням
quick = []; G._effects = lambda *a: quick.append(G.approvals.pending()[-1]["id"]) or allow(quick[-1]) and []
r = rpc("camera_look", _g=A, entity="camera.yard"); G._effects = lambda *a: []
check("decided while the request is still being made: the conversation gets it, a client of the same name does not", len(pics(rpc("approval_status", _g=A, id=quick[0]))) == 1 and not pics(rpc("approval_status", id=quick[0])))
late = data(rpc("camera_look", _g=A, entity="camera.yard"))["approval_id"]
G = fac.gateway = gw.AgentGateway(fac, logging.getLogger("t"), approvals=gw.Approvals(tmp / "a.json"), rules=gw.Rules(tmp / "r.json")); G._effects = lambda *a: []; allow(late)
A, B, W = _FromChat(G, "chat-a"), _FromChat(G, "chat-b"), _FromChat(G, "chat-w", role="watcher"); r = rpc("approval_status", id=late, _g=G)
check("the same after a restart of the core; the other is told why", len(pics(rpc("approval_status", _g=A, id=late))) == 1 and not pics(r) and any(c.get("text") == eyes.NOT_YOURS for c in r["content"]))
x, y = (data(rpc("camera_look", _g=g, entity="camera.yard"))["approval_id"] for g in (A, B)); allow(x); allow(y)
check("two conversations that ask for the same are two requests, each with its own picture", x != y and pics(rpc("approval_status", _g=A, id=x)) and pics(rpc("approval_status", _g=B, id=y)) and not pics(rpc("approval_status", _g=B, id=x)))
with_chat = lambda c: (ORIGIN.set({"chat": c}), G.approvals.request("x", "restart", {"target": "z"}, "t", "z", "s", "r")[0]["id"])[1]      # noqa: E731
check("any other action asked for by two conversations stays one request", with_chat("chat-a") == with_chat("chat-b")); ORIGIN.set(None); G.approvals._items.pop()
del G.approvals._items[-1]["chat"]; check("a request of an older version: nobody", eyes._asker.__doc__ and (lambda m: (eyes._asker(fac, "mcp:t"), ORIGIN.reset(m))[0])(ORIGIN.set({"approval": y})) == ("nobody",))
denied = data(rpc("camera_look", entity="camera.yard"))["approval_id"]; n = len(SEEN); G.decide(denied, False, "власник")
check("denied: no picture and no call to the camera", not pics(rpc("approval_status", id=denied)) and len(SEEN) == n)
again = data(rpc("camera_look", entity="camera.yard"))["approval_id"]; G.decide(again, True, "власник", always=True)
r = rpc("camera_look", entity="camera.yard"); check("allowed for good: at once, this camera only", data(r)["status"] == "ok" and pics(r) and data(rpc("camera_look", entity="camera.odd"))["status"] == "approval_required")
check("an errand asks even so", G.call("camera_look", {"entity": "camera.yard"}, "x", errand=True)["status"] == "approval_required")
check("not a camera, none, off", refused(eyes.mcp_plan, fac, "camera_look", {"entity": "light.a"}, part="потрібна камера") and refused(eyes.mcp_plan, fac, "camera_look", {"entity": "camera.none"}, part="немає") and refused(eyes.mcp_plan, fac, "camera_look", {"entity": "camera.off"}, part="недоступна") and refused(eyes.mcp_plan, fac, "camera_look", {"entity": "camera.yard?x=../"}))
check("not a picture, an error", refused(eyes.camera, "camera.odd", part="не зображення") and refused(eyes.camera, "camera.bad", part="500"))
check("a redirect does not take the token elsewhere", refused(eyes.camera, "camera.moved", part="302") and not any(p == other.server_port for p, *_ in SEEN))

# ---- пам'ять зображень ----
clock = [1000.0]; box = eyes.Pictures(lambda: clock[0]); me = ("client", "mcp:t"); a = box.put(JPEG, "image/jpeg", me)
check("kept for a while, then gone", box.get(a, me) and not (clock.__setitem__(0, 1000 + eyes.TTL + 1) or box.get(a, me)))
many = [box.put(JPEG, "image/jpeg", me) for _ in range(eyes.KEEP + 3)]; check("only a few at a time", box.get(many[0], me) is None and box.get(many[-1], me) and len(box._items) == eyes.KEEP)
check("too big", refused(box.put, b"0" * (eyes.MAX_BYTES + 1), "image/png", me, part="завелике"))
pid = eyes.pictures.put(JPEG, "image/jpeg", me)
check("another tool that repeats the number gets no picture", eyes.attach("camera_look", {"result": pid}, "", "mcp:t") and not eyes.attach("mozok_journal", {"result": pid}, "", "mcp:t") and not eyes.attach("camera_look", {"result": ["x"]}, "", "mcp:t") and eyes.attach("camera_look", {"result": "pic_" + "0" * 32}, "", "mcp:t")[0]["type"] == "text")

# ---- ролі, перелік ----
names = lambda role: {t["name"] for t in mh.tool_list(role)}      # noqa: E731
check("roles that change nothing or see only the network have no eyes", all(f"mozok_{t}" in names("") and f"mozok_{t}" not in names("watcher") | names("network") and ro.tool_refusal("watcher", t, False) for t in eyes.MCP_TOOLS))
check("the maker is asked every time", G.call("camera_look", {"entity": "camera.yard"}, "x", role="maker")["status"] == "approval_required")
en = [i18n.tr(x, "en") for x in (p["title"], p["summary"], "Показати агентові дашборд Home Assistant", "Показати агентові вікно Mozok", "вікно на цьому комп'ютері", next(x[3] for x in rows if x[1] == "eyes.look"))]
check("the request reads in English too", not any("а" <= ch <= "я" or ch in "іїє" for s in en for ch in s.replace("Двір", "")))

import ast
def words(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_no" and isinstance(n.args[0], ast.Constant): yield n.args[0].value
said = [x for x in words(ast.parse(pathlib.Path(eyes.__file__).read_text(encoding="utf-8"))) if not x.startswith("Параметр")]      # параметри читає лише агент
said += ["Камера camera.off зараз недоступна.", "Камера не віддала кадр (код 500).", "Home Assistant не прийняв вхід Mozok для перегляду дашборда (код 401).", eyes.SENT_BOARD, eyes.SENT_WINDOW, "Зроблено знімок для агента: вікно Mozok"]
bad = [x for x in said if any("а" <= ch <= "я" for ch in i18n.tr(x, "en").lower())]
check("every refusal has English", len(said) > 15 and not bad or print("  ", bad))
keep_platform, sys.platform = sys.platform, "win32"
w = G.call("window_look", {}, "x"); w = G.approvals.get(w["approval_id"])
check("the window is asked for every time", not w.get("rule") and "все, що відкрито" in w["summary"] and refused(G.decide, w["id"], True, "власник", always=True, part="щоразу"))
sys.platform = keep_platform

# ---- дашборд ----
plan = lambda **a: eyes.mcp_plan(fac, "dashboard_look", a)      # noqa: E731
check("the main one by default; a path with a tab", plan()[0] == {"dashboard": "lovelace", "view": "", "size": "wide"} and plan(dashboard="/lovelace/tall", size="phone")[0] == {"dashboard": "lovelace", "view": "tall", "size": "phone"})
check("only dashboards, no other pages of HA", refused(plan, dashboard="config", part="дашборда немає") and refused(plan, dashboard="lovelace", view="../config") and refused(plan, dashboard="auth/authorize") and refused(plan, size="huge"))
def size(jpeg):
    i = 2
    while True:
        k, n = jpeg[i + 1], struct.unpack(">H", jpeg[i + 2:i + 4])[0]
        if 0xC0 <= k <= 0xC3: return struct.unpack(">HH", jpeg[i + 5:i + 9])[::-1]
        i += 2 + n
if eyes.find_browser():
    eyes.SETTLE, SEEN[:] = 0.3, []
    img, mime = eyes.dashboard("lovelace", "tall", "wide")
    told = {p for _, p, _ in SEEN if p.startswith("/told")}
    check("a picture of the whole tab", mime == "image/jpeg" and size(img)[0] == 1280 and size(img)[1] >= 2000)
    check("signed in on the page of HA only: a foreign page inside gets nothing", "/told?key&/lovelace/tall" in told and "/told?none&/frame" in told)
    check("a phone", size(eyes.dashboard("lovelace", "", "phone")[0]) == (412, 900))
    eyes.WAIT_PAGE = 1.5; check("a page that never draws", refused(eyes.dashboard, "never", "", "wide", part="не відкрився"))
    eyes.WAIT_PAGE = 30.0; check("a page with alert()", len(eyes.dashboard("lovelace", "alert", "wide")[0]) > 1000)
    was, eyes.Browser.cmd.__defaults__ = eyes.Browser.cmd.__defaults__, (None, 4); t0 = time.time(); check("a page that never stops with alert() does not hold the call", refused(eyes.dashboard, "lovelace", "storm", "wide") and time.time() - t0 < 25 or print("  ", time.time() - t0)); eyes.Browser.cmd.__defaults__ = was
    keep, eyes.link._with_token = eyes.link._with_token, lambda call, t: (_ for _ in ()).throw(urllib.error.URLError("refused"))
    check("HA is down: that is what the text says", refused(eyes.dashboard, "lovelace", "", "wide", part="Home Assistant не відповідає")); eyes.link._with_token = keep
    for _ in range(40):
        left = list(pathlib.Path(tempfile.gettempdir()).glob(eyes_browser.FOLDER + "*"))
        if not left: break
        time.sleep(0.5)
    check("nothing is left on disk", not left or print("  лишилось:", [str(f)[-60:] for d in left for f in d.rglob("*")][:5]))
else:
    print("Браузера немає: знімок дашборда не перевірено")

# ---- вікно ----
png = eyes.png(2, 2, bytes([1, 2, 3, 0, 4, 5, 6, 0, 7, 8, 9, 0, 10, 11, 12, 0]))
i = png.index(b"IDAT"); raw = zlib.decompress(png[i + 4:i + 4 + struct.unpack(">I", png[i - 4:i])[0]])
check("PNG: right order of colours", raw == bytes([0, 3, 2, 1, 6, 5, 4, 0, 9, 8, 7, 12, 11, 10]))
if sys.platform == "win32": check("no such window", refused(eyes.window, "no-such-program.exe", part="закрите"))
else: check("no window pictures here: refused at once, the owner is not asked", refused(eyes.window, part="лише у Windows") and refused(eyes.mcp_plan, fac, "window_look", {}, part="лише у Windows"))

keep, eyes._window, eyes.GRAB = eyes._window, lambda exe: time.sleep(3), 0.3
check("a hung window does not hold the caller", sys.platform != "win32" or refused(eyes.window, part="не відповідає")); eyes._window = keep

# ---- ключі камер ----
check("a template does not hand over a camera's key", KEY not in eyes.hide_keys(f"x {KEY} /api/camera_proxy/camera.yard?token={KEY}") and "camera.yard" in eyes.hide_keys(f"/api/camera_proxy/camera.yard?token={KEY}"))
check("other text stays as it is", eyes.hide_keys("21.5") == "21.5" and eyes.hide_keys("cd" * 32) == "cd" * 32 and eyes.hide_keys(None) is None)

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
