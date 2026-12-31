"""Провайдер Asus (AH-193) на підставному httpd: вхід, сеанс, замикання, знімок, AiMesh, зіпсований JSON старих прошивок."""
import base64, http.server, json, logging, threading, types, urllib.parse
import _env  # noqa: F401
from aihome_cc import i18n, network as n, routers
from aihome_cc.routers import asus, base

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def refuses(fn, *a, has="", kind=Exception):
    try: fn(*a)
    except kind as e: return has.lower() in str(e).lower()
    return False

ROOT, NODE, FAR = "04:00:00:00:00:01", "04:00:00:00:00:02", "04:00:00:00:00:03"
PHONE, TV, OLD, GONE = "C8:00:00:00:00:01", "C8:00:00:00:00:02", "C8:00:00:00:00:03", "C8:00:00:00:00:04"

class World:
    def __init__(self):
        self.password, self.logins, self.token, self.code, self.lock, self.agents, self.kick, self.page = "пароль+/=", 0, "t1", None, None, set(), 0, False
        self.nv = {"productid": "RT-AX88U", "odmpid": "", "firmver": "3.0.0.4", "buildno": "388", "extendno": "24199", "lan_hwaddr": ROOT, "lan_ipaddr": "192.168.50.1",
                   "sw_mode": "1", "wans_dualwan": "wan none", "wan0_state_t": "2", "wan0_sbstate_t": "0", "wan0_auxstate_t": "0", "wan0_ipaddr": "203.0.113.5",
                   "wan1_state_t": "0", "wl0_nband": "2", "wl0_radio": "1", "wl0_bw": "1", "wl0_user_rssi": "-70", "link_internet": "2", "wans_mode": "fo", "wl1_nband": "1", "wl1_radio": "1", "wl1_bw": "3", "wl1_user_rssi": "0"}
        self.live = {"maclist": [PHONE, TV, NODE], "ClientAPILevel": "2",
                     PHONE: {"name": "phone", "nickName": "Телефон", "ip": "192.168.50.20", "isOnline": "1", "isWL": "2", "rssi": "-61", "curTx": "866.7", "curRx": "780", "wlConnectTime": "01:02:03",
                             "amesh_papMac": NODE, "amesh_isRe": "0", "ssid": "Home", "vendor": "Apple", "internetMode": "allow"},
                     TV: {"name": "TV", "nickName": "", "ip": "192.168.50.21", "isOnline": "1", "isWL": "0", "rssi": "", "curTx": "", "curRx": "", "wlConnectTime": "00:00:00", "amesh_papMac": ROOT, "vendor": "LG"},
                     NODE: {"name": "node", "isOnline": "1", "isWL": "0", "amesh_isRe": "1"}, FAR: {"name": "far", "isOnline": "1", "isWL": "1"}}
        self.db = {OLD: {"name": "tablet", "nickName": "Старий планшет", "conn_ts ": "1"}, PHONE: {"vendor": "x"}}
        self.mesh = [{"mac": ROOT, "alias": ROOT, "ui_model_name": "RT-AX88U", "ip": "192.168.50.1", "fwver": "3.0.0.4.388_24199-gabc", "newfwver": "3004_388_24299-gabc", "online": "1", "re_path": "0",
                      "wired_mac": [], "ap5g": "04:00:00:00:00:A5"},
                     {"mac": NODE, "alias": "Спальня", "ui_model_name": "RT-AX58U", "ip": "192.168.50.2", "fwver": "3.0.0.4.388_24199-gabc", "newfwver": "", "online": "1", "pap5g": "04:00:00:00:00:A5"},
                     {"mac": FAR, "alias": "Гараж", "ui_model_name": "RT-AX58U", "ip": "", "online": "0", "pap5g": ""}]
        self.chan = ["6", "36"]; self.ticks = [(1000, 100), (2000, 400)]; self.raw = {}
W = World()

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, body, code=200, **h):
        raw = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(code); [self.send_header(k.replace("_", "-"), v) for k, v in h.items()]; self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self): self.out('<html><script>top.location.href="/Main_Login.asp";</script></html>' if not W.page else "<html>TP-Link</html>")
    def do_POST(self):
        body = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode(), keep_blank_values=True))
        W.agents.add(self.headers.get("User-Agent"))
        if self.path == "/login.cgi":
            W.logins += 1
            if W.code: return self.out({"error_status": str(W.code), **({"remaining_lock_time": str(W.lock)} if W.lock else {})})
            good = base64.b64decode(body["login_authorization"]).decode() == "admin:" + W.password
            return self.out({"asus_token": W.token}) if good else self.out({"error_status": "3"})
        if W.kick: W.kick -= 1; return self.out({"error_status": "2"})
        if f"asus_token={W.token}" not in (self.headers.get("Cookie") or ""): return self.out('<HTML><script>location.href="/Main_Login.asp"</script></HTML>')
        out = {}
        for h in body["hook"].split(";"):
            name, arg = h[:-1].split("(")
            if name in W.raw: return self.out(W.raw[name])
            if name == "nvram_get": out[arg] = W.nv.get(arg, "")
            elif name == "uptime":
                t, u = W.ticks.pop(0) if W.ticks else (0, 0)
                return self.out('{"uptime":Thu, 31 Dec 2026 10:00:00 +0200(86461 secs since boot),\n"cpu_usage":{"cpu1_total":"%d","cpu1_usage":"%d"},"memory_usage":{"mem_total":"1000","mem_free":"200","mem_used":"800","simple_used":"400"}}' % (t, u))
            else: out[name] = {"get_clientlist": W.live, "get_clientlist_from_json_database": W.db, "get_cfg_clientlist": W.mesh, "wl_control_channel": W.chan}[name]
        self.out(out)

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}"
clock = [1000.0]
def make(password=None, **k): return asus.Asus(url, "admin", W.password if password is None else password, now=lambda: clock[0], **k)

# ---- договір і впізнавання ----
check("договір виконано й вид зареєстровано", routers.check(asus.Asus) == [] and routers.TYPES["asus"] is asus.Asus and "unifi" in routers.TYPES)
check("впізнає сторінку входу Asus", asus.Asus.detect(url)); W.page = True; check("чужий роутер — не Asus", not asus.Asus.detect(url)); W.page = False
check("UniFi не плутає його зі своїм", not routers.UniFi.detect(url))

# ---- вхід ----
r = make(); p = r.probe(); check("назва, модель, версія", p == {"name": "RT-AX88U", "model": "RT-AX88U", "version": "3.0.0.4.388_24199"})
check("представляється застосунком, а не браузером", all(a.startswith("asusrouter-") and "DUTUtil" in a for a in W.agents))
W.nv["odmpid"] = "RT-AX88U Pro"; check("справжня назва моделі — з odmpid", r.probe()["model"] == "RT-AX88U Pro"); W.nv["odmpid"] = ""
check("один вхід на сеанс", W.logins == 1)
W.token = "t2"; r.probe(); check("сеанс скінчився (сторінка входу) — один новий вхід", W.logins == 2)
W.kick = 1; r.probe(); check("сеанс скінчився (код 2) — один новий вхід", W.logins == 3)
W.kick = 9; check("роутер не тримає сеанс — не крутиться", refuses(r.probe, has="закриває сеанс", kind=base.RouterError) and W.logins == 4); W.kick = 0
b = make("wrong"); k = W.logins
check("хибний пароль", refuses(b.probe, has="ім'я або пароль", kind=base.RouterAuth)); [refuses(b.snapshot) for _ in range(5)]
check("хибний пароль удруге не надсилається", W.logins == k + 1); clock[0] += 5 * 3600; refuses(b.probe); clock[0] += 9e6; refuses(b.probe); check("і за місяці теж: лише після нового під'єднання", W.logins == k + 1)
W.code, W.lock = 7, 900; b = make(); check("замкнено — пояснення", refuses(b.probe, has="забагато спроб", kind=base.RouterAuth)); k = W.logins
clock[0] += 800; refuses(b.probe); check("чекає стільки, скільки сказав роутер", W.logins == k); W.code = W.lock = None; clock[0] += 200; check("потім входить", b.probe()["name"] == "RT-AX88U")
for code, word, kind in ((10, "код із картинки", base.RouterAuth), (11, "змінити пароль", base.RouterAuth), (9, "хтось інший", base.RouterBusy), (42, "не пояснив", base.RouterError)):
    W.code = code; b = make(); k = W.logins; check(f"відмова {code}", refuses(b.probe, has=word, kind=kind)); [refuses(b.snapshot) for _ in range(9)]
    check(f"відмова {code}: пароль не йде з кожним опитуванням, а вид помилки той самий", W.logins == k + 1 and refuses(b.probe, has=word, kind=kind))
clock[0] += asus.WAIT_ODD + 1; k = W.logins; refuses(b.probe); check("незрозуміла відмова: згодом ще спроба", W.logins == k + 1)
W.code = None
check("пароля немає в жодній помилці", not refuses(make("s3cret").probe, has="s3cret"))

# ---- знімок ----
r = make(); s = r.snapshot(); dev = {d["id"]: d for d in s["devices"]}; cl = {c["id"]: c for c in s["clients"]}
low = str.lower
check("роутер і вузли AiMesh", [(d["name"], d["kind"], d["state"]) for d in s["devices"]] == [("RT-AX88U", "gateway", "online"), ("Спальня", "ap", "online"), ("Гараж", "ap", "offline")])
check("нова прошивка", dev[low(ROOT)]["update"] == "3004_388_24299-gabc" and dev[low(NODE)]["update"] is None)
check("вузол під'єднано до роутера", dev[low(NODE)]["uplink"]["device"] == low(ROOT) and dev[low(FAR)]["uplink"] is None and dev[low(ROOT)]["uplink"] is None)
c = cl[low(PHONE)]
check("клієнт Wi-Fi", c["name"] == "Телефон" and c["band"] == "5" and c["signal"] == -61 and c["uptime"] == 3723 and c["tx"] == 866.7 and c["device"] == low(NODE) and c["ssid"] == "Home" and not c["wired"])
c = cl[low(TV)]; check("клієнт на кабелі: чого не знаємо, те None", c["wired"] and c["name"] == "TV" and [c[x] for x in ("signal", "band", "uptime", "tx", "ssid")] == [None] * 5 and c["device"] == low(ROOT))
check("вузли не серед клієнтів", set(cl) == {low(PHONE), low(TV)}); check("поза мережею", s["known"] == [{"id": low(OLD), "name": "Старий планшет", "pinned": None}])
check("радіо", dev[low(ROOT)]["radios"] == [{"band": "2.4", "channel": 6, "width": 20, "power": None, "power_mode": None, "min_signal": None, "busy": None, "clients": 0},
                                            {"band": "5", "channel": 36, "width": 80, "power": None, "power_mode": None, "min_signal": None, "busy": None, "clients": 0}])
check("інтернет", s["wan"] == [{"id": "wan0", "name": "WAN", "ip": "203.0.113.5", "up": True, "latency": None, "availability": None, "speed": None}])
d = dev[low(ROOT)]; check("час роботи й пам'ять, процесор — лише з другого знімка", (d["uptime"], d["memory"], d["cpu"]) == (86461, 40.0, None))
d = r.snapshot()["devices"][0]; check("процесор — різниця лічильників", d["cpu"] == 30.0)
d = r.snapshot()["devices"][0]; check("лічильники скинулись — невідомо, а не від'ємне", d["cpu"] is None)
need = {"id", "name", "ip", "wired", "device", "port", "band", "channel", "signal", "uptime", "tx", "rx", "retries", "pinned", "network", "ssid", "vendor", "blocked"}
check("усі поля договору на місці", all(set(c) == need for c in s["clients"]) and all({"id", "name", "kind", "model", "ip", "state", "uptime", "version", "update", "clients", "cpu", "memory", "uplink", "radios", "ports"} == set(d) for d in s["devices"]))

W.nv.update(wl2_nband="1", wl2_radio="1", wl2_bw="5"); W.chan = ["6", "36", "100"]
x = r.snapshot()["devices"][0]["radios"]; check("два радіо 5 ГГц — один запис, різне стає невідомим", [y["band"] for y in x] == ["2.4", "5"] and x[1]["channel"] is None and x[1]["width"] is None and x[1]["clients"] == 0)
for k in ("wl2_nband", "wl2_radio"): W.nv.pop(k)
W.nv["wl0_radio"] = "0"; check("вимкнене радіо не показується", [y["band"] for y in r.snapshot()["devices"][0]["radios"]] == ["5"]); W.nv["wl0_radio"] = "1"
W.nv.update(wan0_auxstate_t="1"); check("кабель провайдера вийнято", r.snapshot()["wan"][0]["up"] is False); W.nv.update(wan0_auxstate_t="0")
def wans(rr): return [(w["name"], w["up"]) for w in rr.snapshot()["wan"]]
W.nv.update(wan0_auxstate_t="2"); check("«немає активності» без другої ознаки — ще не обрив", wans(r) == [("WAN", True)])
W.nv.update(link_internet="1"); check("дві ознаки разом — інтернету немає", wans(r) == [("WAN", False)]); W.nv.update(link_internet="2", wan0_auxstate_t="0")
for st in ("0", "4", "5"): W.nv.update(wans_dualwan="wan usb", wan1_state_t=st); check(f"запасний канал у спокої ({st}) — не збій", wans(r) == [("WAN", True)])
W.nv["wan1_state_t"] = "2"; check("запасний канал працює", wans(r) == [("WAN", True), ("WAN 2", True)]); W.nv["wan1_state_t"] = "4"; check("і повернувся в спокій", wans(r) == [("WAN", True)])
W.nv["wans_mode"] = "lb"; check("обидва мають працювати, один упав", wans(r) == [("WAN", True), ("WAN 2", False)]); check("другий ніколи не працював — мовчимо", wans(make()) == [("WAN", True)])
W.nv["wan1_state_t"] = "5"; check("вимкнений канал не показується", wans(r) == [("WAN", True)]); W.nv.update(wans_dualwan="wan none", wans_mode="fo")
W.nv["sw_mode"] = "3"; s = r.snapshot(); check("режим точки доступу: інтернету й шлюзу немає", s["wan"] == [] and s["devices"][0]["kind"] == "ap"); W.nv["sw_mode"] = "1"
keep, W.mesh = W.mesh, ""; s = r.snapshot(); check("без AiMesh — сам роутер із налаштувань", [(d["id"], d["name"], d["ip"]) for d in s["devices"]] == [(low(ROOT), "RT-AX88U", "192.168.50.1")]); 
check("точка клієнта невідома, якщо її немає в переліку", {c["id"]: c["device"] for c in s["clients"]}[low(PHONE)] is None); W.mesh = keep
W.live[PHONE].update(rssi="0", curTx="", wlConnectTime="00:00:00", mlo_links={"5G1": {"rssi": "-58", "tx": "2882", "conn_time": "00:10:00"}, "6G1": {"rssi": "-66", "tx": "5764"}})
c = {c["id"]: c for c in r.snapshot()["clients"]}[low(PHONE)]; check("Wi-Fi 7: найсильніше з'єднання разом із його діапазоном", (c["signal"], c["tx"], c["uptime"], c["band"]) == (-58, 2882, 600, "5")); W.live[PHONE].pop("mlo_links")
W.live[PHONE]["isOnline"] = "0"; s = r.snapshot(); check("відійшов — серед відомих", low(PHONE) not in {c["id"] for c in s["clients"]} and "Телефон" in [k["name"] for k in s["known"]]); W.live[PHONE]["isOnline"] = "1"

W.live[TV].pop("isWL"); W.db[TV] = {"wireless": "0"}; check("немає isWL — вид з'єднання з бази", {c["id"]: c for c in r.snapshot()["clients"]}[low(TV)]["wired"]); W.live[TV]["isWL"] = "0"
W.nv["lan_hwaddr"] = "04:00:00:00:00:0F"; s = r.snapshot(); check("MAC роутера в AiMesh інший — другого роутера не вигадуємо", [(d["name"], d["kind"]) for d in s["devices"]] == [("RT-AX88U", "gateway"), ("Спальня", "ap"), ("Гараж", "ap")]); W.nv["lan_hwaddr"] = ROOT

# ---- зіпсовані відповіді ----
keep, W.live = W.live, {"maclist": [], "ClientAPILevel": "2"}
check("порожній перелік після повного — збій сканера, а не обрив усіх", [refuses(r.snapshot, has="перелік клієнтів", kind=base.RouterError) for _ in range(4)] == [True] * 3 + [False]); W.live = keep; r.snapshot()
W.live[TV].update(name='main_login http-equiv refresh "error_status"', rssi="nan", curTx="inf"); check("назва пристрою не ламає нагляду", len(r.snapshot()["clients"]) == 2); W.live[TV].update(name="TV", rssi="", curTx="")
keep, W.token = W.token, "a\r\nX: 1"; check("маркер із переносом рядка не приймається", refuses(make().probe, kind=base.RouterError)); W.token = keep
W.raw["nvram_get"] = '{"error_status":"9"}'; check("помилка замість налаштувань — не «інтернету немає»", refuses(r.snapshot, kind=base.RouterError)); W.raw.clear()
W.raw["get_clientlist"] = '{"get_clientlist":"maclist":["%s"],"%s":{"name":"TV","isOnline":"1","isWL":"0","rssi":,"ip":"192.168.50.21"}}' % (TV, TV)
check("стара прошивка: перелік без дужок і порожнє значення", [c["name"] for c in r.snapshot()["clients"]] == ["TV"])
W.raw["get_clientlist"] = '{"get_clientlist":""}'; check("немає переліку — помилка, а не «всі зникли»", refuses(r.snapshot, has="перелік клієнтів", kind=base.RouterError))
W.raw["get_clientlist"] = "щось інше"; check("незрозуміла відповідь", refuses(r.snapshot, has="незрозуміло", kind=base.RouterError)); W.raw.clear()
W.raw["uptime"] = "{}"; d = r.snapshot()["devices"][0]; check("немає навантаження — знімок однаково є", (d["uptime"], d["cpu"], d["memory"]) == (None, None, None)); W.raw.clear()
for a, b, want in (("3.0.0.4.388_24199-g1", "3004_388_24299-g2", True), ("3.0.0.4.388_24299-g1", "3004_388_24199-g2", False), ("3.0.0.4.388.8_2", "3004_388_24199", False), ("3.0.0.4.388_24199_gab1", "3004_388_24299_g2c3", True), ("", "3004_388_24199", False), ("3.0.0.4.388_24199", "", False)):
    check(f"версії {a} і {b}", bool(asus._newer(a, b)) is want)

# ---- разом із наглядом ----
class Conf:
    def __init__(self): self.d = {}
    def get(self, k, d=None): return self.d.get(k, d)
    def set(self, k, v): self.d[k] = v
import pathlib, tempfile
f = types.SimpleNamespace(config=Conf(), journal=types.SimpleNamespace(add=lambda *a: None), run_engine_now=lambda _n: None); keys = {}
kr = types.SimpleNamespace(set_password=lambda s, a, p: keys.__setitem__(a, p), get_password=lambda s, a: keys.get(a), delete_password=lambda s, a: keys.pop(a))
log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
net = n.Network(f, log, state=pathlib.Path(tempfile.mkdtemp()) / "a.json", keyring_fn=lambda: kr, now=lambda: clock[0])
rec = net.connect("asus", url, "admin", W.password)
check("під'єднується через спільну сторінку", rec["id"] == "asus" and keys["router:asus"] == W.password and W.password not in json.dumps(f.config.d, ensure_ascii=False))
clock[0] += 120; net.tick(); check("нагляд: роутер працює, вузол поза мережею — після витримки", net.links[-1]["state"] == "ok" and not net.confirmed)
clock[0] += 900; net.tick(); check("вузол AiMesh не на зв'язку — проблема", any("Гараж" in x for x in net.confirmed.values()))
tv = W.live.pop(TV)
for _ in range(2): clock[0] += 120; net.tick()
W.live[TV] = tv
for _ in range(2): clock[0] += 120; net.tick()
g = net.diagnose("TV", 1); check("історію під'єднань Mozok складає сам", g["own_log"] and g["drops"] == 1 and g["online"])
g = net.diagnose("Телефон", 1); check("розбір працює без радіо вузла", g["findings"] and g["radio"] is None)
W.code = 9; W.token = "t9"
for _ in range(6): clock[0] += 200; net.tick()
check("людина на сторінці роутера — без тривоги", net.links[0]["state"] == "unknown" and "хтось інший" in net.links[0]["title"] and not any("lan:router" in k for k in net.confirmed))
check("і англійською", "Someone else" in i18n.tr(net.links[0]["title"], "en")); W.code = None; clock[0] += 200; net.tick()
check("зміни агентам недоступні: провайдер лише читає", refuses(net.plan, "net_client_reconnect", {"client": "Телефон"}, has="не вміє"))

import ast
src = ast.parse(pathlib.Path(asus.__file__).read_text(encoding="utf-8"))
said = [x.args[0].value for x in ast.walk(src) if isinstance(x, ast.Call) and getattr(x.func, "id", getattr(x.func, "attr", "")) in ("RouterError", "RouterAuth", "_refuse") and x.args and isinstance(x.args[0], ast.Constant)]
check("усі пояснення перекладено", len(said) >= 10 and [x for x in said + [asus.Asus.hint, "Роутер відповів кодом 500."] if i18n.tr(x, "en") == x] == [])
srv.shutdown()
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
