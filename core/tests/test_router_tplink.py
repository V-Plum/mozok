"""Провайдери TP-Link (AH-194) на підставному роутері: Archer (обидва входи), Deco, контролер Omada."""
import ast, base64, hashlib, http.server, json, logging, pathlib, re, sys, tempfile, threading, types, urllib.parse
import _env  # noqa: F401
from cryptography.hazmat.primitives.asymmetric import padding as apad, rsa as arsa
from aihome_cc import i18n, network as n, routers
from aihome_cc.routers import base, omada, tplink

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refuses(fn, *a, has="", kind=Exception):
    try: fn(*a)
    except kind as e: return type(e) is kind if kind is not Exception else has.lower() in str(e).lower() if has else True
    return False
HEARD = []       # усі тексти помилок: у жодному не має бути пароля
def says(fn, has, kind):
    try: fn()
    except base.RouterError as e: HEARD.append(repr(e)); return (type(e) is kind or kind is base.RouterError and type(e).__name__ == "_NoPage") and has.lower() in str(e).lower()
    return False

SHORT, LONG, SIGN = (arsa.generate_private_key(65537, b) for b in (1024, 2048, 1024))
def pub(k): p = k.public_key().public_numbers(); return ["%x" % p.n, "%06x" % p.e]
def unrsa(k, text):
    raw, size = bytes.fromhex(text), k.key_size // 8
    return b"".join(k.decrypt(raw[i:i + size], apad.PKCS1v15()) for i in range(0, len(raw), size)).decode()

ROOT, FAR, GONE = "04-00-00-00-00-01", "04-00-00-00-00-02", "04-00-00-00-00-03"
PHONE, TV, PLUG = "C8-00-00-00-00-01", "C8-00-00-00-00-02", "C8-00-00-00-00-03"
low = base.mac
b64 = lambda s: base64.b64encode(s.encode()).decode()

class World:
    """Роутер з одним сеансом: сам розшифровує, перевіряє підпис і рахує входи."""
    def __init__(self, deco=False, long=False):
        self.deco, self.key, self.long, self.password = deco, LONG if long else SHORT, long, "пароль+/=&"
        self.logins, self.outs, self.stok, self.aes, self.seq, self.err, self.drop, self.http, self.seen, self.missing, self.raw = 0, 0, "", None, 700, None, 0, None, [], set(), {}
        self.login, self.forged, self.odd, self.broken, self.stuck = False, 0, None, {}, False
    def unseal(self, body):
        s, data = dict(urllib.parse.parse_qsl(unrsa(SIGN, body["sign"]))), body["data"]
        self.hash = s["h"]
        if int(s["s"]) != self.seq + len(data) or not self.login and s["h"] != self.md5(self.password): self.forged += 1; raise ValueError("підпис")
        if ("k" in s) != (self.deco or self.login): self.forged += 1; raise ValueError("ключ у підписі")
        if "k" in s: self.aes = tplink.Aes(); self.aes.key, self.aes.iv = s["k"], s["i"]
        return self.aes.decrypt(data)
    @staticmethod
    def md5(password): return hashlib.md5(("admin" + password).encode()).hexdigest()
    def seal(self, d): return {"data": self.aes.encrypt(json.dumps(d))}

    def answer(self, path, body, headers):
        u = urllib.parse.urlsplit(path); form = urllib.parse.parse_qs(u.query)["form"][0]
        stok = re.search(r";stok=(\w*)", u.path)[1]
        if self.http: return self.http, b""
        if form in ("keys", "auth"):
            d = {"password": pub(self.key), "username": ""} if form == "keys" else {"key": pub(SIGN), "seq": self.seq}
            return 200, {"error_code": 0, "result": d} if self.deco else {"success": True, "data": d}
        self.login = form == "login"
        if self.login:
            self.logins += 1
            if self.odd: return self.odd
            if self.deco and self.err == 403: return 403, b""
            if self.long: d = dict(urllib.parse.parse_qsl(body)); wrap = lambda x: x
            else:
                t = self.unseal(dict(urllib.parse.parse_qsl(body))); wrap = self.seal
                d = json.loads(t) if self.deco else dict(urllib.parse.parse_qsl(t))
            self.seen.append(d)
            given = unrsa(self.key, d["params"]["password"] if self.deco else d["password"])
            if not self.long and self.hash != self.md5(given): self.forged += 1; return 200, wrap({"error_code": -1})
            if self.deco:
                if self.err is not None: return 200, wrap({"error_code": -5002, "result": {"attemptsAllowed": self.err}})
                if given != self.password: return 200, wrap({"error_code": -5002, "result": {"attemptsAllowed": 9}})
            elif self.err or given != self.password: return 200, wrap({"success": False, "errorcode": self.err or "login failed", "data": {}})
            self.stok = "%032x" % self.logins
            return 200, wrap({"error_code": 0, "result": {"stok": self.stok}} if self.deco else {"success": True, "data": {"stok": self.stok}})
        if stok != self.stok or not self.stok or "sysauth=abc" not in headers.get("Cookie", ""): return 403, b""
        if self.drop: self.drop -= 1; return (403, b"") if self.long else (200, {"data": ""})
        d = json.loads(body if self.long else self.unseal(dict(urllib.parse.parse_qsl(body)))); wrap = (lambda x: x) if self.long else self.seal
        assert headers["Content-Type"] == "application/json"
        self.seen.append((form, d))
        if form in self.broken: return self.broken[form]
        if form == "logout" and self.stuck: return 502, b""
        if form == "logout": self.outs += 1; self.stok = ""; return 200, wrap({"success": True, "error_code": 0})
        if form in self.missing: return (404, b"") if self.long else (200, wrap({"success": False, "errorcode": "no such callback"}))
        got = self.raw[form](d) if callable(self.raw.get(form)) else self.raw.get(form)
        return 200, wrap({"error_code": 0, "result": got} if self.deco else {"success": True, "data": got})

STATUS = {"wan_ipv4_conntype": "dhcp", "wan_ipv4_ipaddr": "203.0.113.5", "lan_macaddr": ROOT, "lan_ipv4_ipaddr": "192.168.0.1", "cpu_usage": 0.12, "mem_usage": 0.5,
          "wireless_2g_enable": "on", "wireless_2g_current_channel": "6", "wireless_5g_enable": "on", "wireless_5g_current_channel": "36", "wireless_5g_2_enable": "off", "wireless_6g_enable": "off",
          "access_devices_wired": [{"hostname": "TV", "ipaddr": "192.168.0.21", "macaddr": TV, "wire_type": "wired"}],
          "access_devices_wireless_host": [{"hostname": "Телефон", "ipaddr": "192.168.0.20", "macaddr": PHONE, "wire_type": "5G"}]}
GAME = [{"mac": PHONE, "deviceName": "Телефон", "ip": "192.168.0.20", "deviceTag": "5G", "signal": -61, "onlineTime": 3723.4},
        {"mac": PLUG, "deviceName": "Розетка", "ip": "192.168.0.22", "deviceTag": "iot_2.4G", "signal": -70, "onlineTime": 50}, {"mac": GONE, "deviceTag": "offline", "onlineTime": 9}]
def archer(long):
    w = World(long=long); w.raw = {"all": dict(STATUS), "game_accelerator": GAME, "upgrade": {"model": "Archer AX55", "hardware_version": "v1", "firmware_version": "1.2.3"}}
    return w
def deco():
    w = World(deco=True)
    w.raw = {"device_list": {"device_list": [{"mac": FAR, "role": "slave", "group_status": "connected", "device_ip": "192.168.68.2", "nickname": "living_room", "device_model": "X50", "software_ver": "1.1"},
                                             {"mac": ROOT, "role": "master", "group_status": "connected", "inet_status": "online", "device_ip": "192.168.68.1", "custom_nickname": b64("Коридор"), "device_model": "X50", "software_ver": "1.1"},
                                             {"mac": GONE, "role": "slave", "group_status": "disconnected", "nickname": "garage", "device_model": "X20"}]},
             "client_list": lambda d: {"client_list": {ROOT: [{"mac": TV, "name": b64("Телевізор"), "ip": "192.168.68.21", "online": True, "connection_type": "wired", "wire_type": "wired"}],
                                                       FAR: [{"mac": PHONE, "name": b64("Телефон"), "ip": "192.168.68.20", "online": True, "connection_type": "band5", "wire_type": "wireless"}]}[d["params"]["device_mac"]]},
             "performance": {"cpu_usage": 0.07, "mem_usage": 0.41}}
    return w

class Om:
    """Контролер Omada."""
    def __init__(self):
        self.tokens, self.good, self.live, self.calls, self.deny, self.why, self.nowan = 0, "s3cret", "", [], None, None, False
        self.wan = [{"port": 1, "portDesc": "WAN1", "mode": 0, "status": 1, "internetState": 1, "ip": "203.0.113.9", "speed": 3, "latency": 12, "loss": 0}, {"port": 2, "portDesc": "WAN2", "mode": 0, "status": 0, "internetState": 0},
                    {"port": 3, "mode": 1, "status": 1}]
        self.pages = {"devices": [{"mac": ROOT, "name": "Шлюз", "type": "gateway", "modelName": "ER605", "status": 1, "uptime": "4day(s) 1h 1m 1s", "cpuUtil": 5, "memUtil": 40},
                                  {"mac": FAR, "name": "Точка", "type": "ap", "modelName": "EAP650", "status": 1, "uptime": 100, "uplinkDeviceMac": ROOT, "linkSpeed": 3}, {"mac": GONE, "name": "Чужа", "type": "ap", "status": 2}],
                      "clients": [{"mac": PHONE, "name": "Телефон", "ip": "192.168.0.20", "wireless": True, "apMac": FAR, "radioId": 1, "channel": 36, "rssi": -60, "uptime": 60, "txRate": 866700, "rxRate": 1000, "ssid": "Home", "active": True},
                                  {"mac": TV, "name": "TV", "wireless": False, "gatewayMac": ROOT, "port": 4, "active": True}, {"mac": PLUG, "name": "off", "active": False}]}
        self.radios = {"wp2g": {"actualChannel": "6 / 2437MHz", "bandWidth": "20MHz", "txPower": 20, "txUtil": 5, "rxUtil": 10, "interUtil": 20}, "wp5g": {"actualChannel": "36 / 5180MHz", "bandWidth": "80MHz", "txPower": 23}}
    def answer(self, method, path, body, headers):
        u = urllib.parse.urlsplit(path); self.calls.append(u.path)
        done = lambda r: (200, {"errorCode": 0, "result": r})
        if u.path == "/api/info": return done({"omadacId": "cid", "controllerVer": "6.4.0"})
        if u.path == "/openapi/authorize/token":
            self.tokens += 1
            if self.why: return 200, {"errorCode": self.why}
            if json.loads(body) != {"omadacId": "cid", "client_id": "id", "client_secret": self.good}: return 200, {"errorCode": -44106, "msg": "bad"}
            self.live = f"T{self.tokens}"; return done({"accessToken": self.live, "expiresIn": 7200})
        if headers.get("Authorization") != "AccessToken=" + self.live or not self.live: return 200, {"errorCode": -44112}
        if self.deny: return 200, {"errorCode": self.deny}
        tail = u.path.removeprefix("/openapi/v1/cid/sites")
        if tail == "": return done({"totalRows": 1, "data": [{"siteId": "s1", "name": "Дім"}]})
        tail = tail.removeprefix("/s1/")
        if tail in self.pages:
            q = dict(urllib.parse.parse_qsl(u.query)); page = int(q["page"]) - 1; rows = self.pages[tail]
            return done({"totalRows": len(rows), "data": rows[page * int(q["pageSize"]):][:int(q["pageSize"])]})
        if tail == f"aps/{FAR}/radios": return done(self.radios)
        if tail == f"gateways/{ROOT}/wan-status" and not self.nowan: return done(self.wan)
        return 404, b""

servers = []
def serve(w):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def go(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if isinstance(w, World) and self.command == "GET": code, out = 404, b""
            else: code, out = w.answer(*([self.command] if isinstance(w, Om) else []), self.path, body, self.headers)
            raw = out if isinstance(out, bytes) else json.dumps(out).encode()
            self.send_response(code)
            if "form=login" in self.path and code == 200: self.send_header("Set-Cookie", "sysauth=abc; path=/")
            self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
        do_GET = do_POST = go
    class S(http.server.ThreadingHTTPServer):
        def handle_error(self, *a): isinstance(sys.exception(), ConnectionError) or super().handle_error(*a)      # клієнт уже закрився
    s = S(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start(); servers.append(s)
    return f"http://127.0.0.1:{s.server_port}"
clock = [1000.0]
now = lambda: clock[0]
def snap(r): clock[0] += 601; return r.snapshot()      # знімок запам'ятовується: чекаємо на новий
CLIENT = {"id", "name", "ip", "wired", "device", "port", "band", "channel", "signal", "uptime", "tx", "rx", "retries", "pinned", "network", "ssid", "vendor", "blocked"}
DEVICE = {"id", "name", "kind", "model", "ip", "state", "uptime", "version", "update", "clients", "cpu", "memory", "uplink", "radios", "ports"}
def whole(s): return all(set(c) == CLIENT for c in s["clients"]) and all(set(d) == DEVICE for d in s["devices"])

# ---- договір і впізнавання ----
A, L, D, O = archer(False), archer(True), deco(), Om()
ua, ul, ud, uo = map(serve, (A, L, D, O))
for c in (tplink.Archer, tplink.Deco, omada.Omada): check(f"договір: {c.id}", routers.check(c) == [] and routers.TYPES[c.id] is c)
def who(url):
    out = []
    for c in routers.TYPES.values():
        try: out += [c.id] if c.detect(url) else []
        except base.RouterError: pass
    return out
check("кожного впізнає лише його провайдер", [who(u) for u in (ua, ul, ud, uo)] == [["tplink"], ["tplink"], ["deco"], ["omada"]])
A.http = 307; check("переспрямування на https — порада, а не загадка", says(tplink.Archer(ua, "", A.password, now=now).probe, "https://", base.RouterError)); A.http = None

# ---- Archer ----
for w, url, name in ((A, ua, "Archer"), (L, ul, "Archer, нова прошивка")):
    r = tplink.Archer(url, "", w.password, now=now)
    check(f"{name}: назва", r.probe() == {"name": "Archer AX55", "model": "Archer AX55", "version": "1.2.3"})
    check(f"{name}: нікого не викидає", all("confirm" not in x for x in w.seen if isinstance(x, dict)))
    check(f"{name}: один вхід і вихід, знімок уже є", r.snapshot() and (w.logins, w.outs, w.stok) == (1, 1, ""))
    [r.snapshot() for _ in range(9)]; check(f"{name}: відкрита сторінка не множить входів", w.logins == 1); s = snap(r); check(f"{name}: новий знімок — один вхід", w.logins == 2); c = {x["id"]: x for x in s["clients"]}
    check(f"{name}: клієнти", whole(s) and set(c) == {low(PHONE), low(TV), low(PLUG)} and (c[low(PHONE)]["band"], c[low(PHONE)]["signal"], c[low(PHONE)]["uptime"]) == ("5", -61, 3723) and c[low(TV)]["wired"] and c[low(PLUG)]["band"] == "2.4")
    d = s["devices"][0]; check(f"{name}: роутер", len(s["devices"]) == 1 and (d["cpu"], d["memory"], d["ip"], d["clients"]) == (12.0, 50.0, "192.168.0.1", 3))
    check(f"{name}: радіо", [(x["band"], x["channel"], x["clients"]) for x in d["radios"]] == [("2.4", 6, 1), ("5", 36, 1)])
    check(f"{name}: інтернет", [(x["up"], x["ip"]) for x in s["wan"]] == [(True, "203.0.113.5")])
    k = w.logins; w.drop = 1; check(f"{name}: сеанс обірвався — один новий вхід", bool(snap(r)["clients"]) and w.logins == k + 2)
    clock[0] += 601; w.drop = 99; k = w.logins; check(f"{name}: сеанс не тримається", says(r.snapshot, "закриває сеанс", base.RouterError)); says(r.snapshot, "", base.RouterError); check(f"{name}: і пауза", w.logins == k + 2); w.drop = 0; clock[0] += 200
    for odd in ((403, b""), (200, b""), (200, b"<html>"), (500, b""), (200, {"data": ""}), (200, {"data": "AAAA"})):
        w.odd = odd; b = tplink.Archer(url, "", w.password, now=now); k = w.logins; t = clock[0]
        while clock[0] < t + 86400: says(b.snapshot, "", base.RouterError); clock[0] += 60
        check(f"{name}: дивна відмова {odd} — за добу лічені входи ({w.logins - k})", w.logins - k <= 7); w.odd = None; clock[0] += 7 * 3600; check(f"{name}: потім входить", b.snapshot()["clients"])
    w.stuck = True; r = tplink.Archer(url, "", w.password, now=now); r.snapshot(); left = w.stok; w.stuck = False; k = w.outs; snap(r); check(f"{name}: не вийшли — вийдемо перед наступним входом", left and w.outs == k + 2)
    b = tplink.Archer(url, "", "wrong", now=now); k = w.logins
    check(f"{name}: хибний пароль", says(b.probe, "не прийняв пароль", base.RouterAuth)); clock[0] += 9e6; check(f"{name}: удруге не надсилається", says(b.snapshot, "не прийняв пароль", base.RouterAuth) and w.logins == k + 1)
    for err, word, kind, wait in (("user conflict", "хтось інший", base.RouterBusy, 180), ("exceeded max attempts", "замкнув", base.RouterAuth, 3600), ("щось", "не пояснив", base.RouterError, 900)):
        w.err = err; b = tplink.Archer(url, "", w.password, now=now); k = w.logins
        check(f"{name}: {err}", says(b.snapshot, word, kind) and says(b.snapshot, word, kind) and w.logins == k + 1); w.err = None; clock[0] += wait + 1; check(f"{name}: {err} — потім входить", b.snapshot()["clients"])
    w.missing = {"game_accelerator", "upgrade"}; r = tplink.Archer(url, "", w.password, now=now); w.seen.clear()
    check(f"{name}: без необов'язкових сторінок", r.probe()["name"] == "TP-Link" and len(snap(r)["clients"]) == 2); check(f"{name}: чого немає, те питають раз на добу", sum(x[0] == "game_accelerator" for x in w.seen if isinstance(x, tuple)) == 1); w.missing = set()
    r = tplink.Archer(url, "", w.password, now=now); r.snapshot(); w.broken["game_accelerator"] = (502, b""); check(f"{name}: тимчасовий збій сторінки — збій знімка, а не «зникли»", says(lambda: snap(r), "502", base.RouterError)); w.broken.clear(); check(f"{name}: і далі всі на місці", len(snap(r)["clients"]) == 3)
    w.broken["game_accelerator"] = (403, b""); r = tplink.Archer(url, "", w.password, now=now); k = w.logins; check(f"{name}: сторінка, що рве сеанс, під'єднатись не заважає", r.probe() and len(r.snapshot()["clients"]) == 2 and w.logins == k + 2); w.broken.clear()
    r = tplink.Archer(url, "", w.password, now=now); s = r.snapshot(); s["clients"].clear(); check(f"{name}: знімок не псується чужою правкою", r.snapshot()["clients"])
    w.broken["game_accelerator"] = (502, b""); r = tplink.Archer(url, "", w.password, now=now); says(r.snapshot, "502", base.RouterError); w.broken.clear(); clock[0] += 181; check(f"{name}: збій при першому ж погляді — не «такої сторінки немає»", len(r.snapshot()["clients"]) == 3)
    for _ in range(2): w.odd = (403, b""); says(lambda: snap(r), "", base.RouterError); clock[0] += 901; w.odd = None; ok_again = r.snapshot()["clients"]
    w.odd = (403, b""); says(lambda: snap(r), "", base.RouterError); w.odd = None; clock[0] += 181; check(f"{name}: після вдалого входу пауза знову коротка", ok_again and r.snapshot()["clients"])
    w.broken["all"] = (502, b""); t = clock[0]; [says(lambda: snap(r), "502", base.RouterError) for _ in range(4)]; w.broken.clear(); clock[0] += 181; check(f"{name}: збої читання — коротка пауза, а не години", r.snapshot()["clients"])

r = tplink.Archer(ua, "", A.password, now=now); st = A.raw["all"]
st["wan_ipv4_ipaddr"] = "0.0.0.0"; check("немає адреси — немає інтернету", snap(r)["wan"][0]["up"] is False)
st["wan_ipv6_ip6addr"] = "2001:db8::5/64"; check("лише IPv6 — інтернет є", snap(r)["wan"][0]["up"] is True); st["wan_ipv6_ip6addr"] = "::"; check("порожня IPv6", snap(r)["wan"][0]["up"] is False)
st["wan_ipv4_conntype"] = ""; check("точка доступу: про інтернет мовчимо", snap(r)["wan"] == []); A.raw["all"] = dict(STATUS)
st = A.raw["all"]; r = tplink.Archer(ua, "", A.password, now=now)
for ip, want in (("203.0.113.5/24", [True]), (None, []), ("", [False]), ("щось", [])): st["wan_ipv4_ipaddr"] = ip; check(f"адреса {ip!r}", [w["up"] for w in snap(r)["wan"]] == want)
st.update(wan_ipv4_conntype="static", wan_ipv4_ipaddr="0.0.0.0"); check("стала адреса: невідомо", snap(r)["wan"] == []); st.update(wan_ipv4_conntype="none"); check("без інтернету за задумом", snap(r)["wan"] == [])
st.update(wan_ipv4_conntype="static", wan_ipv4_ipaddr="203.0.113.5"); A.raw["internet"] = {"internet_status": "disconnected"}; r = tplink.Archer(ua, "", A.password, now=now); check("роутер сам каже, що інтернету немає", [w["up"] for w in snap(r)["wan"]] == [False]); A.raw["internet"] = {"internet_status": "connected"}; check("і що є", [w["up"] for w in snap(r)["wan"]] == [True]); del A.raw["internet"]
A.raw["all"] = dict(STATUS); r = tplink.Archer(ua, "", A.password, now=now); r.snapshot(); A.raw["all"]["access_devices_wireless_host"] = "busy"; check("зіпсований перелік — помилка, а не «зникли»", says(lambda: snap(r), "перелік клієнтів", base.RouterError))
A.raw["all"].update(access_devices_wireless_host=[], access_devices_wired=[]); game, A.raw["game_accelerator"] = A.raw["game_accelerator"], []; check("порожній перелік після повного", [says(lambda: (clock.__setitem__(0, clock[0] + 901), r.snapshot()), "перелік клієнтів", base.RouterError) for _ in range(5)] == [True, True, True, False, False]); A.raw["game_accelerator"] = game
A.raw["all"] = dict(STATUS); st = A.raw["all"]; r = tplink.Archer(ua, "", A.password, now=now); st.update(wireless_5g_2_enable="on", wireless_5g_2_current_channel="149"); check("два радіо 5 ГГц — один запис", [(x["band"], x["channel"]) for x in snap(r)["devices"][0]["radios"]] == [("2.4", 6), ("5", None)])
A.raw["all"] = {"lan_macaddr": ROOT}; check("немає переліку — помилка, а не «всі зникли»", says(lambda: snap(r), "перелік клієнтів", base.RouterError)); check("і сеанс закрито", A.stok == "")
A.raw["all"] = [1]; check("незрозуміла відповідь", says(lambda: snap(r), "перелік клієнтів", base.RouterError)); A.raw["all"] = dict(STATUS)
A.http = 502; check("код 5xx", says(lambda: snap(r), "", base.RouterError)); A.http = None
check("хибний пароль і тут", says(tplink.Archer(ua, "", "s3cret", now=now).probe, "пароль.", base.RouterAuth))

# ---- Deco ----
r = tplink.Deco(ud, "", D.password, now=now)
check("Deco: назва", r.probe() == {"name": "Коридор", "model": "X50", "version": "1.1"} and (D.logins, D.outs) == (1, 1))
s = snap(r); dev = {d["id"]: d for d in s["devices"]}; c = {x["id"]: x for x in s["clients"]}
check("Deco: точки, головна перша", whole(s) and [(d["name"], d["kind"], d["state"], d["clients"]) for d in s["devices"]] == [("Коридор", "gateway", "online", 1), ("Living room", "ap", "online", 1), ("Garage", "ap", "offline", 0)])
check("Deco: клієнти", (c[low(PHONE)]["name"], c[low(PHONE)]["band"], c[low(PHONE)]["device"], c[low(PHONE)]["wired"]) == ("Телефон", "5", low(FAR), False) and c[low(TV)]["wired"] and c[low(TV)]["band"] is None)
check("Deco: навантаження й інтернет", (dev[low(ROOT)]["cpu"], dev[low(ROOT)]["memory"]) == (7.0, 41.0) and s["wan"][0]["up"] is True)
D.raw["device_list"]["device_list"][1]["inet_status"] = "offline"; check("Deco: інтернету немає", snap(r)["wan"][0]["up"] is False); D.raw["device_list"]["device_list"][1]["inet_status"] = "online"
keep = D.raw["client_list"]; D.raw["client_list"] = {}; check("Deco: немає переліку — помилка", says(lambda: snap(r), "перелік клієнтів", base.RouterError)); D.raw["client_list"] = keep
r = tplink.Deco(ud, "", D.password, now=now); keep = D.raw["client_list"]
for bad_ in ({}, {"client_list": 5}):                    # помилка читання й незрозуміла форма
    D.raw["client_list"] = bad_; says(lambda: snap(r), "", Exception); D.raw["client_list"] = keep; k = D.logins; clock[0] += 400
    says(r.snapshot, "", Exception); check("Deco: після невдалого читання — теж не частіше ніж раз на 10 хв", D.logins == k); clock[0] += 201; r.snapshot(); check("Deco: далі входимо", D.logins == k + 1); clock[0] += 601
r = tplink.Deco(ud, "", D.password, now=now); r.snapshot(); k = D.logins
for _ in range(9): clock[0] += 60; r.snapshot()
check("Deco: власника турбуємо не частіше ніж раз на 10 хв", D.logins == k); clock[0] += 61; r.snapshot(); check("Deco: і тоді входимо", D.logins == k + 1)
clock[0] += 601; k = D.logins; D.drop = 1; check("Deco: сеанс забрали — назад не лізе", says(r.snapshot, "хтось інший", base.RouterBusy) and says(r.snapshot, "хтось інший", base.RouterBusy) and D.logins == k + 1); clock[0] += 901; check("Deco: за 15 хв читає знову", r.snapshot()["clients"])
D.raw["client_list"] = lambda d: keep(d) if d["params"]["device_mac"] == ROOT else None
for q in (r, tplink.Deco(ud, "", D.password, now=now)): s = snap(q); check("Deco: одна точка збилася — «не знаємо», і під'єднатись це не заважає", [c["id"] for c in s["clients"]] == [low(TV)] and s["blind"] == [low(FAR)] and not s["whole"] and [d["clients"] for d in s["devices"]] == [1, None, 0])
D.raw["client_list"] = lambda d: {"client_list": keep({"params": {"device_mac": ROOT}})["client_list"]} if d["params"]["device_mac"] == "default" else None; r = tplink.Deco(ud, "", D.password, now=now); s = r.snapshot(); check("Deco: перелік лише без точки", [c["device"] for c in s["clients"]] == [None] and {d["clients"] for d in s["devices"]} == {None} and s["whole"] is True); D.raw["client_list"] = keep
D.broken["performance"] = (403, b""); b = tplink.Deco(ud, "", D.password, now=now); k = D.logins; check("Deco: сторінка рве сеанс — під'єднатись можна, і це не «хтось інший»", b.probe() and D.logins == k + 2); D.broken.clear()
D.raw["device_list"]["device_list"][1]["inet_status"] = "offline"; b = tplink.Deco(ud, "", D.password, now=now); b.snapshot(); k = D.logins
for _ in range(60): clock[0] += 60; b.snapshot()
check(f"Deco: без інтернету власника не викидаємо щодві хвилини ({D.logins - k})", D.logins - k <= 7); D.raw["device_list"]["device_list"][1]["inet_status"] = "online"
D.err = 403; k = D.logins; b = tplink.Deco(ud, "", D.password, now=now); check("Deco: увійшов інший", says(b.snapshot, "хтось інший", base.RouterBusy) and says(b.snapshot, "хтось інший", base.RouterBusy) and D.logins == k + 1); D.err = None; clock[0] += 200; check("Deco: потім входить", b.snapshot()["clients"])
b = tplink.Deco(ud, "", "wrong", now=now); k = D.logins; check("Deco: хибний пароль", says(b.probe, "не прийняв пароль", base.RouterAuth)); clock[0] += 9e6; says(b.probe, "", base.RouterAuth); check("Deco: удруге не йде", D.logins == k + 1)
D.err = 0; b = tplink.Deco(ud, "", D.password, now=now); check("Deco: вхід замкнено", says(b.probe, "замкнув", base.RouterAuth)); D.err = None
check("назва не в base64", tplink._name("TV-1") == "TV-1" and tplink._name("") == "" and tplink._name(b64("Кухня")) == "Кухня")

# ---- Omada ----
r = omada.Omada(uo, "id", "s3cret", now=now)
check("Omada: назва", r.probe() == {"name": "Дім", "model": "Omada", "version": "6.4.0"})
s = r.snapshot(); dev = {d["id"]: d for d in s["devices"]}; c = {x["id"]: x for x in s["clients"]}
check("Omada: пристрої без чужих", whole(s) and [(d["name"], d["kind"], d["state"], d["clients"]) for d in s["devices"]] == [("Шлюз", "gateway", "online", 1), ("Точка", "ap", "online", 1)] and dev[low(ROOT)]["uptime"] == 349261)
check("Omada: клієнти", set(c) == {low(PHONE), low(TV)} and (c[low(PHONE)]["band"], c[low(PHONE)]["tx"], c[low(PHONE)]["signal"], c[low(PHONE)]["device"]) == ("5", 866.7, -60, low(FAR)) and (c[low(TV)]["wired"], c[low(TV)]["port"], c[low(TV)]["device"]) == (True, "4", low(ROOT)))
check("Omada: радіо", [(x["band"], x["channel"], x["width"], x["power"], x["busy"], x["clients"]) for x in dev[low(FAR)]["radios"]] == [("2.4", 6, 20, 20, 35, 0), ("5", 36, 80, 23, None, 1)])
check("Omada: порожній порт WAN — не збій", [(w["name"], w["up"], w["speed"]) for w in s["wan"]] == [("WAN1", True, 1000)])
O.wan[0]["internetState"] = 0; check("Omada: інтернет зник", [w["up"] for w in r.snapshot()["wan"]] == [False]); O.wan[0]["internetState"] = 1
O.wan[0]["onlineDetection"] = 0; check("Omada: канал вищого роутера впав", [w["up"] for w in r.snapshot()["wan"]] == [False]); del O.wan[0]["onlineDetection"]
O.wan[0]["internetState"] = None; check("Omada: стан невідомий — не «немає»", [w["name"] for w in r.snapshot()["wan"]] == []); O.wan[0]["internetState"] = 0; clean = omada.Omada(uo, "id", "s3cret", now=now); check("Omada: після перезапуску лежать усі — кажемо про один", [(w["name"], w["up"]) for w in clean.snapshot()["wan"]] == [("WAN1", False)]); O.wan[0]["internetState"] = 1
O.nowan = True; check("Omada: стан WAN недоступний — решта знімка є", r.snapshot()["wan"] == [] and r.snapshot()["clients"]); O.nowan = False
O.calls.clear(); r.snapshot(); check("Omada: радіо питають рідше за знімок", not any("radios" in x for x in O.calls)); clock[0] += 601; r.snapshot(); check("Omada: і знову за 10 хв", sum("radios" in x for x in O.calls) == 1)
k = O.tokens; O.live = "інший"; r.snapshot(); check("Omada: маркер скинуто — один новий", O.tokens == k + 1); clock[0] += 7200; r.snapshot(); check("Omada: маркер вичерпано", O.tokens == k + 2)
b = omada.Omada(uo, "id", "wrong", now=now); k = O.tokens; check("Omada: хибний ключ", says(b.probe, "Client Secret", base.RouterAuth) and says(b.probe, "Client Secret", base.RouterAuth) and O.tokens == k + 1); clock[0] += 9e6; says(b.probe, "", base.RouterAuth); check("Omada: удруге ключ не йде", O.tokens == k + 1)
for why, word, kind in ((-44111, "Client Credentials", base.RouterAuth), (-1, "зараз не видає", base.RouterError)):
    O.why = why; b = omada.Omada(uo, "id", "s3cret", now=now); k = O.tokens; check(f"Omada: відмова {why}", says(b.probe, word, kind) and says(b.probe, word, kind) and O.tokens == k + 1)
O.why = None; clock[0] += 200; check("Omada: тимчасова відмова минула", b.probe()["name"] == "Дім")
O.deny = -1007; check("Omada: бракує прав — помилка", says(r.snapshot, "бракує прав", base.RouterError)); O.deny = -9; check("Omada: інша відмова", says(r.snapshot, "відхилив", base.RouterError)); O.deny = None
O.pages["clients"] = [{"mac": "C8%010X" % i, "wireless": False, "active": True} for i in range(2500)]; check("Omada: перелік сторінками", len(r.snapshot()["clients"]) == 2500)
check("Omada: не той пристрій", says(omada.Omada(ua, "id", "x", now=now).probe, "не схоже", base.RouterError))

# ---- разом із наглядом ----
class Conf:
    def __init__(self): self.d = {}
    def get(self, k, d=None): return self.d.get(k, d)
    def set(self, k, v): self.d[k] = v
f = types.SimpleNamespace(config=Conf(), journal=types.SimpleNamespace(add=lambda *a: None), run_engine_now=lambda _n: None); keys = {}
kr = types.SimpleNamespace(set_password=lambda s, a, p: keys.__setitem__(a, p), get_password=lambda s, a: keys.get(a), delete_password=lambda s, a: keys.pop(a))
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
net = n.Network(f, log, state=pathlib.Path(tempfile.mkdtemp()) / "a.json", keyring_fn=lambda: kr, now=now)
check("види з назвами полів", next(x for x in net.types() if x["id"] == "omada")["labels"] == {"user": "Client ID", "password": "Client Secret"})
rec = net.connect("tplink", ua, "", A.password); check("під'єднується лише паролем", rec["id"] == "tplink" and keys["router:tplink"] == A.password)
clock[0] += 120; net.tick(); check("нагляд: усе гаразд", net.links[-1]["state"] == "ok" and not net.confirmed)
g = net.diagnose("Телефон", 1); check("розбір працює", g["findings"] and g["online"])
net._live["tplink"]._now, net._live["tplink"]._shot = now, (0.0, None); A.err = "user conflict"; clock[0] += 200; net.tick(); check("людина в роутері: тихо", net.links[-1]["state"] == "unknown" and not net.confirmed)
for _ in range(4): clock[0] += 4 * 3600; net.tick()
check("пів дня без нагляду — новина", net.links[0]["state"] == "warn" and "пів дня" in net.links[0]["title"] and i18n.tr(net.links[0]["title"], "en").startswith("Router"))
check("під'єднання, коли людина на сторінці", refuses(net.connect, "tplink", ua, "", A.password, "tplink", has="Вийдіть з його сторінки")); A.err = None

# ---- один поганий погляд, далі все добре: через нагляд, з годинником, що йде під час сеансу ----
def watch(w, url, cls, kind, spoil, mend, minutes=60):
    net = n.Network(types.SimpleNamespace(config=Conf(), journal=f.journal, run_engine_now=lambda _n: None), log, state=pathlib.Path(tempfile.mkdtemp()) / "a.json", keyring_fn=lambda: kr, now=now)
    net.connect(kind, url, "", w.password); live = net._live[kind]; live._now, live._shot, inner = now, (0.0, None), live._look
    def slow(): out = inner(); clock[0] += 12; return out
    live._look = slow; net.tick(); start, looks, alarms, bad = clock[0], w.logins, set(), False
    while clock[0] < start + minutes * 60:
        clock[0] += 120
        if not bad and clock[0] - live._shot[0] >= live.EVERY: spoil(); bad = True; net.tick(); mend()
        else: net.tick()
        net.describe(); alarms |= set(net.confirmed)
    return alarms, [e["kind"] for e in net._own], w.logins - looks
dl = D.raw["device_list"]["device_list"]; del dl[2]      # стала поза мережею точка тут зайва
def one(d, key, bad): old = d[key]; return (lambda: d.__setitem__(key, bad)), (lambda: d.__setitem__(key, old))
check("Deco: супутник перезапускався в мить погляду — без тривоги", watch(D, ud, tplink.Deco, "deco", *one(dl[0], "group_status", "disconnected"))[0] == set())
check("Deco: інтернет мигнув — без тривоги", watch(D, ud, tplink.Deco, "deco", *one(dl[1], "inet_status", "offline"))[0] == set())
check("Deco: клієнта не було в одному погляді — не обрив", watch(D, ud, tplink.Deco, "deco", *one(D.raw, "client_list", lambda d: {"client_list": keep(d)["client_list"] if d["params"]["device_mac"] == ROOT else []}))[1] == [])
check("Deco: точка не віддала клієнтів — не обрив", watch(D, ud, tplink.Deco, "deco", *one(D.raw, "client_list", lambda d: keep(d) if d["params"]["device_mac"] == ROOT else None))[:2] == (set(), []))
check("Archer: інтернет мигнув — без тривоги", watch(A, ua, tplink.Archer, "tplink", *one(A.raw["all"], "wan_ipv4_ipaddr", "0.0.0.0"))[0] == set())
check("Archer: клієнта не було в одному погляді — не обрив", watch(A, ua, tplink.Archer, "tplink", *one(A.raw["all"], "access_devices_wired", []))[1] == [])
down = watch(D, ud, tplink.Deco, "deco", lambda: dl[1].update(inet_status="offline"), lambda: None); check("Deco: інтернету справді немає — тривога є", any("wan" in x for x in down[0])); dl[1]["inet_status"] = "online"
down = watch(D, ud, tplink.Deco, "deco", lambda: dl[0].update(group_status="disconnected"), lambda: None); check("Deco: точки справді немає — тривога є", any("dev" in x for x in down[0])); dl[0]["group_status"] = "connected"
got = watch(A, ua, tplink.Archer, "tplink", lambda: A.broken.update(all=(502, b"")), A.broken.clear); check("Archer: одна помилка читання — без тривоги", got[0] == set())
cpu = A.raw["all"].pop("cpu_usage", None); A.broken.update(perf=(200, b'{"success": true, "data": [1]}')); at = [5e6]
r_ = tplink.Archer(ua, "", A.password); r_._now = lambda: at[0]; was_ = A.logins, A.outs
for _ in range(10): refuses(r_.snapshot)
check(f"відповідь не тієї форми: один вхід, а не десять {A.logins - was_[0]}", A.logins - was_[0] == 1 and A.outs == was_[1] + 1); A.broken.clear(); A.raw["all"].update(cpu_usage=cpu)
check("зміни агентам недоступні", refuses(net.plan, "net_client_reconnect", {"client": "Телефон"}))

for mod, hints in ((tplink, [tplink.Archer.hint, tplink.Deco.hint, tplink.ODD, tplink.HTTPS]), (omada, [omada.Omada.hint, "Контролер Omada відхилив запит (код -1007)."])):
    src = ast.parse(pathlib.Path(mod.__file__).read_text(encoding="utf-8"))
    said = [x.args[0].value for x in ast.walk(src) if isinstance(x, ast.Call) and getattr(x.func, "id", getattr(x.func, "attr", "")) in ("RouterError", "RouterAuth", "_refuse") and x.args and isinstance(x.args[0], ast.Constant)]
    lost = [x for x in said + hints if i18n.tr(x, "en") == x]; check(f"усе перекладено: {mod.__name__} {lost}", len(said) >= 5 and not lost)
check("пароля немає в жодній помилці", len(HEARD) > 100 and not any(p in x for x in HEARD for p in ("s3cret", "wrong", A.password)))
check("усі підписи правильні", A.forged == L.forged == D.forged == 0)
for s in servers: s.shutdown()
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
