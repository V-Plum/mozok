"""Вхід у Home Assistant через браузер (AH-217) на підробленому HA: код, оновлення токена, відмова, скасування, чужі запити."""
import base64, hashlib, html, http.server, json, logging, socket, threading, time, types, urllib.error, urllib.parse, urllib.request
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import ha_login, home as h, i18n, paths, speech
from aihome_cc.config import Config

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refused(fn, *a, part="", kind=h.HomeError):
    try: fn(*a); return False
    except kind as e: return part in str(e)

class World:
    def __init__(self): self.codes, self.refresh, self.access, self.n, self.calls, self.revoked, self.code, self.expires, self.proof, self.to, self.slow, self.err, self.deny = {}, {}, set(), 0, [], [], None, 1800, None, None, 0, "invalid_grant", False
W = World()
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/manifest.json" and self.server.to: self.send_response(301); self.send_header("Location", self.server.to + self.path); self.send_header("Content-Length", "0"); return self.end_headers()
        if self.path == "/manifest.json": return self.out(200, {"name": "Home Assistant"})
        W.calls.append(self.path)
        if (self.headers.get("Authorization") or "").removeprefix("Bearer ") not in W.access or W.deny and self.path != "/api/config": return self.out(401, {})
        self.out(200, {"/api/config": {"version": "2026.12.3", "components": ["hassio"], "location_name": "Дім"}}.get(self.path, {"message": "ok"}))
    def do_POST(self):
        f = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode())); W.calls.append(self.path)
        assert "Authorization" not in self.headers
        if self.path == "/auth/revoke": W.revoked.append(f["token"]); W.refresh.pop(f["token"], None); return self.out(200, {})
        if W.slow: time.sleep(W.slow)
        if W.code: return self.out(W.code, {"error": W.err})
        def access(): W.n += 1; t = f"access{W.n}"; W.access.add(t); return {"access_token": t, "token_type": "Bearer", "expires_in": W.expires}
        if f["grant_type"] == "authorization_code":
            if base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode() != W.proof: return self.out(400, {"error": "invalid_request"})
            if W.codes.pop(f["code"], None) != f["client_id"]: return self.out(400, {"error": "invalid_request"})
            r = f"refresh{len(W.refresh) + len(W.revoked) + 1}"; W.refresh[r] = f["client_id"]; return self.out(200, {**access(), "refresh_token": r})
        if W.refresh.get(f["refresh_token"]) != f["client_id"]: return self.out(400, {"error": "invalid_grant"})
        self.out(200, access())
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H);  srv.handle_error = lambda *a: None; srv.to = ""; threading.Thread(target=srv.serve_forever, daemon=True).start(); U = f"http://127.0.0.1:{srv.server_port}"
def fake_ws(url, tok, *c, timeout=20):
    if tok not in W.access: raise h.TokenRefused("Home Assistant не прийняв токен.")
    return [{"is_admin": True}, {"data": {"homeassistant": {"info": {"installation_type": "Home Assistant OS"}}}}][:len(c)]
h.ws_call = fake_ws

class KR:
    d = {}
    def get_password(self, s, a): return self.d.get((s, a))
    def set_password(self, s, a, v): self.d[(s, a)] = v
    def delete_password(self, s, a): del self.d[(s, a)]
cfg = Config(paths.CONFIG); link = h.Link("MozokTest", KR); link.bind(cfg)
opened, done = [], []
L = ha_login.Login(link, browser=lambda u: opened.append(u) or True, done=lambda actor, info: done.append((actor, info["version"])))
def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r: return r.status, html.unescape(r.read().decode())
    except urllib.error.HTTPError as e: return e.code, ""
    except OSError: return 0, ""
def back(url, **over):
    """Що зробить браузер, коли людина дозволить доступ."""
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)); W.codes["c1"], W.proof = q["client_id"], q["code_challenge"]
    return get(q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "c1", "state": q["state"], **over}))
def closed(url, sec=5):
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)); end = time.time() + sec
    while time.time() < end:
        if get(q["redirect_uri"])[0] == 0: return True
        time.sleep(0.05)
    return False
def vault(): return "|".join(v for _, v in sorted(KR.d.items()))
def fresh(): return h.Link("MozokTest", KR)

# ---- вхід ----
check("немає HA за адресою", refused(L.start, "http://127.0.0.1:9", part="ніхто не відповідає") and not opened and L.status()["state"] == "none")
r = L.start(U + "/lovelace", "uk", "ui"); q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r["open"]).query))
check("відкрито сторінку входу самого HA", opened == [r["open"]] and r["open"].startswith(U + "/auth/authorize?") and r["opened"] and r["state"] == "waiting")
check("повернення лише на цей комп'ютер, той самий вузол", q["redirect_uri"].startswith(q["client_id"]) and q["client_id"].startswith("http://127.0.0.1:") and q["response_type"] == "code")
check("чужий state відхилено, вхід чекає далі", back(r["open"], state="x")[0] == 404 and get(q["client_id"])[0] == 404 and get(q["redirect_uri"])[0] == 404 and L.status()["state"] == "waiting" and "/auth/token" not in W.calls)
code, page = back(r["open"]); check("під'єднано, браузер каже це", code == 200 and "Mozok під'єднано" in page and L.status() == {"state": "done", "error": ""})
check("журнал і адреса", done == [("ui", "2026.12.3")] and cfg.get("ha.url") == U and cfg.get("ha.kind") == "os" and link.configured() and link.describe()["login"])
check("слухач зачинився", closed(r["open"]))
raw = vault(); check("у сховищі — лише токен оновлення, окремим записом", "refresh1" in raw and "access" not in raw and list(KR.d) == [("MozokTest", "home-assistant-login")])
check("ні в налаштуваннях, ні у відповіді API токенів немає", all(x not in paths.CONFIG.read_text(encoding="utf-8") + json.dumps(link.describe()) for x in ("refresh1", "access1")))

# ---- оновлення токена ----
def asked(): return W.calls.count("/auth/token")
k = asked(); link.request("GET", "/api/"); link.request("GET", "/api/"); check("один токен доступу на багато запитів", asked() == k + 1)
W.access.clear(); check("WebSocket: теж один раз береться новий", link.ws({"type": "x"})[0]["is_admin"]); k = asked() - 1
W.access.clear(); check("скасований токен доступу — береться новий", link.request("GET", "/api/") == {"message": "ok"} and asked() == k + 2)
W.deny = True; k = asked(); [refused(link.request, "GET", "/api/admin", kind=urllib.error.HTTPError) for _ in range(4)]; check("бракує прав: новий токен беремо раз, а не щоразу", asked() == k + 1); W.deny = False
W.expires = 1; b = fresh(); real, t0 = time.time, time.time(); b.request("GET", "/api/"); k = asked()
h.time = types.SimpleNamespace(time=lambda: t0 + 40); b.request("GET", "/api/"); check("вичерпаний — теж", asked() == k + 1); h.time = time; W.expires = 1800
b = fresh(); k = asked(); ts = [threading.Thread(target=b.token) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]; check("вісім потоків — одне оновлення", asked() == k + 1)
check("голос бере той самий токен", speech._bearer(b).startswith("Bearer access"))
W.code = 503; b = fresh(); check("HA лежить: помилка зв'язку, а не «не під'єднано»", b.configured() and refused(b.request, "GET", "/api/", kind=urllib.error.HTTPError)); check("голос пояснює", refused(speech._bearer, b, part="не відповідає", kind=speech.SpeechError)); W.code = None
b._down = None; W.slow = 3; b = fresh(); took = []
def one(): t = time.time(); refused(b.request, "GET", "/api/", None, 0.5, kind=OSError); took.append(time.time() - t)
ts = [threading.Thread(target=one) for _ in range(5)]; [t.start() for t in ts]; [t.join() for t in ts]; check("HA мовчить: ніхто не чекає довше за свій час", max(took) < 1.6); W.slow = 0; b._down = None; time.sleep(0.1)
check("і потім працює", b.request("GET", "/api/") == {"message": "ok"})
W.code = 400; b = fresh(); k = asked(); check("вхід відкликано: просить увійти знову", refused(b.request, "GET", "/api/", part="Увійдіть знову", kind=h.TokenRefused)); refused(b.request, "GET", "/api/"); check("і не стукає щоразу", asked() == k + 1 and b.configured()); h.time = types.SimpleNamespace(time=lambda: time.time() + 7200); refused(b.request, "GET", "/api/"); h.time = time; check("і за дві години теж: відкликане саме не оживе", asked() == k + 1); check("картка знає про відмову", "Увійдіть знову" in b.describe()["refused"] and not link.describe()["refused"])
W.err = "x"; b = fresh(); check("400 з іншої причини — не «увійдіть знову»", refused(b.request, "GET", "/api/", part="trusted_proxies")); W.code = 403; b = fresh(); check("і 403 теж", refused(b.request, "GET", "/api/", part="ip_bans"))
k, t0 = asked(), time.time()
for m in range(1, 300): h.time = types.SimpleNamespace(time=lambda: t0 + m * 60); refused(b.request, "GET", "/api/")
h.time = time; check("не пускає п'ять годин — питаємо дедалі рідше", 4 <= asked() - k <= 7)
W.code = None; b = fresh(); b.token(); kr_get, KR.get_password = KR.get_password, lambda *a: 1 / 0; b._tok = None
check("сховище на мить замовкло — це не «від'єднали»", b.configured()); check("а нове ядро без відповіді сховища токена не вигадує", not fresh().configured()); b = fresh(); b.bind(cfg); b.configured(); check("і каже, що не знає, а не «від'єднано»", b.unsure()); KR.get_password = kr_get
b._tok = None; check("сховище ожило — знає", b.configured() and not b.unsure())
b = fresh(); real_get = KR.get_password
def late(*a):
    v = real_get(*a); b._reset(); return v
KR.get_password = late; b._vault(); KR.get_password = real_get; check("вхід змінили, поки читали старий, — старого не запам'ятали", b._tok is None and b._known is None)

# ---- вартовий: відмова — окрема проблема, решта перевірок мовчить ----
from aihome_cc import generic_watch as gw, state as st
from aihome_cc.checks import CheckRegistry
from aihome_cc.engines.watchdog_engine import WatchdogEngine
W.code, W.err = 400, "invalid_grant"; gw.link = b = fresh(); b.bind(cfg); reg = CheckRegistry(paths.STATE / "checks.json"); gw.register(reg); [reg.set_enabled(c.id, False) for c in reg.all() if c.id in ("internet", "pc_disk")]; out = []
eng = WatchdogEngine(types.SimpleNamespace(config=cfg, checks=reg, bus=types.SimpleNamespace(publish=out.append)), logging.getLogger("t")); eng.log.disabled = True
eng._load(); eng._prev_problems = {"integration:e1": "стара"}; t = eng.tick(); eng.tick()
check("одна тривога про вхід, а не «HA не відповідає»", [(a.key, a.severity) for a in out] == [("ha_login:refused", "critical")] and t["login_refused"] and t["problems"] == {"integration:e1": "стара"})
W.code = None; b._refused = None; reg.set_enabled("integrations", False); reg.set_enabled("ha_backup", False); out.clear(); t = eng.tick(); check("вхід повернувся — тривогу знято", t["ha_reachable"] and [(a.key, a.kind) for a in out] == [("ha_login:refused", "resolved")])
b.request = lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError(U, 401, "", {}, None)); check("ручний токен відкинуто — те саме, без трьох хвилин повторів", gw.check_ha_reachable() is False and gw.login_refused() == h.REFUSED)
b.request = lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError(U, 403, "", {}, None)); check("і блокування — не «не відповідає»", gw.check_ha_reachable() is False and gw.login_refused() == h.BLOCKED)
gone = []; eng.facade.incidents = types.SimpleNamespace(withdraw=gone.extend); out.clear(); eng.tick(); b.configured = lambda: False; eng._prev_problems = {"integration:e9": "того дому"}; eng._pending = {"x"}; eng._ha_down = True; eng.tick()
check("від'єднали — тривогу знято тихо, і про той дім теж", gone == ["ha:down", "ha_login:refused", "integration:e9"] and not (eng._refused or eng._ha_down or eng._prev_problems or eng._pending) and [a.kind for a in out] == ["new"])
eng._prev_problems = {"integration:e9": "дім"}; gone.clear(); b.unsure = lambda: True; t = eng.tick(); check("сховище мовчить на старті — стан дому й тривоги лишаються", eng._prev_problems and not gone and t["problem_count"] == 1)
del b.unsure; eng.tick(); check("від'єднали, коли були лише проблеми дому, — їх теж знято", "integration:e9" in gone and not eng._prev_problems)
W.code = None
cfg.set("ha.url", "http://127.0.0.1:9"); k = len(W.calls); check("на іншу адресу вхід не йде", link.token() is None and not link.configured() and refused(link.connect, U + "0", None) and len(W.calls) == k); cfg.set("ha.url", U)
check("та сама адреса без токена лишає вхід", link.connect(U, None)["version"] == "2026.12.3" and link.describe()["login"])

# ---- повторний вхід, відмова, скасування ----
r = L.start(U, "en"); back(r["open"]); check("новий вхід замінив старий, старий відкликано в HA", W.revoked == ["refresh1"] and "refresh2" in vault())
r = L.start(U, "en"); code, page = back(r["open"], code=""); check("людина відмовила", "Sign-in cancelled" in page and L.status()["state"] == "error" and link.configured()); check("слухач і тут зачинився", closed(r["open"]))
r = L.start(U); code, page = back(r["open"], code="інший"); check("хибний код", "не підтвердив" in page and "не підтвердив" in L.status()["error"] and "refresh2" in vault())
r = L.start(U); r2 = L.start(U); check("другий вхід зачиняє перший", closed(r["open"]) and L.status()["state"] == "waiting"); L.cancel(); check("скасовано", closed(r2["open"]) and L.status()["state"] == "none")
ha_login.LIMIT, keep = 0.3, ha_login.LIMIT; r = L.start(U); check("не дочекались", closed(r["open"]) and "10 хвилин" in L.status()["error"]); ha_login.LIMIT = keep
real_set = KR.set_password; KR.set_password = lambda *a: 1 / 0; r = L.start(U); code, page = back(r["open"]); KR.set_password = real_set
check("сховище не працює — зайвого входу в HA не лишаємо", "сховищі" in page and W.revoked[-1] not in ("refresh1", "refresh2") and "refresh2" in vault() and link.configured())
srv2 = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); srv2.to = ""; threading.Thread(target=srv2.serve_forever, daemon=True).start(); U2 = f"http://127.0.0.1:{srv2.server_port}"
def full(): raise OSError("диск")
cfg._save_locked = full; r = L.start(U2); code, page = back(r["open"]); del cfg._save_locked; check("диск не пише — все як було, і адреса теж", "на диск" in page and "refresh2" in vault() and cfg.get("ha.url") == U and link.request("GET", "/api/"))
def slow_back(r): t = threading.Thread(target=back, args=(r["open"],)); W.slow = 0.6; t.start(); time.sleep(0.3); return t
r = L.start(U); t = slow_back(r); L.cancel(); t.join(); W.slow = 0; check("скасовано посеред перевірки — нічого не збережено", "refresh2" in vault() and L.status()["state"] == "none" and len(W.refresh) == 1)
r = L.start(U); t = slow_back(r); W.slow = 0; r2 = L.start(U); back(r2["open"]); now2 = vault(); t.join(); check("старий вхід не перетирає новий", vault() == now2 and len(W.refresh) == 1 and link.request("GET", "/api/")); two = json.loads(vault())["refresh"]
r = L.start(U); check("сторінку відкрили наново — посилання є", L.status()["open"] == r["open"] and L.status()["url"] == U); L.cancel()
srv.to = U + "/x"; k = len(opened); check("переспрямування — пояснення ще до входу", refused(L.start, U, part="переспрямовує") and len(opened) == k); srv.to = ""
import os
os.environ["HA_URL"] = U + "0"; check("іншу адресу задає змінна — вхід нічого не дасть", refused(L.start, U, part="змінними середовища")); os.environ["HA_URL"] = U; check("та сама адреса — можна", L.start(U)["state"] == "waiting"); L.cancel(); del os.environ["HA_URL"]
L._browser = lambda u: 1 / 0; r = L.start(U); check("немає браузера — є посилання", r["opened"] is False and r["open"]); L.cancel()

# ---- ручний токен лишається ----
W.access.add("manual"); link.connect(U, "manual"); check("ручний токен замінює вхід і відкликає його", W.revoked[-1] == two and link.token() == "manual" and link.describe()["login"] is False)
W.access.discard("manual"); refused(link.request, "GET", "/api/", kind=urllib.error.HTTPError); check("картка знає й про відкинутий ручний токен", link.describe()["refused"] == h.REFUSED)
k = len(W.calls); [refused(link.request, "POST", "/api/states/x", {}) for _ in range(9)]; check("і з ним більше не стукає", len(W.calls) == k)
W.access.add("manual"); link.connect(U, "manual"); link.request("GET", "/api/"); check("під'єднали заново — діє", link.describe()["refused"] == "")
W.access.discard("manual"); refused(link.request, "GET", "/api/", kind=urllib.error.HTTPError); W.access.add("manual"); h.time = types.SimpleNamespace(time=lambda: time.time() + 90000); link.request("GET", "/api/config"); h.time = time; check("за добу спитали, пустило — картка чиста", link.describe()["refused"] == "")
W.access.discard("manual"); refused(link.request, "GET", "/api/", kind=urllib.error.HTTPError); h.time = types.SimpleNamespace(time=lambda: time.time() + 7200); check("401 на вставлений токен — на добу", refused(link.request, "GET", "/api/", kind=h.TokenRefused)); h.time = time
W.access.add("manual"); link.refresh(); check("«Перевірити» пустило — більше не мовчимо", link.request("GET", "/api/") and link._fails == 0)
W.access.discard("manual"); W.access.add("manual2"); real_req = h.request
def swapped(*a, **k):                       # відмова старому токену приходить, коли людина вже вставила новий
    h.request = real_req; link.connect(U, "manual2"); return real_req(*a, **k)
h.request = swapped; refused(link.request, "GET", "/api/", kind=urllib.error.HTTPError); h.request = real_req; check("запізніла відмова не блокує нового токена", link.token() == "manual2" and link.request("GET", "/api/") == {"message": "ok"})
real_req, h.request = h.request, lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError(U, 403, "", {}, None)); refused(link.request, "GET", "/api/", kind=urllib.error.HTTPError); h.request = real_req
check("403 — коротка пауза, а не доба", link.describe()["refused"] == h.BLOCKED and refused(link.request, "GET", "/api/", kind=h.TokenRefused)); h.time = types.SimpleNamespace(time=lambda: time.time() + 400); check("і за нею знову питаємо", link.request("GET", "/api/") == {"message": "ok"}); h.time = time
r = L.start(U); L._browser = lambda u: True; back(r["open"]); last = json.loads(vault())["refresh"]; cfg._save_locked = full; refused(link.forget, kind=OSError); del cfg._save_locked; check("від'єднали, а диск відмовив — вхід однаково відкликано", W.revoked[-1] == last); link.forget(); check("від'єднали",  not KR.d and not link.configured())
said = [h.REFUSED, h.BLOCKED, h.PROXY, "Home Assistant не приймає вхід Mozok", "Вхід не завершено за 10 хвилин. Спробуйте ще раз.", "Цей вхід уже завершено. Поверніться до Mozok.", "Вхід скасовано.", "Mozok під'єднано до Home Assistant. Цю вкладку можна закрити."]
check("перекладено", all(i18n.tr(x, "en") != x for x in said))
srv.shutdown()
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
