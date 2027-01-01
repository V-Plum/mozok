"""Підпис власника (AH-253): токен із файлу дає лише читання, решту — ключ, який має тільки вікно."""
import sys, pathlib, tempfile, json
import _env  # noqa: F401 — ізольована тека даних
from _web_core import H, fake, log, now
from aihome_cc.web_access import WebAccess
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
w = WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: now[0]); w.configure(enabled=True); f = fake(w)
la = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4), base_url="http://127.0.0.1:8787")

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

print(f"{ok} ok, {fail} fail")
