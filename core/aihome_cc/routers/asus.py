"""Asus: стандартна прошивка AsusWRT і Merlin (AH-193).

Розмовляє так, як застосунок Asus на телефоні: `login.cgi` дає маркер сеансу, `appGet.cgi` віддає стан. Бібліотеку
asusrouter свідомо не взято: вона має власний HTTP-клієнт, а пароль має йти лише на сертифікат, підтверджений під час
під'єднання, а бібліотека сама відступає з https на http. Кого питати й що означають коди, звірено з її версією 2.1.1.

Лише читання. Команди (перезапуск вузла AiMesh тощо) не додано: без справжнього роутера їх не перевірити, а
`device_reboot` із порожнім переліком перезапускає весь дім. «Помічник роумінгу» (wlN_user_rssi) теж не показуємо як
поріг відсікання: роутер відпускає слабкого клієнта не завжди, а Mozok назвав би це причиною кожного обриву.
"""
from __future__ import annotations
import base64
import json
import re
import time

from .base import Http, Router, RouterAuth, RouterBusy, RouterError, mac, num, one_per_band

AGENT = {"User-Agent": "asusrouter-Mozok-DUTUtil-1.0"}      # так httpd упізнає застосунок і відповідає JSON, а не сторінкою входу
FOREVER = float("inf")            # Asus замикає вхід після кількох невдач: відхилений пароль удруге не йде, доки роутер не під'єднають заново
WAIT_LOCK, WAIT_ODD, WAIT_BUSY = 300, 900, 180
EMPTY = 3                         # скільки знімків поспіль порожній перелік клієнтів — ще збій сканера, а не порожній дім
UNITS = range(4)                  # радіо в роутері: щонайбільше чотири
NBAND = {"1": "5", "2": "2.4", "4": "6"}
BAND_TAG = {"2G": "2.4", "5G": "5", "6G": "6"}
IS_WL = {1: "2.4", 2: "5", 3: "5", 4: "6", 5: "6"}
WIDTH = {"1": 20, "2": 40, "3": 80, "5": 160, "6": 320}
SESSION_OVER = (1, 2, 8)          # немає маркера, маркер застарів, вийшли
SERVICE_KEYS = ("maclist", "ClientAPILevel")
UP = (("ap2g", "ap2g_fh"), "pap2g"), (("ap5g", "ap5g1", "ap5g_fh", "ap5g1_fh"), "pap5g"), (("ap6g", "ap6g1", "ap6g_fh", "ap6g1_fh"), "pap6g")


class Asus(Router):
    id = "asus"
    title = "Asus"
    caps = frozenset(("radios", "wan"))
    hint = "Ім'я й пароль — ті самі, що й на сторінці роутера. Якщо https не відкривається, спробуйте порт 8443 або http://."

    def __init__(self, *a, now=time.time, **k):
        super().__init__(*a, **k)
        self._now = now
        self._in = False
        self._hold: tuple[float, RouterError | None] = (0.0, None)      # до якого часу не входити й чому
        self._had = self._empty = 0
        self._wan2 = False                # запасний канал уже працював
        self._cpu: dict[str, tuple[int, int]] = {}

    @classmethod
    def detect(cls, url: str) -> bool:
        try:
            h = Http(url, timeout=3)
            h.learn()
            code, _, raw = h.send("GET", "/")
        except RouterError:
            return False
        return code == 200 and b"main_login.asp" in raw[:20000].lower()

    # ---- запити ----
    def _login(self) -> None:
        until, held = self._hold
        if held and self._now() < until:
            raise type(held)(str(held))
        self.http.cookies.clear()
        code, _, raw = self.http.send("POST", "/login.cgi", {"login_authorization": base64.b64encode(f"{self.user}:{self._password}".encode()).decode()},
                                      AGENT, form=True)
        d = _json(raw)
        if code != 200 or d is None:
            self._refuse("Це не схоже на роутер Asus або його прошивка застара для Mozok.", WAIT_ODD, RouterError)
        if re.fullmatch(r"[\w.+/=-]+", str(d.get("asus_token") or "")):
            self.http.cookies["asus_token"] = d["asus_token"]
            self._in = True
            return
        why = num(d.get("error_status"))
        if why == 7:
            wait = num(d.get("remaining_lock_time"))
            self._refuse("Роутер тимчасово не приймає вхід: забагато спроб. Mozok спробує знову за кілька хвилин.", max(wait or 0, WAIT_LOCK))
        if why == 3:
            self._refuse("Роутер не прийняв ім'я або пароль.")
        if why == 10:
            self._refuse("Роутер просить код із картинки: увійдіть один раз на його сторінці, а тоді під'єднайте його тут заново.")
        if why == 11:
            self._refuse("Роутер просить змінити пароль: зробіть це на його сторінці, а тоді під'єднайте його тут заново.")
        if why == 9:
            self._refuse("У роутер зараз увійшов хтось інший. Mozok спробує знову.", WAIT_BUSY, RouterBusy)
        self._refuse("Роутер не впустив Mozok і не пояснив чому.", WAIT_ODD, RouterError)

    def _refuse(self, why: str, wait: float = FOREVER, kind: type[RouterError] = RouterAuth) -> None:
        self._hold = (self._now() + wait, kind(why))
        raise kind(why)

    def _raw(self, hooks: str) -> bytes:
        """Відповідь на перелік запитів «a();b()». Сеанс, що скінчився, відновлюється один раз."""
        with self.lock:
            for attempt in (0, 1):
                if not self._in:
                    self._login()
                code, _, raw = self.http.send("POST", "/appGet.cgi", {"hook": hooks}, AGENT, form=True)
                if not _logged_out(raw):
                    break
                self._in = False
                if attempt:
                    raise RouterError("Роутер одразу закриває сеанс Mozok.")
        if code != 200:
            raise RouterError(f"Роутер відповів кодом {code}.")
        return raw

    def _get(self, hooks: str) -> dict:
        d = _json(self._raw(hooks))
        if d is None or "error_status" in d:
            raise RouterError("Роутер відповів незрозуміло.")
        return d

    def _nvram(self, *keys: str) -> dict:
        d = self._get(";".join(f"nvram_get({k})" for k in keys))
        return {k: str(d.get(k) or "").strip() for k in keys}

    # ---- знімок ----
    def probe(self) -> dict:
        n = self._nvram("productid", "odmpid", "firmver", "buildno", "extendno")
        model = n["odmpid"] or n["productid"]
        if not model:
            raise RouterError("Це не схоже на роутер Asus або його прошивка застара для Mozok.")
        return {"name": model, "model": model, "version": ".".join(x for x in (n["firmver"], n["buildno"]) if x) + (f"_{n['extendno']}" if n["extendno"] else "")}

    def snapshot(self) -> dict:
        n = self._nvram("lan_hwaddr", "lan_ipaddr", "productid", "odmpid", "sw_mode", "wans_dualwan", "wans_mode", "link_internet",
                        *(f"wan{u}_{k}" for u in (0, 1) for k in ("state_t", "sbstate_t", "auxstate_t", "ipaddr")),
                        *(f"wl{u}_{k}" for u in UNITS for k in ("nband", "radio", "bw")))
        live = self._get("get_clientlist()").get("get_clientlist")
        if not isinstance(live, dict):               # інакше порожній перелік виглядав би як обрив усіх клієнтів
            raise RouterError("Роутер не віддав перелік клієнтів.")
        more = self._get("get_cfg_clientlist();get_clientlist_from_json_database();wl_control_channel()")
        devices = self._devices(n, more.get("get_cfg_clientlist"))
        root, nodes = devices[0], {d["id"] for d in devices}
        base, now = _entries(more.get("get_clientlist_from_json_database")), _entries(live)
        clients, known = [], []
        for m, e in {**base, **now}.items():
            old = base.get(m) or {}
            if m in nodes or "1" in (str(e.get("amesh_isRe")), str(old.get("amesh_isRe")), str(e.get("isAiBoard"))):
                continue
            name = _text(e, "nickName") or _text(old, "nickName") or _text(e, "name") or _text(old, "name") or m
            if m in now and str(e.get("isOnline")) == "1":
                clients.append(self._client(m, name, e, old, root["id"], nodes))
            else:
                known.append({"id": m, "name": name, "pinned": None})
        self._empty = 0 if clients else self._empty + 1
        if self._had and 0 < self._empty <= EMPTY:   # роутер перезапустив свій сканер: це не обрив усіх одразу
            raise RouterError("Роутер не віддав перелік клієнтів.")
        self._had = len(clients)
        self._load(root)
        root["radios"] = self._radios(n, more.get("wl_control_channel"), [c for c in clients if c["device"] == root["id"]])
        for d in devices:
            d["clients"] = sum(c["device"] == d["id"] for c in clients)
        return {"devices": devices, "clients": clients, "wan": self._wan(n), "known": known}

    @staticmethod
    def _devices(n: dict, mesh) -> list[dict]:
        """Перший — сам роутер, далі вузли AiMesh. Без AiMesh переліку немає, і роутер описано з його налаштувань."""
        rows = [x for x in mesh or [] if isinstance(x, dict) and mac(x.get("mac"))] if isinstance(mesh, list) else []
        me = mac(n["lan_hwaddr"])
        # MAC у переліку AiMesh буває не той, що в мережі LAN; тоді впізнаємо за адресою, а інакше роутер — перший
        rows.sort(key=lambda x: 0 if me and mac(x["mac"]) == me else 1 if n["lan_ipaddr"] and _text(x, "ip") == n["lan_ipaddr"] else 2)
        if not rows:
            rows = [{"mac": n["lan_hwaddr"], "ip": n["lan_ipaddr"], "online": "1"}]
        if not mac(rows[0].get("mac")):
            raise RouterError("Роутер не назвав своєї адреси MAC.")
        out = []
        for i, x in enumerate(rows):
            model = _text(x, "ui_model_name") or _text(x, "model_name") or _text(x, "product_id") or ("" if i else n["odmpid"] or n["productid"])
            alias = _text(x, "alias")
            out.append({"id": mac(x["mac"]), "name": alias if alias and not mac(alias) else model or mac(x["mac"]),
                        "kind": "ap" if i or n["sw_mode"] not in ("", "1") else "gateway", "model": model, "ip": _text(x, "ip") or None,
                        "state": "online" if not i or str(x.get("online")) == "1" else "offline", "uptime": None, "version": _text(x, "fwver"),
                        "update": _newer(_text(x, "fwver"), _text(x, "newfwver")), "clients": None, "cpu": None, "memory": None,
                        "uplink": _uplink(x, rows) if i else None, "radios": [], "ports": []})
        return out

    @staticmethod
    def _client(m: str, name: str, e: dict, old: dict, root: str, nodes: set) -> dict:
        kind = num(e.get("isWL"))
        kind = num(old.get("wireless")) if kind is None else kind
        wired = kind == 0
        links = [{**x, "band": BAND_TAG.get(str(t)[:2].upper())} for t, x in e["mlo_links"].items() if isinstance(x, dict)] if isinstance(e.get("mlo_links"), dict) else []
        best = max((x for x in links if num(x.get("rssi"))), key=lambda x: num(x["rssi"]), default={})      # Wi-Fi 7: кілька з'єднань водночас
        node = mac(e.get("amesh_papMac"))
        return {"id": m, "name": name, "ip": _text(e, "ip") or None, "wired": wired, "device": (node if node in nodes else None) if node else root,
                "port": None, "band": None if wired else best.get("band") or IS_WL.get(kind), "channel": None,
                "signal": None if wired else num(best.get("rssi")) or num(e.get("rssi")) or None,        # 0 — виміру немає
                "uptime": None if wired else _seconds(e.get("wlConnectTime")) or _seconds(best.get("conn_time")),
                "tx": None if wired else _rate(e.get("curTx")) or _rate(best.get("tx")), "rx": None if wired else _rate(e.get("curRx")) or _rate(best.get("rx")),
                "retries": None, "pinned": None, "network": None, "ssid": None if wired else _text(e, "ssid") or None,
                "vendor": _text(e, "vendor") or _text(old, "vendor"), "blocked": e.get("internetMode") == "block"}

    @staticmethod
    def _radios(n: dict, channels, clients: list[dict]) -> list[dict]:
        rows = []
        for u in UNITS:
            band = NBAND.get(n[f"wl{u}_nband"])
            if band is None or n[f"wl{u}_radio"] == "0":
                continue
            rows.append({"band": band, "channel": (num(channels[u]) or None) if isinstance(channels, list) and u < len(channels) else None,
                         "width": WIDTH.get(n[f"wl{u}_bw"]), "power": None, "power_mode": None, "min_signal": None,
                         "busy": None, "clients": sum(c["band"] == band for c in clients)})
        return one_per_band(rows)

    def _wan(self, n: dict) -> list[dict]:
        if n["sw_mode"] not in ("", "1"):                             # точка доступу чи повторювач: інтернет — справа іншого роутера
            return []
        kinds = n["wans_dualwan"].split()
        out = []
        for u in (0, 1):
            state = num(n[f"wan{u}_state_t"])
            if state is None or state == 5 or u and (len(kinds) < 2 or kinds[1] == "none"):      # 5 — вимкнено
                continue
            aux = n[f"wan{u}_auxstate_t"]                             # 1 — кабель вийнято, 2 — інтернету за каналом не видно
            up = state == 2 and n[f"wan{u}_sbstate_t"] in ("", "0") and aux != "1" and not (aux == "2" and n["link_internet"] in ("0", "1"))
            if u:                                                     # запасний канал у спокої — не збій: лише коли обидва мають працювати водночас
                if not up and (n["wans_mode"] != "lb" or not self._wan2):
                    continue
                self._wan2 = True
            ip = n[f"wan{u}_ipaddr"]
            out.append({"id": f"wan{u}", "name": "WAN" if not u else "WAN 2", "ip": ip if ip and ip != "0.0.0.0" else None,
                        "up": up, "latency": None, "availability": None, "speed": None})
        return out

    def _load(self, root: dict) -> None:
        """Час роботи, процесор, пам'ять. Старі прошивки віддають їх зіпсованим JSON, тож беремо з тексту; не вийшло — невідомо."""
        try:
            s = self._raw("uptime();cpu_usage(appobj);memory_usage(appobj)").decode("utf-8", "replace")
        except RouterAuth:
            raise
        except RouterError:
            return
        m = re.search(r"\((\d+) secs", s)
        root["uptime"] = int(m[1]) if m else None
        now = {c: (int(t), int(u)) for c, t, u in re.findall(r'"?cpu(\d+)_total"?\s*:\s*"?(\d+)"?\s*,\s*"?cpu\1_usage"?\s*:\s*"?(\d+)', s)}
        both = [(now[c][0] - self._cpu[c][0], now[c][1] - self._cpu[c][1]) for c in now if c in self._cpu]      # лічильники від запуску
        total, used = sum(x[0] for x in both), sum(x[1] for x in both)
        root["cpu"] = round(used / total * 100, 1) if total > 0 and 0 <= used <= total else None
        self._cpu = now
        mem = {k: int(v) for k, v in re.findall(r'"?(mem_total|mem_used|simple_used)"?\s*:\s*"?(\d+)', s)}
        busy = mem.get("simple_used", mem.get("mem_used"))
        root["memory"] = round(busy / mem["mem_total"] * 100, 1) if mem.get("mem_total") and busy is not None else None


def _logged_out(raw: bytes) -> bool:
    head = raw[:2000].lower().lstrip(b"\xef\xbb\xbf \r\n\t")
    if not head.startswith(b"{"):         # лише сторінка: у переліку клієнтів такі слова може нести чиясь назва
        return b"main_login" in head or b"http-equiv" in head and b"refresh" in head
    d = _json(raw) if b"error_status" in head else None
    return bool(d) and num(d.get("error_status")) in SESSION_OVER


def _json(raw: bytes) -> dict | None:
    """Словник із відповіді httpd. Старі прошивки лишають порожні значення й перелік клієнтів без дужок."""
    s = "".join(ch for ch in raw.decode("utf-8", "replace") if ch >= " ").lstrip("\ufeff").strip()
    fixed = re.sub(r":\s*(?=[,}])", ": null", re.sub(r"{\s*,", "{", re.sub(r",\s*(?=[,}])", "", s)))
    for text in (s, fixed, re.sub(r'^{\s*"get_clientlist"\s*:\s*(".*)}$', r'{"get_clientlist":{\1}}', fixed)):
        try:
            d = json.loads(text)
        except ValueError:
            continue
        return d if isinstance(d, dict) else None
    return None


def _entries(d) -> dict[str, dict]:
    """MAC → запис. У ключах деяких прошивок трапляється пробіл у кінці."""
    return {mac(k): {str(f).strip(): v for f, v in e.items()} for k, e in d.items() if k not in SERVICE_KEYS and isinstance(e, dict) and mac(k)} if isinstance(d, dict) else {}


def _text(d: dict, key: str) -> str:
    v = d.get(key)
    return str(v).strip() if isinstance(v, (str, int)) and not isinstance(v, bool) else ""


def _rate(v):
    m = re.match(r"\s*(\d+(?:\.\d+)?)", str(v or ""))
    return num(m[1]) or None if m else None


def _seconds(v) -> int | None:
    m = re.fullmatch(r"\s*(\d+):(\d+):(\d+)\s*", str(v or ""))
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) or None if m else None


def _version(s: str) -> tuple:
    """«3.0.0.4.388_24199-gabc» і «3004_388_24199-gabc» — те саме, записане по-різному."""
    return tuple(int(x) for x in re.findall(r"\d+", re.sub(r"^(\d)\.(\d)\.(\d)\.(\d)", r"\1\2\3\4", re.split(r"[-_]g[0-9a-f]", s)[0])))


def _newer(have: str, offered: str) -> str | None:
    a, b = _version(have), _version(offered)
    return offered if a and len(a) == len(b) and b > a else None      # Merlin нумерує інакше: порівнювати нема чого


def _uplink(x: dict, rows: list[dict]) -> dict | None:
    """До якого вузла під'єднано цей: кабелем (його MAC у сусіда) чи радіо (адреса точки сусіда)."""
    me = mac(x["mac"])
    for o in rows:
        if o is not x and isinstance(o.get("wired_mac"), list) and me in map(mac, o["wired_mac"]):
            return {"device": mac(o["mac"]), "port": "", "speed": None}
    for names, key in UP:
        up = mac(x.get(key))
        o = next((o for o in rows if o is not x and up and up in (mac(o.get(k)) for k in names)), None)
        if o:
            return {"device": mac(o["mac"]), "port": "", "speed": None}
    return None
