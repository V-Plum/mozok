"""UniFi Network: консоль UniFi OS (Dream Machine, Cloud Gateway, Cloud Key) або окремий застосунок UniFi Network.

Вхід — локальним користувачем контролера. Сеанс один на весь час роботи: часті входи контролер блокує (429).
Protect і Access не використовуються: двері й запис камер — не справа цього модуля.
"""
from __future__ import annotations
import json
import time

from .base import Http, Router, RouterAuth, RouterError, mac, num

BAND = {"ng": "2.4", "na": "5", "6e": "6"}
RADIO = {v: k for k, v in BAND.items()}
KINDS = {"udm": "gateway", "ugw": "gateway", "uxg": "gateway", "ucg": "gateway", "uap": "ap", "usw": "switch"}
STATES = {0: "offline", 1: "online"}      # решта — оновлюється, переналаштовується, під'єднується
WAIT_AUTH, WAIT_BUSY = 900, 300
EVENTS = {"disconnected": ("CLIENT_DISCONNECTED_WIRELESS", "CLIENT_DISCONNECTED_WIRED"),
          "connected": ("CLIENT_CONNECTED_WIRELESS", "CLIENT_CONNECTED_WIRED"), "roamed": ("CLIENT_ROAMED",)}


class UniFi(Router):
    id = "unifi"
    title = "UniFi"
    caps = frozenset(("radios", "ports", "wan", "events", "client_reconnect", "client_pin", "radio_set", "port_cycle", "device_restart"))
    hint = "Створіть у UniFi окремого локального адміністратора лише для Network (Local Access Only), без Protect, Access і керування консоллю."

    def __init__(self, *a, now=time.time, **k):
        super().__init__(*a, **k)
        self._now = now
        self.site = str(self.options.get("site") or "default")
        self._os: bool | None = None
        self._csrf = ""
        self._in = False
        self._hold = (0.0, "")            # до якого часу не входити й чому
        self._slow: tuple | None = None

    @classmethod
    def detect(cls, url: str) -> bool:
        try:
            h = Http(url, timeout=3)
            h.learn()
            code, head, raw = h.send("GET", "/")
        except RouterError:
            return False
        return b"unifi" in raw[:20000].lower() or "/manage" in (head.get("Location") or "")

    # ---- запити ----
    def _login(self) -> None:
        until, why = self._hold
        if self._now() < until:
            raise RouterAuth(why)
        self.http.cookies.clear()
        if self._os is None:              # UniFi OS віддає свою сторінку, окремий застосунок переспрямовує на /manage
            self._os = self.http.send("GET", "/")[0] == 200
        code, head, raw = self.http.send("POST", "/api/auth/login" if self._os else "/api/login",
                                         {"username": self.user, "password": self._password, "remember": True})
        if code == 429:
            self._hold = (self._now() + WAIT_BUSY, "Роутер тимчасово не приймає вхід: забагато спроб. Mozok спробує знову за кілька хвилин.")
            raise RouterAuth(self._hold[1])
        if code in (400, 401, 403, 499):
            mfa = b"2fa" in raw.lower() or b"mfa" in raw.lower()
            self._hold = (self._now() + WAIT_AUTH, "Для цього користувача ввімкнено двоетапний вхід. Потрібен локальний користувач без нього." if mfa
                          else "Роутер не прийняв ім'я або пароль.")
            raise RouterAuth(self._hold[1])
        if code != 200:
            raise RouterError(f"Роутер відповів на вхід кодом {code}.")
        self._csrf = head.get("X-Csrf-Token") or head.get("X-Updated-Csrf-Token") or self.http.cookies.get("csrf_token", "")
        self._in = True

    def _api(self, path: str, body=None, method: str | None = None, v2: bool = False):
        root = ("/proxy/network" if self._os else "") + (f"/v2/api/site/{self.site}" if v2 else f"/api/s/{self.site}")
        with self.lock:
            for attempt in (0, 1):
                if not self._in:
                    self._login()
                    root = ("/proxy/network" if self._os else "") + (f"/v2/api/site/{self.site}" if v2 else f"/api/s/{self.site}")
                code, head, raw = self.http.send(method or ("GET" if body is None else "POST"), root + path, body,
                                                 {"X-Csrf-Token": self._csrf} if self._csrf else None)
                self._csrf = head.get("X-Updated-Csrf-Token") or self._csrf
                if code == 401 and not attempt:      # сеанс скінчився
                    self._in = False
                    continue
                break
        if code in (401, 403):
            raise RouterError("Цьому користувачеві UniFi бракує прав на цю дію.")
        try:
            d = json.loads(raw)
        except ValueError:
            raise RouterError(f"Роутер відповів незрозуміло (код {code}).") from None
        if code != 200:
            why = str(((d.get("meta") or {}).get("msg") if isinstance(d, dict) else "") or "")
            raise RouterError(f"UniFi відхилив запит (код {code})." + (f" {why}" if why else ""))
        return d.get("data", d) if isinstance(d, dict) and not v2 else d

    def _raw_devices(self) -> list[dict]:
        return self._api("/stat/device")

    def _device(self, did: str) -> dict:
        d = next((d for d in self._raw_devices() if mac(d.get("mac")) == did), None)
        if d is None:
            raise RouterError("Такого пристрою в UniFi немає.")
        return d

    # ---- знімок ----
    def probe(self) -> dict:
        info = (self._api("/stat/sysinfo") or [{}])[0]
        gw = next((d for d in self._raw_devices() if KINDS.get(d.get("type")) == "gateway"), {})
        return {"name": gw.get("name") or info.get("name") or "UniFi", "model": gw.get("model") or "", "version": str(info.get("version") or "")}

    def _forwards(self, before: list[dict] | None = None) -> list[dict] | None:
        """Переадресація портів з інтернету (лише читання). None — прочитати не вдалося: це «не знаю», а не «немає».
        Разова невдача лишає попередній перелік: інакше знахідка зникала б і з'являлась знову."""
        try:
            rows = self._api("/rest/portforward")
        except RouterError:
            rows = None
        if not isinstance(rows, list):   # давній перелік за свіжий не видаємо: за годину невдач — «не знаю»
            return before if before is not None and self._now() - getattr(self, "_fw_at", 0) < 3600 else None
        self._fw_at = self._now()
        return [{"name": str(x.get("name") or ""), "port": str(x.get("dst_port") or ""), "to_ip": str(x.get("fwd") or ""),
                 "to_port": str(x.get("fwd_port") or x.get("dst_port") or ""), "proto": str(x.get("proto") or ""), "enabled": bool(x.get("enabled", True))}
                for x in rows if isinstance(x, dict)]

    def snapshot(self) -> dict:
        devs, stas = self._raw_devices(), self._api("/stat/sta")
        if self._slow is None or self._now() - self._slow[0] > 600:      # закріплення й назви каналів інтернету міняються рідко
            self._slow = (self._now(), self._api("/rest/user"), self._api("/rest/networkconf"), self._forwards(self._slow[3] if self._slow else None))
        users = {mac(u.get("mac")): u for u in self._slow[1]}
        clients = [self._client(c, users.get(mac(c.get("mac"))) or {}) for c in stas]
        here = {c["id"] for c in clients}
        return {"devices": [self._dev(d) for d in devs if d.get("adopted", True)], "clients": clients, "wan": self._wan(devs),
                "forwards": self._slow[3],
                "known": [{"id": m, "name": u.get("name") or u.get("hostname") or m, "pinned": self._pin(u)}
                          for m, u in users.items() if m and m not in here]}

    @staticmethod
    def _pin(u: dict) -> str | None:
        return mac(u.get("fixed_ap_mac")) or None if u.get("fixed_ap_enabled") else None

    def _client(self, c: dict, u: dict) -> dict:
        wired = bool(c.get("is_wired"))
        return {"id": mac(c.get("mac")), "name": c.get("name") or u.get("name") or c.get("hostname") or mac(c.get("mac")), "ip": c.get("ip"),
                "wired": wired, "device": mac(c.get("sw_mac") if wired else c.get("ap_mac")) or None,
                "port": str(c["sw_port"]) if wired and c.get("sw_port") else None,
                "band": None if wired else BAND.get(c.get("radio")), "channel": None if wired else num(c.get("channel")),
                "signal": None if wired else num(c.get("signal")), "uptime": num(c.get("uptime")),
                "tx": num(c.get("wired_rate_mbps")) if wired else num((c.get("tx_rate") or 0) / 1000), "rx": None if wired else num((c.get("rx_rate") or 0) / 1000),
                "retries": None if wired else num(c.get("wifi_tx_retries_percentage")), "pinned": self._pin(u) if u else None,
                "network": c.get("network"), "ssid": c.get("essid"), "vendor": c.get("oui") or "", "blocked": bool(c.get("blocked"))}

    @staticmethod
    def _dev(d: dict) -> dict:
        stats = {r.get("radio"): r for r in d.get("radio_table_stats") or []}
        sys, up = d.get("system-stats") or {}, d.get("uplink") or {}
        radios = []
        for r in d.get("radio_table") or []:
            s = stats.get(r.get("radio")) or {}
            radios.append({"band": BAND.get(r.get("radio"), "?"), "channel": num(s.get("channel") or r.get("channel")), "width": num(r.get("ht")),
                           "power": num(s.get("tx_power")), "power_mode": r.get("tx_power_mode"),
                           "min_signal": num(r.get("min_rssi")) if r.get("min_rssi_enabled") else None,
                           "busy": num(s.get("cu_total")), "clients": num(s.get("num_sta"))})
        ports = [{"id": str(p.get("port_idx")), "name": p.get("name") or "", "up": bool(p.get("up")), "speed": num(p.get("speed")) if p.get("up") else None,
                  "poe": bool(p.get("port_poe")), "poe_on": bool(p.get("poe_enable")), "watts": num(p.get("poe_power")) if p.get("port_poe") else None,
                  "errors": (p.get("rx_errors") or 0) + (p.get("tx_errors") or 0), "peer": mac((p.get("last_connection") or {}).get("mac")) or None}
                 for p in d.get("port_table") or [] if p.get("port_idx") is not None]
        return {"id": mac(d.get("mac")), "name": d.get("name") or d.get("model") or mac(d.get("mac")), "kind": KINDS.get(d.get("type"), "other"),
                "model": d.get("model") or "", "ip": d.get("ip"), "state": STATES.get(d.get("state"), "busy"), "uptime": num(d.get("uptime")),
                "version": d.get("version") or "", "update": (d.get("upgrade_to_firmware") or "?") if d.get("upgradable") else None,
                "clients": num(d.get("num_sta")), "cpu": num(sys.get("cpu")), "memory": num(sys.get("mem")),
                "uplink": {"device": mac(up["uplink_mac"]), "port": str(up.get("uplink_remote_port") or ""), "speed": num(up.get("speed"))} if up.get("uplink_mac") else None,
                "radios": radios, "ports": ports}

    def _wan(self, devs: list[dict]) -> list[dict]:
        gw = next((d for d in devs if KINDS.get(d.get("type")) == "gateway"), None)
        if gw is None:
            return []
        stats, alive, ifs = gw.get("uptime_stats") or {}, gw.get("last_wan_status") or {}, gw.get("last_wan_interfaces") or {}
        out = []
        for n in self._slow[2]:
            g = n.get("wan_networkgroup")
            if n.get("purpose") != "wan" or not g or g not in (alive or stats):
                continue
            s, port = stats.get(g) or {}, gw.get("wan" + (g[3:] or "1")) or {}
            out.append({"id": g, "name": n.get("name") or g, "up": alive.get(g) == "online" if g in alive else bool(port.get("up")),
                        "ip": (ifs.get(g) or {}).get("ip"), "latency": num(s.get("latency_average")), "availability": num(s.get("availability")),
                        "speed": num(port.get("speed"))})
        return out

    # ---- журнал ----
    def events(self, hours: float, client: str | None = None, kinds: tuple | None = None) -> list[dict]:
        now = self._now()
        q = {"pageSize": 500, "timestampFrom": int((now - hours * 3600) * 1000), "timestampTo": int(now * 1000)}
        if client:
            q["searchText"] = client
        known = [k for k in kinds or () if k in EVENTS]
        if kinds and len(known) == len(kinds):
            q["events"] = [e for k in known for e in EVENTS[k]]
        out = []
        for page in range(4):
            d = self._api("/system-log/all", {**q, "pageNumber": page}, v2=True)
            out += [self._event(x) for x in d.get("data") or [] if x.get("category") != "AUDIT"]
            if page + 1 >= (d.get("total_page_count") or 0):
                break
        return [e for e in out if (not kinds or e["kind"] in kinds) and (not client or e["client"] == client)]

    @staticmethod
    def _event(x: dict) -> dict:
        p = x.get("parameters") or {}
        key = str(x.get("event") or x.get("key") or "")

        def g(name, field="name"):
            v = p.get(name)
            return v.get(field) or v.get("name") if isinstance(v, dict) else v
        kind = next((k for k, names in EVENTS.items() if key in names), None)
        if kind is None:
            kind = "device" if "DEVICE" in str(x.get("category")) and "CLIENT" not in p or str(x.get("category", "")).startswith("UNIFI_") else "other"
        text = str(x.get("message") or x.get("message_raw") or key)
        for name in p:
            text = text.replace("{" + name + "}", str(g(name) or "?"))
        who = "CLIENT" if "CLIENT" in p else "SRC_CLIENT"
        dev = "DEVICE_FROM" if kind == "roamed" else "DEVICE"
        return {"at": (x.get("timestamp") or 0) / 1000, "kind": kind, "client": mac(g(who, "id")) or None, "name": g(who), "device": mac(g(dev, "id")) or None,
                "device_name": g(dev), "to": mac(g("DEVICE_TO", "id")) or None, "to_name": g("DEVICE_TO"), "signal": num(g("SIGNAL_STRENGTH")),
                "band": BAND.get(g("RADIO_BAND")), "lasted": num(g("DURATION", "id")), "text": text[:300]}

    # ---- зміни ----
    def client_reconnect(self, client: str) -> None:
        self._api("/cmd/stamgr", {"cmd": "kick-sta", "mac": client})

    def client_pin(self, client: str, device: str | None) -> None:
        u = next((u for u in self._api("/rest/user") if mac(u.get("mac")) == client), None)
        if u is None:
            raise RouterError("UniFi не знає такого клієнта.")
        self._api(f"/rest/user/{u['_id']}", {"fixed_ap_enabled": bool(device), **({"fixed_ap_mac": device} if device else {})}, "PUT")
        self._slow = None

    def radio_set(self, device: str, band: str, change: dict) -> dict:
        d = self._device(device)
        table = json.loads(json.dumps(d.get("radio_table") or []))
        row = next((r for r in table if r.get("radio") == RADIO.get(band)), None)
        if row is None:
            raise RouterError("У цього пристрою немає такого радіо.")
        old = {"radio_table": d["radio_table"]}
        if "power_mode" in change:
            row["tx_power_mode"] = change["power_mode"]
        if "channel" in change:
            row["channel"] = change["channel"]
        if "min_signal" in change:
            row["min_rssi_enabled"], row["min_rssi"] = True, change["min_signal"]
        self._api(f"/rest/device/{d['_id']}", {"radio_table": table}, "PUT")
        return old

    def port_cycle(self, device: str, port: str) -> None:
        self._api("/cmd/devmgr", {"cmd": "power-cycle", "mac": device, "port_idx": int(port)})

    def device_restart(self, device: str) -> None:
        self._api("/cmd/devmgr", {"cmd": "restart", "mac": device, "reboot_type": "soft"})
