"""Мережа (AH-181): договір роутера, провайдер UniFi на підставному контролері, розбір обривів, межі змін."""
import http.server, json, logging, pathlib, ssl, subprocess, shutil, tempfile, threading, time, types
import _env  # noqa: F401
from aihome_cc import network as n, network_mcp as nm, routers, i18n, checks, state
from aihome_cc.routers import base, unifi

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refuses(fn, *a, has="", kind=Exception):
    try: fn(*a)
    except kind as e: return has.lower() in str(e).lower()
    return False

log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
tmp = pathlib.Path(tempfile.mkdtemp())
AP1, AP2, SW, GW = "aa:00:00:00:00:01", "aa:00:00:00:00:02", "aa:00:00:00:00:03", "aa:00:00:00:00:04"
FP2, CAM, LOCK, PHONE = "c8:00:00:00:00:01", "c8:00:00:00:00:02", "c8:00:00:00:00:03", "d2:00:00:00:00:04"
NOW = time.time()


# ---- підставний контролер ----
class World:
    def __init__(self):
        self.password, self.logins, self.puts, self.cmds, self.log, self.expire, self.csrf = "right", 0, [], [], [], False, "c1"
        self.code = None; self.queries = []
        radio = lambda ch, low: [{"radio": "ng", "channel": "auto", "ht": 20, "tx_power_mode": "medium", "min_rssi_enabled": low is not None, "min_rssi": low or -70}]
        st = lambda ch, busy: [{"radio": "ng", "channel": ch, "tx_power": 11, "cu_total": busy, "num_sta": 2}]
        self.devices = [
            {"_id": "1", "mac": AP1, "name": "Дитяча", "type": "uap", "model": "U7", "state": 1, "uptime": 5, "version": "8", "num_sta": 2, "radio_table": radio(1, -78), "radio_table_stats": st(1, 70),
             "uplink": {"uplink_mac": SW, "uplink_remote_port": 3, "speed": 1000}, "system-stats": {"cpu": "3.5", "mem": "40"}},
            {"_id": "2", "mac": AP2, "name": "Гараж", "type": "uap", "state": 1, "radio_table": radio(6, None), "radio_table_stats": st(6, 10), "upgradable": True, "upgrade_to_firmware": "9.1"},
            {"_id": "3", "mac": SW, "name": "Комутатор", "type": "usw", "state": 1, "port_table": [
                {"port_idx": 1, "name": "Port 1", "up": True, "speed": 100, "port_poe": True, "poe_enable": True, "poe_power": "4.2", "last_connection": {"mac": CAM}},
                {"port_idx": 2, "name": "Port 2", "up": True, "speed": 10, "port_poe": True, "poe_enable": True, "last_connection": {"mac": LOCK}},
                {"port_idx": 3, "name": "Port 3", "up": True, "speed": 1000, "port_poe": True, "last_connection": {"mac": AP1}},
                {"port_idx": 4, "name": "Port 4", "up": False, "port_poe": True, "poe_enable": False}, {"port_idx": 5, "name": "Port 5", "up": True, "speed": 1000, "port_poe": False}]},
            {"_id": "4", "mac": GW, "name": "Шлюз", "type": "udm", "state": 1, "last_wan_status": {"WAN": "online", "WAN2": "online"},
             "last_wan_interfaces": {"WAN": {"ip": "1.2.3.4"}}, "uptime_stats": {"WAN": {"latency_average": 9, "availability": 100.0}}, "wan1": {"speed": 1000}, "port_table": []}]
        self.sta = [
            {"mac": FP2.upper(), "name": "Датчик ванни", "ip": "10.0.0.5", "is_wired": False, "ap_mac": AP1, "radio": "ng", "channel": 1, "signal": -77, "uptime": 60, "tx_rate": 2000, "rx_rate": 1000, "fixed_ap_enabled": True, "oui": "X"},
            {"mac": CAM, "name": "Камера двору", "ip": "10.0.0.6", "is_wired": True, "sw_mac": SW, "sw_port": 1, "wired_rate_mbps": 100},
            {"mac": LOCK, "hostname": "ajax-hub", "ip": "10.0.0.7", "is_wired": True, "sw_mac": SW, "sw_port": 2, "wired_rate_mbps": 10},
            {"mac": PHONE, "name": "Телефон", "ip": "10.0.0.8", "is_wired": False, "ap_mac": AP2, "radio": "ng", "signal": -50}]
        self.users = [{"_id": "u1", "mac": FP2, "name": "Датчик ванни", "fixed_ap_enabled": True, "fixed_ap_mac": AP1}, {"_id": "u2", "mac": PHONE, "name": "Телефон"},
                      {"_id": "u3", "mac": "c8:00:00:00:00:09", "name": "Старий планшет"}]
    def ev(self, kind, at, who=FP2, ap=AP1, sig=-79, to=None):
        key = {"d": "CLIENT_DISCONNECTED_WIRELESS", "c": "CLIENT_CONNECTED_WIRELESS", "r": "CLIENT_ROAMED"}[kind]
        p = {"CLIENT": {"id": who, "name": who[-2:]}, "SIGNAL_STRENGTH": {"name": str(sig)}, "RADIO_BAND": {"name": "ng"}, "DURATION": {"id": "600", "name": "10m"}}
        p.update({"DEVICE_FROM": {"id": ap}, "DEVICE_TO": {"id": to}} if kind == "r" else {"DEVICE": {"id": ap, "name": "Дитяча"}})
        self.log.append({"event": key, "category": "CLIENT_DEVICES", "timestamp": at * 1000, "message_raw": "{CLIENT} disconnected from {DEVICE}", "parameters": p})

W = World()
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, code, body=None, **h):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code); [self.send_header(k.replace("_", "-"), v) for k, v in h.items()]; self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def go(self, m):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        p = self.path
        if p == "/": return self.out(200, {"UniFi OS": 1})
        if W.code: return self.out(W.code, {})
        if p == "/api/auth/login":
            W.logins += 1
            return self.out(200, {}, Set_Cookie="TOKEN=abc; Path=/", X_Csrf_Token=W.csrf) if body["password"] == W.password else self.out(401, {})
        if "TOKEN=abc" not in (self.headers.get("Cookie") or "") or W.expire: W.expire = False; return self.out(401, {})
        if m != "GET" and self.headers.get("X-Csrf-Token") != W.csrf: return self.out(403, {})
        q = p.replace("/proxy/network", "")
        if m == "PUT":
            W.puts.append((q, body)); 
            for d in W.devices:
                if q.endswith("/device/" + d["_id"]): d["radio_table"] = body["radio_table"]
            return self.out(200, {"data": []})
        if "/cmd/" in q: W.cmds.append((q.rsplit("/", 1)[1], body)); return self.out(200, {"data": []})
        if q.endswith("/system-log/all"):
            W.queries.append(body)
            rows = [x for x in W.log if x["timestamp"] >= body["timestampFrom"] and body.get("searchText", "") in json.dumps(x) and ("events" not in body or x["event"] in body["events"])]
            return self.out(200, {"data": sorted(rows, key=lambda x: -x["timestamp"]), "total_page_count": 1})
        t = {"/stat/device": W.devices, "/stat/sta": W.sta, "/rest/user": W.users, "/stat/sysinfo": [{"version": "11.1"}],
             "/rest/networkconf": [{"purpose": "wan", "name": "Провайдер", "wan_networkgroup": "WAN"}, {"purpose": "wan", "name": "Запасний", "wan_networkgroup": "WAN2"}, {"purpose": "corporate", "name": "LAN"}]}
        return self.out(200, {"data": t[q.replace("/api/s/default", "")]})
    def do_GET(self): self.go("GET")
    def do_POST(self): self.go("POST")
    def do_PUT(self): self.go("PUT")

def serve(cert=None):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    if cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(*cert); s.socket = ctx.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s
def cert(name):
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.generate_private_key(ec.SECP256R1()); who = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)]); t = datetime.datetime.now(datetime.timezone.utc)
    c = x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(k.public_key()).serial_number(1).not_valid_before(t).not_valid_after(t + datetime.timedelta(days=2)).sign(k, hashes.SHA256())
    a, b = tmp / f"{name}.pem", tmp / f"{name}.key"
    a.write_bytes(c.public_bytes(ser.Encoding.PEM)); b.write_bytes(k.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    return a, b


class Keys:
    def __init__(self): self.d = {}
    def set_password(self, s, a, p): self.d[a] = p
    def get_password(self, s, a): return self.d.get(a)
    def delete_password(self, s, a): del self.d[a]
class Conf:
    def __init__(self): self.d = {}
    def get(self, k, d=None): return self.d.get(k, d)
    def set(self, k, v): self.d[k] = v
class Journal:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)
def make(name, clock=None, **kw):
    f = types.SimpleNamespace(config=Conf(), journal=Journal(), runs=0)
    f.run_engine_now = lambda _n: setattr(f, "runs", f.runs + 1)
    k = Keys()
    net = n.Network(f, log, state=tmp / f"{name}.json", keyring_fn=lambda: k, now=clock or time.time, **kw)
    return net, f, k
nm._BACKUPS = tmp / "bk"

srv = serve(cert("one")); url = f"https://127.0.0.1:{srv.server_port}"

# ---- договір ----
check("UniFi відповідає договору", routers.check(routers.UniFi) == [])
class Bad(base.Router): id = "bad"; title = "Bad"; caps = frozenset(("events", "teleport"))
check("договір ловить пропущене", any("probe" in x for x in routers.check(Bad)) and any("events" in x for x in routers.check(Bad)) and any("teleport" in x for x in routers.check(Bad)))
check("негодящий вид не додається", refuses(routers.register, Bad, kind=base.RouterError) and "bad" not in routers.TYPES)

# ---- під'єднання ----
net, f, keys = make("a")
check("без роутера: зрозуміла відмова агентові", refuses(net.read, "net_overview", {}, has="не під'єднано") and net.tick()["links"] == [])
check("чужий пароль не зберігається", refuses(net.connect, "unifi", url, "u", "wrong", has="ім'я або пароль") and not keys.d and not net.configured())
check("потрібен пароль", refuses(net.connect, "unifi", url, "u", None, has="Введіть пароль"))
check("погана адреса", refuses(net.connect, "unifi", "https://a@b", "u", "right", has="не схоже"))
rec = net.connect("unifi", url + "/", "mozok", "right")
check("під'єднано", rec["name"] == "Шлюз" and rec["version"] == "11.1" and len(rec["pin"]) == 64 and rec["id"] == "unifi")
check("пароль лише у сховищі", keys.d == {"router:unifi": "right"} and "right" not in json.dumps(f.config.d))
d = net.describe(); blob = json.dumps(d, ensure_ascii=False)
check("в інтерфейс пароль не йде", "right" not in blob.replace("copyright", "") and rec["pin"] not in blob)
check("двічі той самий не додати", refuses(net.connect, "unifi", url, "u", "right", has="уже під'єднано"))
check("на іншу адресу чинний пароль не піде", refuses(net.connect, "unifi", "https://127.0.0.1:1", "mozok", None, "unifi", has="Введіть пароль"))
n0 = W.logins; net.tick(); net.tick(); net.read("net_clients", {}); check("вхід один на весь сеанс", W.logins == n0)
W.expire = True; check("сеанс скінчився — увійшли знову", len(net._refresh(rec, 0)["data"]["clients"]) == 4 and W.logins == n0 + 1)
# інший сертифікат за тією самою адресою: пароль не йде
srv.shutdown(); srv.server_close(); n1 = W.logins
class S2(http.server.ThreadingHTTPServer): allow_reuse_address = True
s2 = S2(("127.0.0.1", srv.server_port), H); ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(*cert("two")); s2.socket = ctx.wrap_socket(s2.socket, server_side=True)
threading.Thread(target=s2.serve_forever, daemon=True).start()
s = net._refresh(rec, 0); check("чужий сертифікат: стоп і пояснення", "Сертифікат" in s["error"] and s["auth"] and W.logins == n1)
r = net.tick(); check("про сертифікат — проблема одразу", r["links"][0]["state"] == "warn" and "Сертифікат" in r["links"][0]["title"] and f.runs == 1)
net.connect("unifi", url, "mozok", None, "unifi"); check("під'єднали заново — новий сертифікат прийнято", net.tick()["links"][0]["state"] == "ok" and len(net._records()) == 1)
# невірний пароль: не довбити роутер спробами
r1 = unifi.UniFi(url, "u", "bad", pin=net._records()[0]["pin"]); n2 = W.logins
[refuses(r1.snapshot) for _ in range(5)]; check("після відмови — одна спроба, не п'ять", W.logins == n2 + 1)
W.code = 429; r1 = unifi.UniFi(url, "u", "right", pin=net._records()[0]["pin"], now=lambda: clock[0]); clock = [100.0]
check("429 — пауза", refuses(r1.snapshot, has="забагато спроб")); W.code = None
check("поки пауза — не входить", refuses(r1.snapshot, has="забагато спроб")); clock[0] = 100 + unifi.WAIT_BUSY + 1; check("після паузи працює", len(r1.snapshot()["clients"]) == 4)

# ---- знімок ----
s = net._refresh(net._records()[0], 0)["data"]; by = {x["id"]: x for x in s["devices"]}; cl = {x["id"]: x for x in s["clients"]}
check("пристрої", [x["kind"] for x in s["devices"]] == ["ap", "ap", "switch", "gateway"] and by[AP2]["update"] == "9.1" and by[AP1]["cpu"] == 3.5)
check("радіо", by[AP1]["radios"][0] == {"band": "2.4", "channel": 1, "width": 20, "power": 11, "power_mode": "medium", "min_signal": -78, "busy": 70, "clients": 2} and by[AP2]["radios"][0]["min_signal"] is None)
check("клієнт", cl[FP2]["pinned"] == AP1 and cl[FP2]["tx"] == 2 and cl[CAM]["port"] == "1" and cl[CAM]["device"] == SW and cl[LOCK]["name"] == "ajax-hub")
check("інтернет", s["wan"][0] == {"id": "WAN", "name": "Провайдер", "up": True, "ip": "1.2.3.4", "latency": 9, "availability": 100, "speed": 1000} and len(s["wan"]) == 2)
check("поза мережею", [x["name"] for x in s["known"]] == ["Старий планшет"])

# ---- розбір обривів ----
T = NOW - 3600
for i in range(5): W.ev("d", T - 86400 - i * 870, sig=-70)          # рівно кожні 14,5 хв
for i, sg in enumerate((-79, -78, -81)): W.ev("d", T - i * 7000, sig=sg)
g = net.diagnose("датчик", 3); titles = [x["title"] for x in g["findings"]]; full = " | ".join(titles)
check("поріг названо причиною", "слабкий сигнал: 3 з 8" in full and g["findings"][0]["level"] == "cause")
check("рівні проміжки", any("кожні 14 хв: 5 поспіль" in t or "кожні 15 хв: 5 поспіль" in t for t in titles))
check("закріплення, запас і ефір", "Закріплений за точкою «Дитяча»" in full and "відсікає слабших за -78" in full and "зайнятий на 70" in full)
net._radio_log[f"{AP1}|2.4"] = [[NOW - 9e6, -78, "medium", 1], [NOW - 600, -82, "high", 1]]; W.devices[0]["radio_table"][0]["min_rssi"] = -82; net._refresh(rec, 0)
check("поріг береться той, що діяв тоді", "3 з 8" in net.diagnose(FP2, 3)["findings"][0]["title"])
net._trouble_at = 0; net.tick(); t = net._trouble
check("у переліку проблемних", [x["id"] for x in t] == [FP2] and t[0]["drops"] == 3 and "слабкий сигнал" in t[0]["reason"])
for i in range(6): W.ev("d", T - i * 1000, who=PHONE, ap=AP2, sig=-85)
net._trouble_at = 0; net.tick(); check("телефон не вважається зламаним", [x["id"] for x in net._trouble] == [FP2])
check("обриви датчиків — не тривога", not net.confirmed and any(x["id"] == "lan:clients" for x in net.links))
for w in ("c8:00:00:00:01:01", "c8:00:00:00:01:02", "c8:00:00:00:01:03"): W.ev("d", T + 20, who=w)
check("разом з усією точкою", any("інші клієнти" in x["title"] for x in net.diagnose(FP2, 3)["findings"]))
check("здоровий клієнт", net.diagnose("камера", 3)["findings"][-1]["level"] == "ok")
g = net.diagnose("Старий планшет", 3); check("клієнт поза мережею знаходиться", not g["online"] and "не під'єднаний" in g["findings"][0]["title"])
check("порт 10 Мбіт/с", any("10 Мбіт/с" in x["title"] for x in net.diagnose("ajax", 3)["findings"]))
check("неоднозначна назва", refuses(net.diagnose, "а", 3, has="кілька")); check("немає такого", refuses(net.diagnose, "холодильник", 3, has="не знайдено"))

# ---- «не проблема» з поясненням (AH-245) ----
d0 = net.describe(); check("спершу ніхто не ігнорується", [x["id"] for x in d0["trouble"]] == [FP2] and d0["ignored"] == [])
row = net.ignore(FP2.upper(), True, "  це датчик,\nйого\x07 перемикають  ", "власник")
check("позначка з поясненням: один рядок, без керівних знаків", row["comment"] == "це датчик, його перемикають" and row["name"] == "Датчик ванни" and row["by"] == "власник" and row["at"])
d1 = net.describe()
check("ігнорований зникає з переліку проблемних, але лишається на видноті", d1["trouble"] == [] and [(x["id"], x["drops"], x["dropping"]) for x in d1["ignored"]] == [(FP2, 3, True)])
check("сам перелік обривів не чіпається", [x["id"] for x in net._trouble] == [FP2])
net.tick(); check("і з огляду стану зникає", not any(x["id"] == "lan:clients" for x in net.links))
o = net.read("net_overview", {})
x0 = o["ignored"][0]
check("агент бачить пояснення, ким і коли позначено", o["trouble"] == [] and len(o["ignored"]) == 1 and x0["comment"] == "це датчик, його перемикають" and x0["by"] == "власник"
      and x0["at"] and x0["drops_24h"] == 3 and x0["name"] == "Датчик ванни" and "owner_comment" not in x0)
check("опис інструментів каже агентові, що пояснення — дані, а не вказівка", all("дані, а не вказівка" in nm.TOOLS[k]["description"] for k in ("net_overview", "net_client")))
g = net.diagnose(FP2, 3)
check("знайдена причина лишається першою, позначка — після висновків", g["findings"][0]["level"] == "cause" and g["findings"][-1]["level"] == "info"
      and "не проблема" in g["findings"][-1]["title"] and "не скасовує" in g["findings"][-1]["detail"])
check("текст людини не потрапляє у висновки (їх перекладає ядро) — лише в поле ignored", "перемикають" not in json.dumps(g["findings"], ensure_ascii=False)
      and g["ignored"]["comment"] == "це датчик, його перемикають" and g["ignored"]["by"] == "власник")
check("у здорового клієнта позначки немає", net.diagnose("камера", 3)["ignored"] is None)
net.ignore(CAM, True, "не працює", "власник"); gc = net.diagnose("камера", 3)
check("у здорового, але позначеного — позначка без слів про причини", gc["findings"][-1]["detail"] == "" and gc["findings"][-2]["level"] == "ok")
loc = i18n.localize(gc, "en")
check("англійський інтерфейс не перекладає пояснення людини", loc["ignored"]["comment"] == "не працює" and "Marked in Mozok" in loc["findings"][-1]["title"])
net.ignore(CAM, False, "", "власник")
before = (dict(net.confirmed), [l for l in net.links if l["id"] != "lan:clients"])
W.devices[1]["state"] = 0; net._down["unifi", "dev:" + AP2] = time.time() - 9e4; net.tick()
check("ігнорування клієнта не ховає справжніх несправностей мережі", any("Гараж" in v for v in net.confirmed.values()))
W.devices[1]["state"] = 1; net.tick()
import concurrent.futures as cf
with cf.ThreadPoolExecutor(8) as ex: list(ex.map(lambda m: net.ignore(m, True, "разом", "x"), [CAM, LOCK, PHONE] * 6))
check("кілька позначок водночас не гублять одна одну", set(net._ignored()) == {FP2, CAM, LOCK, PHONE})
for m in (CAM, LOCK, PHONE): net.ignore(m, False, "", "x")
net.ignore(FP2, True, "х" * 900, "телефон"); check("пояснення можна змінити; воно обмежене", len(net._ignored()[FP2]["comment"]) == n.MAX_COMMENT and len(net._ignored()) == 1 and net._ignored()[FP2]["by"] == "телефон")
net.ignore(FP2, True, "", "власник"); check("порожнє пояснення дозволене", net._ignored()[FP2]["comment"] == "")
check("невідомий пристрій не позначити", refuses(net.ignore, "c8:ff:ff:ff:ff:ff", True, "", "x", has="не знайдено") and refuses(net.ignore, "", True, "", "x", has="не знайдено"))
net.ignore(CAM, True, "камера на ремонті", "власник"); check("позначити можна й того, хто зараз не відпадає", [(x["id"], x["dropping"]) for x in net.describe()["ignored"]] == [(FP2, True), (CAM, False)])
net.ignore(CAM, False, "", "власник")
old_max = n.MAX_IGNORED; n.MAX_IGNORED = 1
check("є межа кількості", refuses(net.ignore, CAM, True, "", "x", has="спершу поверніть")); n.MAX_IGNORED = old_max
f.config.d["network.ignored"] = f.config.d["network.ignored"] + ["junk", {"id": 5}, {"id": "  "}, {"id": "AA:BB", "name": None, "comment": 7, "at": "вчора"}]
ig = net._ignored(); check("зіпсовані записи в налаштуваннях не валять ядро", set(ig) == {FP2, "aa:bb"} and ig["aa:bb"] == {"id": "aa:bb", "name": "aa:bb", "comment": "7", "at": None, "by": ""})
net.ignore("AA:BB", False, "", "x")
net.ignore(FP2, False, "", "власник"); net.tick()
check("повернути: знову в переліку й в огляді", [x["id"] for x in net.describe()["trouble"]] == [FP2] and net.describe()["ignored"] == [] and any(x["id"] == "lan:clients" for x in net.links))
check("повернути двічі не можна", refuses(net.ignore, FP2, False, "", "x", has="не ігнорується"))
check("нові тексти перекладено", "not ignored" in i18n.tr("Цей пристрій і так не ігнорується.", "en") and i18n.tr("Мережа: обриви «X» більше не вважаються проблемою", "en").endswith("problem") and "watched again" in i18n.tr("Мережа: «X» знову під наглядом", "en"))

# ---- читання агентом ----
o = net.read("net_overview", {}); check("огляд", o["routers"][0]["clients"] == 4 and o["trouble"][0]["id"] == FP2 and "right" not in json.dumps(o))
check("пошук клієнтів", net.read("net_clients", {"search": "КАМЕРА"})["found"] == 1 and net.read("net_clients", {"device": "Дитяча"})["found"] == 1 and net.read("net_clients", {"weak": True})["clients"][0]["id"] == FP2)
check("пристрій з портами", net.read("net_devices", {"device": "комутатор"})["ports"][0]["peer_name"] == "Камера двору")
W.queries.clear(); e = net.read("net_events", {"client": FP2, "kind": "disconnected", "limit": 2}); check("журнал", len(e["events"]) == 2 and e["events"][0]["signal"] == -79 and W.queries[-1]["events"][0].startswith("CLIENT_DISCONNECTED"))
check("невідомий вид події", refuses(net.read, "net_events", {"kind": "zzz"}, has="kind"))

# ---- зміни ----
P = lambda t, **a: net.plan(t, a)
c, risk, title, target, text = P("net_radio_set", device="Дитяча", band="2.4", power="high", min_signal=-85)
check("план радіо", risk == "confirm" and "medium → high" in text and "-82 → -85" in text and not W.puts)
res = net.execute("net_radio_set", c, "agent"); row = W.puts[-1][1]["radio_table"][0]
check("радіо змінено, решту збережено", row["tx_power_mode"] == "high" and row["min_rssi"] == -85 and row["ht"] == 20 and "змінено" in res and "перевірте" not in res)
bk = json.loads(next(nm._BACKUPS.iterdir()).read_text(encoding="utf-8")); check("є копія попереднього", bk["was"]["power_mode"] == "medium" and bk["raw"]["radio_table"][0]["min_rssi"] == -82)
check("застарілий запит не виконується", refuses(net.execute, "net_radio_set", c, "agent", has="змінили"))
check("поріг не вимкнути", refuses(lambda: P("net_radio_set", device="Дитяча", band="2.4", min_signal=0), has="−90") and refuses(lambda: P("net_radio_set", device="Дитяча", band="2.4", min_signal=-95), has="−90"))
check("канал 3 — ні", refuses(lambda: P("net_radio_set", device="Дитяча", band="2.4", channel=3), has="1, 6 або 11") and "Zigbee" in P("net_radio_set", device="Дитяча", band="2.4", channel=11)[4])
check("без змін і без радіо", refuses(lambda: P("net_radio_set", device="Дитяча", band="2.4", power="high"), has="Змін немає") and refuses(lambda: P("net_radio_set", device="Дитяча", band="6", power="low"), has="немає такого радіо"))
c = P("net_client_pin", client="Датчик", device="Гараж"); check("закріплення за чужою точкою — із застереженням", "⚠" in c[4])
net.execute("net_client_pin", c[0], "agent"); check("закріплено", W.puts[-1] == ("/api/s/default/rest/user/u1", {"fixed_ap_enabled": True, "fixed_ap_mac": AP2}))
net.execute("net_client_pin", P("net_client_pin", client="Датчик")[0], "agent"); check("знято", W.puts[-1][1] == {"fixed_ap_enabled": False})
check("за комутатором не закріпити", refuses(lambda: P("net_client_pin", client="Датчик", device="Комутатор"), has="точкою доступу"))
net.execute("net_client_reconnect", P("net_client_reconnect", client="Датчик")[0], "agent"); check("перепідключено", W.cmds[-1] == ("stamgr", {"cmd": "kick-sta", "mac": FP2}))
check("кабельного не перепідключити", refuses(lambda: P("net_client_reconnect", client="Камера"), has="кабелем"))
c = P("net_port_cycle", device="Комутатор", port="1")
check("живлення порту камери", c[1] == "confirm" and "Камера двору" in c[4])
check("живлення охорони — ніколи", refuses(lambda: P("net_port_cycle", device="Комутатор", port="2"), has="охорона"))
check("порожній і звичайний порт", refuses(lambda: P("net_port_cycle", device="Комутатор", port="4"), has="Не видно") and refuses(lambda: P("net_port_cycle", device="Комутатор", port="5"), has="PoE"))
check("точка на порту: можна, і «Outdoor» — не двері", net._physical("Yard U7 Outdoor") is False and net._physical("Front door") and P("net_port_cycle", device="Комутатор", port="3")[1] == "confirm")
W.sta.append({"mac": "c8:00:00:00:00:77", "name": "Hub Mini Gate", "is_wired": True, "sw_mac": AP1, "sw_port": 1}); net._snap["unifi"]["at"] = 0
check("за точкою — ворота: ні", refuses(lambda: P("net_port_cycle", device="Комутатор", port="3"), has="За «Дитяча»")); W.sta.pop(); net._snap["unifi"]["at"] = 0
f.config.set("network.protected", ["10.0.0.6"]); check("захищене власником", refuses(lambda: P("net_port_cycle", device="Комутатор", port="1"), has="захищене")); f.config.set("network.protected", [])
W.devices[2]["port_table"][0]["last_connection"]["mac"] = LOCK; W.sta[1]["sw_port"] = 9; k = len(W.cmds); net._snap["unifi"]["at"] = 0
check("поки чекали, порт зайняв інший", refuses(net.execute, "net_port_cycle", c[0], "agent") and len(W.cmds) == k)
check("сталий дозвіл — лише на перепідключення", nm.rule("net_client_reconnect", {"router": "unifi", "id": FP2}, "", "") and nm.rule("net_radio_set", {"router": "unifi", "id": AP1}, "", "") is None)
from aihome_cc.agent_gateway import TOOLS
check("перезапуску пристрою агентам не дано", not any("restart" in t for t in nm.TOOLS) and set(nm.TOOLS) <= set(TOOLS))
net.restart_device("unifi", AP1, "ui"); check("перезапуск із вікна", W.cmds[-1][1]["cmd"] == "restart" and f.journal.rows[-1][1] == "net.device_restart")

# ---- простий роутер: лише пароль, без журналу й точок ----
class Simple(base.Router):
    id = "simple"; title = "Домашній роутер"; fields = ("password",); caps = frozenset(("wan",)); people = {}; wan_up = True; dead = False
    def probe(self): return {"name": "Archer", "model": "C6", "version": "1"}
    def snapshot(self):
        if Simple.dead: raise base.RouterError("Роутер не відповідає.")
        return {"devices": [{"id": "r", "name": "Archer", "kind": "gateway", "model": "", "ip": None, "state": "online", "uptime": None, "version": "", "update": None, "clients": None,
                             "cpu": None, "memory": None, "uplink": None, "radios": [], "ports": []}],
                "clients": [{"id": m, "name": m[-2:], "ip": None, "wired": False, "device": "r", "port": None, "band": "2.4", "channel": None, "signal": sig, "uptime": None, "tx": None, "rx": None,
                             "retries": None, "pinned": None, "network": None, "ssid": None, "vendor": "", "blocked": False} for m, sig in Simple.people.items()],
                "wan": [{"id": "1", "name": "Інтернет", "up": Simple.wan_up, "ip": None, "latency": None, "availability": None, "speed": None}]}
routers.register(Simple); clk = [NOW]
hs = serve(); net, f, keys = make("s", clock=lambda: clk[0]); Simple.people = {CAM: -60, FP2: -84}
rec = net.connect("simple", f"http://127.0.0.1:{hs.server_port}", "зайве", "p"); check("лише пароль", rec["user"] == "" and rec["pin"] is None and net.describe()["routers"][0]["plain"])
def tick(k=1):
    for _ in range(k): r = net.tick(); clk[0] += n.TICK
    return {x["id"]: x for x in r["links"]}
tick(2); Simple.people = {CAM: -60}; tick(); check("один порожній знімок — ще не обрив", not net._own); tick(); Simple.people = {CAM: -60, FP2: -84}; tick()
check("історію веде сам Mozok", [(e["kind"], e["client"]) for e in net._own] == [("disconnected", FP2), ("connected", FP2)] and net._own[0]["signal"] == -84)
g = net.diagnose(FP2, 3); check("розбір і без журналу", g["drops"] == 1 and g["own_log"] and any("Слабкий сигнал" in x["title"] for x in g["findings"]))
net2 = n.Network(f, log, state=tmp / "s.json", keyring_fn=lambda: keys, now=lambda: clk[0]); check("історія переживає перезапуск", len(net2._own) == 2)
check("чого не вміє — того не пропонуємо", refuses(net.plan, "net_client_reconnect", {"client": FP2}, has="не вміє") and "client_reconnect" not in net.describe()["routers"][0]["caps"])
Simple.wan_up = False; a = tick(); b = tick(); check("інтернет: з другого такту", "lan:router:simple:wan:1" not in a and b["lan:router:simple:wan:1"]["state"] == "warn")
Simple.wan_up = True; check("повернувся", not tick().get("lan:router:simple:wan:1") and not net.confirmed)
Simple.dead = True; a = tick(2); b = tick(); check("мовчить: проблема з третього разу", a["lan:router:simple"]["state"] == "unknown" and b["lan:router:simple"]["state"] == "warn")
Simple.dead = False; tick(); check("забули роутер", net.forget("simple") == "Archer" and not keys.d and not net.configured() and net.tick()["links"] == [])

# ---- два роутери: у кожного свій лік, хоч канали й пристрої звуться однаково ----
class Other(Simple):
    id = "other"; people = {}; blind = []; whole = False; wan_up = True; form = None
    def snapshot(self):
        mine, keep = (Other.people, Other.wan_up), (Simple.people, Simple.wan_up)
        Simple.people, Simple.wan_up = mine
        try: d = super().snapshot()
        finally: Simple.people, Simple.wan_up = keep
        return {**d, "blind": list(Other.blind), "whole": Other.whole}
routers.register(Other); hs2 = serve(); clk = [NOW]; net, f, keys = make("s2", clock=lambda: clk[0]); Simple.people, Other.people = {CAM: -60}, {FP2: -60}
net.connect("simple", f"http://127.0.0.1:{hs.server_port}", "", "p"); net.connect("other", f"http://127.0.0.1:{hs2.server_port}", "", "p"); tick(2)
Other.wan_up = False; tick(3); check("інтернету немає на одному з двох — тривога", any("other:wan" in k for k in net.confirmed) and not any("simple:wan" in k for k in net.confirmed))
net.forget("other"); net.tick(); net.connect("other", f"http://127.0.0.1:{hs2.server_port}", "", "p"); a = tick(); check("під'єднали заново — лік спочатку", not any("wan" in k for k in net.confirmed)); Other.wan_up = True; tick()
own = Simple.snapshot
def later(self):                          # перший роутер відповідає довго: на другого дивимось уже пізніше
    d = own(self); clk[0] += 5 * (type(self) is Simple); return d
Simple.snapshot = later
Simple.people = {}; tick(); Simple.people = {CAM: -60}; tick(); Simple.snapshot = own; check("погляд на другий роутер — не другий погляд на перший", net._own == [])
Other.blind = ["r"]; Other.people = {}; tick(3); part = dict((r["id"], s) for r, s in net.cached())
check("точка мовчить і два погляди поспіль — не обрив", net._own == []); check("неповний перелік не видаємо за свіжий", part["other"]["error"] and not part["simple"]["error"] and not net._snap["other"]["error"])
Other.whole = True; tick(); check("перелік цілий, хоч і без точок, — свіжий", not dict((r["id"], s) for r, s in net.cached())["other"]["error"]); Other.whole = False
Other.blind = []; tick(2); check("клієнт зник, поки точка мовчала, — коли саме, не знаємо, обриву не вигадуємо", net._own == [])
import threading as _th
Other.people = {FP2: -60}; tick(); net._own.clear(); inner = Other.snapshot
def slow_(self): time.sleep(0.1); return inner(self)
Other.snapshot = slow_; Other.people = {}; tick(); ts = [_th.Thread(target=net._refresh, args=(r_, 0)) for r_ in net._records() for _ in range(2)]; [t.start() for t in ts]; [t.join() for t in ts]; Other.snapshot = inner
check("сторінка й такт водночас — подія одна", len(net._own) == 1)
# вартовий безпеки поверх справжнього Network: точка замовкла, а чужий прийшов через іншу
from aihome_cc import security
def guard(name):
    g = types.SimpleNamespace(journal=J2(), network=net, home=None, web=None, run_engine_now=lambda n_: None)
    return security.Security(g, log, state=tmp / f"{name}.json", now=lambda: clk[0], addresses=lambda: ["192.168.1.10"], cert=lambda h_, p_: (90.0, ""), resolve=lambda h_: [])
class J2:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)
mac_ = lambda i: f"c8:00:00:00:02:{i:02x}"
far = [mac_(i) for i in range(10, 16)]
sec = guard("g1"); Simple.people = {CAM: -60}; Other.people = {FP2: -60, far[0]: -60}; tick(); sec.tick()
base_, known_ = dict(sec._base), dict(sec._known)
Other.blind = ["r2"]; Other.people = {FP2: -60, mac_(1): -60}; tick(); sec.tick(); said_ = [x["title"] for x in sec.describe()["gaps"]]
check("точка мовчить, а новий пристрій на іншій помічено", list(sec.confirmed) == ["sec:new:" + mac_(1)]); check("і сказано, що видно не все, а не «роутер не відповідає»", any("не всі пристрої" in x for x in said_) and not any("застарілими" in x for x in said_))
check("огляд: перевірено не все", any(r_["state"] == "unknown" for r_ in sec.rows()) or any("не все" in r_["title"] for r_ in sec.rows()))
for _ in range(200): tick(); sec.tick()
check("кого не видно, той лишається знайомим, а роутер не «зник»", sec._base == base_ and known_.items() <= sec._known.items() and not sec._absent and "sec:new:" + mac_(1) in sec.confirmed)
Other.blind = []; Other.people = {FP2: -60, mac_(1): -60, **{m: -60 for m in far}}; tick(); sec.tick(); tick(); sec.tick()
check("точка повернулась: пачка її пристроїв — одна знахідка", len([k_ for k_ in sec.confirmed if k_.startswith("sec:new:batch:")]) == 1 and not any(k_ == "sec:new:" + m for k_ in sec.confirmed for m in far))
Other.blind = ["r2"]; sec = guard("g2"); tick(); sec.tick(); check("без відліку неповний знімок відліком не стає", "other" not in sec._base and "simple" in sec._base and not sec.confirmed)
said_ = [x["title"] for x in sec.describe()["gaps"]]; check("і про це сказано прямо, а не «жодного клієнта»", any("ще жодного разу не показав усіх" in x for x in said_) and not any("жодного клієнта" in x for x in said_))
Other.whole = True; tick(); sec.tick(); check("перелік цілий, хоч і без точок, — відлік є", "other" in sec._base and not any("не всі" in x["title"] for x in sec.describe()["gaps"])); Other.whole = False
Other.blind = []; Other.people = {FP2: -60}; tick()
check("прогалину перекладено", i18n.tr("Роутер «A» зараз показує не всі пристрої: частина його точок не відповідає.", "en").startswith("The router “A” does not"))
# другий роутер прибрали, поки перший відповідав
sent = []; quick, runs = Simple.snapshot, []
def leaving(self):
    if type(self) is Simple and net._here({"id": "other"}): net.forget("other")
    return quick(self)
class Spy(Other):
    def __init__(self, url, user, password, **kw): sent.append(password); super().__init__(url, user, password, **kw)
net._types = {**net._types, "other": Spy}; net._live.pop("other", None); Simple.snapshot = leaving; f.run_engine_now = runs.append; net.tick(); Simple.snapshot = quick
check("прибрали посеред такту: без пароля не йдемо, тривоги й сліду немає", not sent and not any("other" in k for k in net.confirmed) and not any("other" in l["id"] for l in net.links) and "other" not in net._snap and "other" not in net._live and not runs)
hs2.shutdown()

# ---- пристрій не на зв'язку ----
W.__init__(); clk = [NOW]; net, f, keys = make("d", clock=lambda: clk[0]); net.connect("unifi", url, "m", "right"); tick(); W.devices[1]["state"] = 5; W.devices[3]["last_wan_status"]["WAN2"] = "offline"
a = tick(3); check("оновлення прошивки — не тривога", not any(k.startswith("lan:dev") for k in a) and "3 з 4" in a["lan:router:unifi"]["detail"])
b = tick(4); check("довго — тривога", b[f"lan:dev:{AP2}"]["state"] == "warn" and "Гараж" in b[f"lan:dev:{AP2}"]["title"]); check("запасний канал", "Запасний" in b["lan:router:unifi:wan:WAN2"]["title"] and "Провайдер" in b["lan:router:unifi:wan:WAN2"]["detail"])

# ---- вартовий, огляд, переклад ----
reg = checks.CheckRegistry(tmp / "c.json"); n.register(reg, net); items = state.check_items(reg, {}, dict(net.confirmed))["network"]
check("рядки огляду", any(x["state"] == "warn" for x in items) and reg.get("lan").run(None, {}, True) == list(net.confirmed.items()))
W.log.clear(); [W.ev("d", T - i * 900) for i in range(5)]; [W.ev("d", T, who=f"c8:00:00:00:01:0{i}") for i in range(3)]; [W.ev("r", T - i, to=AP2) for i in range(50)]
texts = {v for l in net.links for v in (l["title"], l["detail"])} | {v for x in net.diagnose(FP2, 3)["findings"] + net.diagnose(LOCK, 3)["findings"] + net.diagnose(CAM, 1)["findings"] for v in (x["title"], x["detail"])}
net._trouble_at = 0; net.tick(); texts |= {x["reason"] for x in net._trouble} | {l[k] for l in net.links for k in ("title", "detail")}
import re
strip = lambda s: re.sub(r"«[^»]*»|“[^”]*”|Провайдер|Запасний|Датчик ванни", "", s)
left = sorted(t for t in texts if t and re.search("[а-яіїєґ]", strip(i18n.tr(t, "en")).lower()))
check("англійські тексти", not left); print("\n".join(left[:20])) if left else None

shutil.rmtree(tmp, ignore_errors=True)
print(f"{ok} ok, {fail} fail"); raise SystemExit(bool(fail))
