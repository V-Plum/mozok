"""Власник у браузері (AH-317): бачить усе, що вікно застосунку, а змінює лише після PIN. Перевіряємо кожен маршрут мережевого порту."""
import json, logging, pathlib, re, tempfile, types
import _env  # noqa: F401
from aihome_cc import i18n, owner_access as oa, seal as sl, web_access as wa
from aihome_cc.adapters import http_api, http_base as hb
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1; print("  ok ", name)
    else: fail += 1; print("FAIL", name, extra)

tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
class J:
    def __init__(s): s.rows = []
    def add(s, *a, **k): s.rows.append(a)
    def tail(s, n): return []
class Ring:
    def __init__(s): s.d = {}
    def get_password(s, a, b): return s.d.get((a, b))
    def set_password(s, a, b, v): s.d[(a, b)] = v
    def delete_password(s, a, b): s.d.pop((a, b), None)
oa.SCRYPT = {"n": 2 ** 4, "r": 8, "p": 1}
ring, clock = Ring(), [1000.0]
web = wa.WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: clock[0], seal=sl.Seal(None, lambda: ring, "T", home="o"), need_key=True)
web.configure(True)
own = oa.OwnerAccess(web, log, lambda: ring, clock=lambda: clock[0]); own.set_pin("відро-7")
stops, saved = [], []
f = types.SimpleNamespace(journal=J(), web=web, owner=own, network=None, telegram=None, ops=None, agents=None, chats=None, actions=None,
                          lifecycle=types.SimpleNamespace(closing=None, shutdown=lambda d: stops.append(d)),
                          voice=types.SimpleNamespace(save=lambda b, local: saved.append((b, local)) or {"ok": True}),
                          behavior=types.SimpleNamespace(plan_settings=lambda p: {"risk": "dangerous", "retention": {"now": 30}}, set_settings=lambda *a: {"set": True}),
                          jobs=types.SimpleNamespace(list=lambda: [{"id": "j", "title": "J", "risk": "safe", "kind": "job"}], set_mode=lambda *a: None),
                          gateway=types.SimpleNamespace(accept_rules=lambda a: None, describe=lambda: {"rules": []}))
app = http_api.build_app(f, "SHELL" * 8, lan=True)
def client(): return TestClient(app, base_url="https://192.168.1.10:8788", client=("192.168.1.9", 5000), raise_server_exceptions=False)
def login(c, tok, key): c.cookies.set(hb.COOKIE_TLS, tok, domain="192.168.1.10"); c.headers["X-Mozok-Device"] = key; return c
s = own.invite(); t = own.claim(s, "Laptop", "192.168.1.9", ""); own.answer(t["check"]); tok, sess = own.take(t["ticket"], "k" * 43)
me = login(client(), tok, "k" * 43)
tok2, _ = web.pair(web.new_code("full")["code"], "Tablet", "192.168.1.7", key="q" * 43); guest = login(client(), tok2, "q" * 43)
P = "/api/v1/web/owner/pin"
def code(r): return r.json().get("code") if r.status_code == 403 else None

check("the page knows whose it is", me.get("/api/v1/web/me").json()["owner"] is True and guest.get("/api/v1/web/me").json()["owner"] is False)
# ---- кожен маршрут «лише вікно» ----
local = []
for r in app.routes:
    if hasattr(r, "methods") and r.path.startswith("/api/") and not r.path.endswith("/logout"):
        for m in r.methods - {"HEAD"}:
            url = re.sub(r"\{[^}]+\}", "x1", r.path)
            if code(guest.request(m, url, **({} if m == "GET" else {"json": {}}))) == "local_only": local.append((m, url))
reads, writes = [x for x in local if x[0] == "GET"], [x for x in local if x[0] != "GET" and x[1] != P]
check(f"a device with the full level has no owner's routes ({len(local)})", len(reads) >= 5 and len(writes) >= 20 and ("POST", P) in local, local)
bad = [u for _, u in reads if me.get(u).status_code == 403]; check("the owner reads all of them without the PIN", not bad, bad)
bad = [u for _, u in writes if code(me.post(u, json={})) != "pin"]; check("and changes nothing without it", not bad and not stops, bad)
r = guest.post("/api/v1/web", json={"enabled": False}, headers={"accept-language": "en"}); check("others are told where the owner comes from", "sudo mozok owner" in r.json()["error"] and "owner's device" in r.json()["error"], r.text)

# ---- PIN ----
check("only the owner's device may try the PIN", code(guest.post(P, json={"pin": "відро-7"})) == "local_only" and client().post(P, json={"pin": "відро-7"}).status_code == 401)
r = me.post(P, json={"pin": "wrong!"}); check("a wrong PIN", code(r) == "bad_pin" and r.json()["wait"] == 0 and any("не підійшов" in str(x) for x in f.journal.rows), r.text)
for _ in range(2): r = me.post(P, json={"pin": "wrong!"})
n = len(f.journal.rows); r = me.post(P, json={"pin": "відро-7"})
check("after three the page is told how long to wait, and the journal is not filled", code(r) == "bad_pin" and 0 < r.json()["wait"] <= 31 and len(f.journal.rows) == n, r.text)
clock[0] += 60; r = me.post(P, json={"pin": "відро-7"}); H = {"X-Mozok-Owner": r.json().get("key", "")}
check("the right one gives a key", r.status_code == 200 and len(H["X-Mozok-Owner"]) > 30)
skip = "/api/v1/shutdown"
bad = [u for _, u in writes if u != skip and code(me.post(u, json={}, headers=H)) in ("pin", "local_only")]; check("with it every one of them opens", not bad, bad)
check("the key is of no use to another device", code(guest.post("/api/v1/web", json={"enabled": False}, headers=H)) == "local_only" and web.enabled)
check("nor the wrong key to the owner", code(me.post("/api/v1/web/code", json={}, headers={"X-Mozok-Owner": "x"})) == "pin")
c1 = me.post("/api/v1/web/code", json={"level": "full"}, headers=H).json()["code"]["code"]
check("a pairing code is shown only while the rights are open", me.get("/api/v1/web", headers=H).json()["code"]["code"] == c1 and me.get("/api/v1/web").json()["code"] is None)
pair = {"bot": "@b", "code": "123456", "private": True, "found": None}
f.setup = types.SimpleNamespace(describe=lambda: {"steps": [], "pair": dict(pair)}, telegram=lambda b, a: {"pair": dict(pair)})
f.tg_approve = types.SimpleNamespace(describe=lambda: {"pair": dict(pair)}, set=lambda b, a, lang: {"pair": dict(pair)})
bot = lambda c, u, h={}: c.get(u, headers=h).json()["pair"]
for u in ("/api/v1/setup", "/api/v1/approvals/telegram"):
    check("a bot's code is the owner's with open rights, the wait is no secret: " + u, bot(me, u, H)["code"] == "123456" and bot(me, u) == {**pair, "code": ""})
check("no other device sees it", bot(guest, "/api/v1/setup") == {**pair, "code": ""})
win = TestClient(http_api.build_app(f, "SHELL" * 8), base_url="http://127.0.0.1:8787", client=("127.0.0.1", 5000), headers={"Authorization": "Bearer " + "SHELL" * 8})
sent = lambda h: win.options("/api/v1/setup", headers={"Origin": "http://tauri.localhost", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": h}).status_code
ts = (pathlib.Path(__file__).resolve().parents[2] / "app/src/lib/core.svelte.ts").read_text(encoding="utf8").splitlines()
mine = [l for l in ts if re.search(r'h\["X-Mozok-', l)]      # заголовки, яких CORS не пустить, вікно слати не сміє
bad = [l.strip()[:60] for l in mine if "isWeb" not in l and "deviceKey()" not in l and sent("content-type," + re.search(r"X-Mozok-\w+", l)[0].lower()) != 200]
check("every header the window sends passes the core's CORS, the browser's own ones would not", len(mine) >= 4 and not bad and sent("x-mozok-poll") == 400, bad)
check("the window does", bot(win, "/api/v1/setup")["code"] == "123456")
# ---- те, що іншим доступне частково ----
checks = [("/api/v1/data/collector/settings", {"patch": {"retention_days": 5}, "confirm": "30"}), ("/api/v1/jobs/j", {"mode": "native"}), ("/api/v1/approvals/rules", {"accept": True}), ("/api/v1/voice", {"provider": "x", "key": "secret"})]
for u, b in checks:
    got = [code(guest.post(u, json=b)), code(me.post(u, json=b)), me.post(u, json=b, headers=H).status_code]
    check("the owner's part of " + u, got == ["local_only", "pin", 200], got)
check("the key of a service got through once, the rest of the voice settings is for everyone", [x for x in saved if x[1]] == [({"provider": "x", "key": "secret"}, True)] and guest.post("/api/v1/voice", json={"enabled": True}).status_code == 200 and saved[-1][1] is False, saved)
# ---- чого не можна й з PIN-ом ----
check("no stopping Mozok from a browser, only a restart", me.post(skip, json={"deliberate": True}, headers=H).status_code == 400 and not stops and me.post(skip, json={}, headers=H).status_code == 200 and stops == [False])
check("no plain HTTP and no other port", me.post("/api/v1/web", json={"plain": True}, headers=H).status_code == 400 and me.post("/api/v1/web", json={"port": 9000}, headers=H).status_code == 400 and web.port != 9000)
check("no browser opened on the server", me.post("/api/v1/home/login", json={"url": "http://192.168.1.5:8123"}, headers=H).status_code == 400)
# ---- кінець ----
for _ in range(4): clock[0] += 300; me.get("/api/v1/web", headers=H)
check("a page left open does not keep the rights", code(me.post("/api/v1/web/code", json={}, headers=H)) == "pin")
H = {"X-Mozok-Owner": me.post(P, json={"pin": "відро-7"}).json()["key"]}; Q = {**H, "X-Mozok-Poll": "1"}; got = []
for _ in range(4): clock[0] += 300; got.append(code(me.post("/api/v1/approvals/telegram", json={}, headers=Q)))
check("nor does a page that waits for the bot's code", got == [None, None, None, "pin"], got)
H = {"X-Mozok-Owner": me.post(P, json={"pin": "відро-7"}).json()["key"]}; me.post(P, json={"close": True}); check("closed by hand", code(me.post("/api/v1/web/code", json={}, headers=H)) == "pin")
f.owner = None; check("where there is a window the mark gives nothing", code(me.get("/api/v1/web")) == "local_only" and me.get("/api/v1/web/me").json()["owner"] is False and code(me.post(P, json={"pin": "відро-7"})) == "local_only")
for x in (hb.OWNER_DEVICE, hb.NEED_PIN, "Права власника відкрито PIN-ом", "PIN власника не підійшов", "Перезапуск ядра з пристрою власника"): check("has English: " + x[:30], i18n.tr(x, "en") != x)

print("RESULT", ok, "ok,", fail, "failed"); raise SystemExit(1 if fail else 0)
