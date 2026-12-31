"""TP-Link Omada (AH-194): контролер, програмний чи OC200/OC300, через офіційний Open API.

Ключ застосунку (Client ID і Client Secret) власник створює сам у контролері: Global View → Settings → Platform
Integration → Open API, режим Client Credentials. Прав на перегляд досить: провайдер нічого не змінює.
"""
from __future__ import annotations
import json
import re
import time

from .base import Http, Router, RouterAuth, RouterError, mac, num, one_per_band

BAD_KEY, WRONG_MODE = (-44106, -44116), -44111
NO_RIGHTS = (-1005, -1007)
WAIT_ODD = 180
PAGE, PAGES = 1000, 10
SLOW = 600                        # радіо точок — окремий запит на кожну, тож рідше за знімок
KINDS = {"gateway": "gateway", "ap": "ap", "switch": "switch", "olt": "switch"}
BAND = {0: "2.4", 1: "5", 2: "5", 3: "6"}
WP = (("wp2g", "2.4"), ("wp5g", "5"), ("wp5g2", "5"), ("wp6g", "6"))
LINK = {1: 10, 2: 100, 3: 1000, 4: 2500, 5: 10000, 6: 5000, 7: 25000, 8: 100000}
TOKEN_OVER = (-44112, -44113, -1200)
BUSY = range(10, 14)              # detailStatus: налаштовується, оновлюється, перезапускається


class Omada(Router):
    id = "omada"
    title = "TP-Link Omada"
    labels = {"user": "Client ID", "password": "Client Secret"}
    caps = frozenset(("radios", "wan"))
    hint = "Потрібен ключ Open API: у контролері Omada відкрийте Global View → Settings → Platform Integration → Open API, режим Client Credentials. Вистачить прав на перегляд. Якщо такого розділу немає, оновіть контролер."

    def __init__(self, *a, now=time.time, **k):
        super().__init__(*a, **k)
        self._now = now
        self._cid = ""
        self._token, self._until = "", 0.0
        self._hold: tuple[float, RouterError | None] = (0.0, None)
        self._radio: tuple[float, dict] = (0.0, {})
        self._wans: set[str] = set()      # порти, де інтернет уже бачили

    @classmethod
    def detect(cls, url: str) -> bool:
        h = Http(url, timeout=3)
        h.learn()
        return bool(_info(h).get("omadacId"))

    # ---- запити ----
    def _login(self) -> None:
        until, held = self._hold
        if held and self._now() < until:
            raise type(held)(str(held))
        if not self._cid:
            self._cid = str(_info(self.http).get("omadacId") or "")
            if not self._cid:
                raise RouterError("Це не схоже на контролер Omada. Адреса — та сама, за якою відкривається його сторінка, разом із портом.")
        code, _, raw = self.http.send("POST", "/openapi/authorize/token?grant_type=client_credentials",
                                      {"omadacId": self._cid, "client_id": self.user, "client_secret": self._password})
        d = _dict(raw)
        if code >= 500:
            raise RouterError(f"Роутер відповів кодом {code}.")
        if code == 404:
            raise RouterError("Цей контролер Omada не має Open API: оновіть його.")
        got = d.get("result") if d.get("errorCode") == 0 else None
        if not isinstance(got, dict) or not got.get("accessToken"):
            why = num(d.get("errorCode"))
            if why in BAD_KEY:                       # той самий ключ удруге не надсилаємо, доки контролер не під'єднають заново
                self._hold = (float("inf"), RouterAuth("Контролер Omada не прийняв ключ Open API: перевірте Client ID і Client Secret."))
            elif why == WRONG_MODE:
                self._hold = (float("inf"), RouterAuth("Цей ключ Open API створено в іншому режимі: у контролері Omada оберіть Client Credentials."))
            else:
                self._hold = (self._now() + WAIT_ODD, RouterError("Контролер Omada зараз не видає доступу. Mozok спробує знову."))
            raise self._hold[1]
        self._token = str(got["accessToken"])
        self._until = self._now() + max(60, (num(got.get("expiresIn")) or 7200) - 120)

    def _get(self, path: str):
        with self.lock:
            for attempt in (0, 1):
                if not self._token or self._now() >= self._until:
                    self._login()
                code, _, raw = self.http.send("GET", f"/openapi/v1/{self._cid}{path}", headers={"Authorization": "AccessToken=" + self._token})
                d = _dict(raw)
                if code != 401 and d.get("errorCode") not in TOKEN_OVER:
                    break
                self._token = ""
        if code in (401, 403) or d.get("errorCode") in NO_RIGHTS:
            raise RouterError("Ключу Open API бракує прав на перегляд мережі.")
        if code != 200 or d.get("errorCode") != 0:
            raise RouterError(f"Контролер Omada відхилив запит (код {d.get('errorCode', code)}).")
        return d.get("result")

    def _list(self, path: str) -> list[dict]:
        out: list[dict] = []
        for page in range(1, PAGES + 1):
            d = self._get(f"{path}?page={page}&pageSize={PAGE}")
            rows = d.get("data") if isinstance(d, dict) else None
            if not isinstance(rows, list):
                raise RouterError("Роутер відповів незрозуміло.")
            out += [x for x in rows if isinstance(x, dict)]
            if not rows or len(out) >= (num(d.get("totalRows")) or 0):
                break
        return out

    def _sites(self) -> list[dict]:
        sites = [s for s in self._list("/sites") if s.get("siteId")]
        if not sites:
            raise RouterError("Ключу Open API бракує прав на перегляд мережі.")
        return sites

    # ---- знімок ----
    def probe(self) -> dict:
        site = self._sites()[0]
        info = _info(self.http)
        return {"name": str(site.get("name") or "Omada"), "model": "Omada", "version": str(info.get("controllerVer") or "")}

    def snapshot(self) -> dict:
        devices, clients, wan = [], [], []
        slow = self._now() - self._radio[0] >= SLOW
        radios = {} if slow else self._radio[1]
        for site in self._sites():
            root = f"/sites/{site['siteId']}"
            rows = [d for d in self._list(root + "/devices") if mac(d.get("mac")) and num(d.get("status")) != 2]      # 2 — чужий, ще не прийнятий
            mine = [_client(c) for c in self._list(root + "/clients") if mac(c.get("mac")) and c.get("active") is not False]
            for d in rows:
                row = _device(d)
                if row["kind"] == "ap" and slow and row["state"] == "online":
                    radios[row["id"]] = self._radios(root, d)
                row["radios"] = [{**r, "clients": sum(c["device"] == row["id"] and c["band"] == r["band"] for c in mine)} for r in radios.get(row["id"], [])]
                row["clients"] = sum(c["device"] == row["id"] for c in mine)
                devices.append(row)
                if row["kind"] == "gateway" and row["state"] == "online":
                    wan += self._wan(root, d)
            clients += mine
        if slow:
            self._radio = (self._now(), radios)
        return {"devices": devices, "clients": clients, "wan": wan, "known": []}

    def _radios(self, root: str, d: dict) -> list[dict]:
        try:
            got = self._get(f"{root}/aps/{d['mac']}/radios")
        except RouterAuth:
            raise
        except RouterError:                       # точка саме перезапускається — решта знімка важливіша
            return []
        rows = []
        for key, band in WP:
            w = got.get(key) if isinstance(got, dict) else None
            if not isinstance(w, dict) or _first(w.get("actualChannel")) is None:
                continue
            busy = [num(w.get(k)) for k in ("txUtil", "rxUtil", "interUtil")]
            rows.append({"band": band, "channel": _first(w["actualChannel"]), "width": _first(w.get("bandWidth")), "power": num(w.get("txPower")), "power_mode": None,
                         "min_signal": None, "busy": min(100, sum(busy)) if None not in busy else None, "clients": None})
        return one_per_band(rows)

    def _wan(self, root: str, d: dict) -> list[dict]:
        """Порожній порт WAN — не поламаний інтернет: вимкненим показується лише той, що вже працював, або єдиний."""
        try:
            got = self._get(f"{root}/gateways/{d['mac']}/wan-status")
        except RouterAuth:
            raise
        except RouterError:                       # про інтернет не знаємо, а решта знімка є
            return []
        rows = [p for p in got if isinstance(p, dict) and num(p.get("mode")) == 0] if isinstance(got, list) else []
        ports = [p for p in rows if p.get("internetState") is not None]
        working = lambda p: num(p.get("status")) == 1 and num(p.get("internetState")) == 1 and num(p.get("onlineDetection")) != 0      # останнє — перевірка самого шлюзу: канал вищого роутера міг упасти
        none = len(rows) == len(ports) and not any(working(p) or f"{mac(d['mac'])}:{p.get('port')}" in self._wans for p in ports)
        out = []
        for p in ports:
            key = f"{mac(d['mac'])}:{p.get('port')}"
            up = working(p)
            if up:
                self._wans.add(key)
            elif key not in self._wans and not (none and p is ports[0]):
                continue
            loss = num(p.get("loss"))
            out.append({"id": key, "name": str(p.get("portDesc") or p.get("name") or "WAN"), "up": up, "ip": p.get("ip") or None, "latency": num(p.get("latency")) if up else None,
                        "availability": None if loss is None else max(0, round(100 - loss, 1)), "speed": LINK.get(num(p.get("speed"))) if up else None})
        return out


def _info(h: Http) -> dict:
    d = _dict(h.send("GET", "/api/info")[2]).get("result")
    return d if isinstance(d, dict) else {}


def _dict(raw: bytes) -> dict:
    try:
        d = json.loads(raw)
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _first(v) -> int | None:
    """«36 / 5180MHz» → 36, «80MHz» → 80."""
    m = re.match(r"\s*(\d+)", str(v if v is not None else ""))
    return int(m[1]) or None if m else None


def _uptime(v) -> int | None:
    """Секунди або «4day(s) 17h 26m 57s»."""
    if isinstance(v, (int, float)) or str(v or "").isdigit():
        return int(v)
    parts = re.findall(r"(\d+)\s*(day|h|m|s)", str(v or ""))
    return sum(int(n) * {"day": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in parts) or None


def _device(d: dict) -> dict:
    status, detail, up = num(d.get("status")), num(d.get("detailStatus")), mac(d.get("uplinkDeviceMac"))
    return {"id": mac(d["mac"]), "name": str(d.get("name") or d.get("modelName") or mac(d["mac"])), "kind": KINDS.get(str(d.get("type") or "").lower(), "other"),
            "model": str(d.get("modelName") or d.get("model") or ""), "ip": d.get("ip") or None,
            "state": "busy" if status == 3 or detail in BUSY else "online" if status == 1 else "offline", "uptime": _uptime(d.get("uptime")),
            "version": str(d.get("firmwareVersion") or ""), "update": None, "clients": None, "cpu": num(d.get("cpuUtil")), "memory": num(d.get("memUtil")),
            "uplink": {"device": up, "port": str(d.get("uplinkDevicePort") or ""), "speed": LINK.get(num(d.get("linkSpeed")))} if up else None, "radios": [], "ports": []}


def _client(c: dict) -> dict:
    wired = c.get("wireless") is False
    lock = c.get("clientLockToApSetting")
    aps = [mac(a.get("mac")) for a in lock.get("aps") or [] if isinstance(a, dict)] if isinstance(lock, dict) and lock.get("enable") else []
    rate = lambda k: None if wired or not num(c.get(k)) else num(c[k] / 1000)
    return {"id": mac(c["mac"]), "name": str(c.get("name") or c.get("hostName") or mac(c["mac"])), "ip": c.get("ip") or None, "wired": wired,
            "device": mac(c.get("apMac") if not wired else c.get("switchMac") or c.get("gatewayMac")) or None,
            "port": str(c["port"]) if wired and c.get("port") is not None else None, "band": None if wired else BAND.get(num(c.get("radioId"))),
            "channel": None if wired else num(c.get("channel")), "signal": None if wired else num(c.get("rssi")) or None, "uptime": num(c.get("uptime")),
            "tx": rate("txRate"), "rx": rate("rxRate"), "retries": None, "pinned": aps[0] if len(aps) == 1 and aps[0] else None,
            "network": c.get("networkName") or None, "ssid": None if wired else c.get("ssid") or None, "vendor": str(c.get("vendor") or ""), "blocked": c.get("blocked") is True}
