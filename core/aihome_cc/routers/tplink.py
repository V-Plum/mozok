"""TP-Link домашні (AH-194): Archer і Mercusys зі сторінкою LuCI та Deco.

Бібліотеку tplinkrouterc6u не взято: вона під GPL-3.0, а Mozok — ні. Клієнт свій, лише факти протоколу звірено з
відкритими проєктами під MIT (ha-tplink-deco — Deco, розширення Raycast «tplink-router» — Archer).

Вхід однаковий за суттю: пароль шифрується ключем RSA роутера, далі кожен запит — AES із підписом RSA. Роутер тримає
один сеанс. Archer попереджає, що там хтось є, і Mozok чекає (`confirm` не надсилає). Deco не попереджає: вхід власника
закриває його ж застосунок, тому туди Mozok ходить рідко, а коли сеанс зник — не повертається одразу. Знімок і відмова
запам'ятовуються, щоб відкрита сторінка «Мережа» не множила входів. Лише читання.
"""
from __future__ import annotations
import base64
import copy
import hashlib
import json
import re
import secrets
import time

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .base import Http, Router, RouterAuth, RouterBusy, RouterCert, RouterError, mac, num, one_per_band

FOREVER = float("inf")            # відхилений пароль удруге не йде, доки роутер не під'єднають заново
WAIT_LOCK, WAIT_BUSY, WAIT_TAKEN = 3600, 180, 900
WAITS = (180, 900, 3600, 6 * 3600)   # незрозумілі відмови на вході поспіль: щоразу довша пауза, бо кожен вхід несе пароль
EMPTY = 3                         # стільки знімків поспіль порожній перелік після повного вважається збоєм
SKIP, SKIP_CUT = 24 * 3600, 6 * 3600      # на скільки забути про сторінку, якої ця прошивка не має; яка рве сеанс
BANDS = (("2g", "2.4"), ("5g", "5"), ("5g_2", "5"), ("6g", "6"))
OVER = ("timeout", "user conflict", -40401, "-40401", -5002, "-5002")
ODDLY = "Роутер не впустив Mozok і не пояснив чому."
TAKEN = "У роутер зараз увійшов хтось інший. Mozok спробує знову."
JSON = {"Content-Type": "application/json"}      # так підписують запит їхні власні сторінки, хоч усередині й форма
HTTPS = "Роутер відкривається лише через https: введіть адресу з https://."
ODD = "Це не схоже на роутер TP-Link цього виду або його прошивка має інший вхід."


class _Expired(Exception):
    pass


class _NoPage(RouterError):
    """Роутер відповів, що такої сторінки не має."""

    def __init__(self):
        super().__init__("Ця прошивка роутера такого не показує.")


def rsa(n: int, e: int, data: bytes, step: int | None = None) -> str:
    """RSA з доповненням PKCS#1 v1.5, шматками: hex, як чекає роутер."""
    size = (n.bit_length() + 7) // 8
    step = min(step or size - 11, size - 11)
    if step < 1:
        raise RouterError(ODD)
    out = ""
    for i in range(0, len(data), step):
        part = data[i:i + step]
        pad = bytes(secrets.randbelow(255) + 1 for _ in range(size - 3 - len(part)))
        out += pow(int.from_bytes(b"\0\2" + pad + b"\0" + part), e, n).to_bytes(size).hex()
    return out


class Aes:
    """Ключ сеансу: 16 цифр, які роутер бере просто як байти."""

    def __init__(self):
        self.key, self.iv = (str(secrets.randbelow(9 * 10 ** 15) + 10 ** 15) for _ in range(2))

    def _cipher(self):
        return Cipher(algorithms.AES(self.key.encode()), modes.CBC(self.iv.encode()))

    def encrypt(self, text: str) -> str:
        p, c = padding.PKCS7(128).padder(), self._cipher().encryptor()
        return base64.b64encode(c.update(p.update(text.encode()) + p.finalize()) + c.finalize()).decode()

    def decrypt(self, text: str) -> str:
        c, p = self._cipher().decryptor(), padding.PKCS7(128).unpadder()
        return (p.update(c.update(base64.b64decode(text)) + c.finalize()) + p.finalize()).decode("utf-8", "replace")


class _Luci(Router):
    """Спільне: ключі, підпис, один сеанс, пауза після відмови."""
    fields = ("password",)
    caps = frozenset(("wan",))
    USER = "admin"
    EVERY = 110                           # як часто входити по новий знімок, с
    RELOGIN = True                        # чи можна одразу ввійти знову, коли сеанс зник: чи скаже роутер, що там людина

    def __init__(self, *a, now=time.time, **k):
        super().__init__(*a, **k)
        self._now = now
        self._hold: tuple[float, RouterError | None] = (0.0, None)
        self._skip: dict[str, float] = {}
        self._bad: dict[str, int] = {}                    # збої необов'язкових сторінок поспіль; 0 — сторінка працювала
        self._odds = self._blank = 0
        self._good = self._again = self._quick = False    # пароль уже приймали; сеанс урвала сторінка; інтернет щойно зник
        self._sent = False
        self._shot: tuple[float, dict | None] = (0.0, None)
        self._left: tuple | None = None                   # сеанс, з якого не вдалося вийти
        self._drop()

    def _drop(self) -> None:
        self._stok, self._seq, self._sign, self._aes = "", 0, None, None
        self.http.cookies.clear()

    def _odd(self, why: str, kind: type[RouterError] = RouterError) -> None:
        self._odds += 1
        self._refuse(why, WAITS[min(self._odds, len(WAITS) - self._good) - 1], kind)

    def _refuse(self, why: str, wait: float = FOREVER, kind: type[RouterError] = RouterAuth) -> None:
        self._drop()
        self._hold = (self._now() + wait, kind(why))
        raise kind(why)

    @classmethod
    def _ask(cls, h: Http, form: str):
        """Відкрита частина входу: ключі RSA. Пароля тут немає."""
        raise NotImplementedError

    @classmethod
    def detect(cls, url: str) -> bool:
        h = Http(url, timeout=3)
        h.learn()
        return _key((cls._ask(h, "keys") or {}).get("password")) is not None

    def _keys(self):
        got = _key((self._ask(self.http, "keys") or {}).get("password"))
        if got is None:
            raise RouterError(ODD)
        return got

    def _challenge(self) -> None:
        d = self._ask(self.http, "auth") or {}
        self._sign, seq = _key(d.get("key")), num(d.get("seq"))
        if self._sign is None or seq is None:
            raise RouterError(ODD)
        self._seq, self._aes = seq, Aes()

    def _sealed(self, text: str, full: bool, step: int | None) -> dict:
        data = self._aes.encrypt(text)
        who = hashlib.md5((self.USER + self._password).encode()).hexdigest()
        sign = (f"k={self._aes.key}&i={self._aes.iv}&" if full else "") + f"h={who}&s={self._seq + len(data)}"
        return {"sign": rsa(*self._sign, sign.encode(), step), "data": data}

    def _open(self, raw: bytes, code: int) -> dict:
        """Розшифрувати відповідь. Порожня або нерозбірлива — сеансу вже немає."""
        if code >= 500:
            raise RouterError(f"Роутер відповів кодом {code}.")
        d = _dict(raw)
        if isinstance(d.get("data"), str) and self._aes:
            try:
                d = _dict(self._aes.decrypt(d["data"]).encode())
            except ValueError:
                raise _Expired from None
        if code in (401, 403) or not d:
            raise _Expired
        return d

    def _login(self) -> None:
        raise NotImplementedError

    def _call(self, path: str, body: dict):
        raise NotImplementedError

    def _logout(self) -> None:
        raise NotImplementedError

    def _session(self, work):
        """Увійти, прочитати, вийти. Пароль іде раз: будь-яка невдача після нього — пауза, а не ще одна спроба."""
        until, held = self._hold
        if held and self._now() < until:
            again = type(held)(str(held))
            again.held = True
            raise again
        self._hold = (0.0, None)
        self._leave()
        for attempt in (0, 1):
            self._drop()
            self._sent = inside = self._again = False
            try:
                self._login()
                inside, self._good, self._odds = True, True, 0
                out = work()
            except _Expired:
                if not inside:
                    self._odd(ODDLY)
                if not self.RELOGIN and (attempt or not self._again):
                    self._refuse(TAKEN, WAIT_TAKEN, RouterBusy)
                if attempt:
                    self._refuse("Роутер одразу закриває сеанс Mozok.", WAITS[0], RouterError)
            except RouterError as e:
                if inside:
                    self._leave(True)
                if self._sent and self._hold[1] is None and type(e) is not RouterCert:
                    if not inside:
                        self._odd(str(e))
                    self._refuse(str(e), max(WAITS[0], self.EVERY), RouterError)       # пароль прийнято, зірвалось читання
                raise
            except (LookupError, TypeError, ValueError, AttributeError):      # відповідь не тієї форми: без паузи кожне відкриття сторінки було б входом
                if inside:
                    self._leave(True)
                self._refuse("Роутер відповів незрозуміло.", max(WAITS[0], self.EVERY), RouterError)      # не частіше, ніж у нормі: кожен вхід закриває застосунок власника
            else:
                self._leave(True)
                return out

    def _leave(self, now: bool = False) -> None:
        """Вийти. Не вдалося — спробувати ще раз перед наступним входом, інакше роутер вважатиме, що там людина."""
        if now:
            self._left = (self._stok, self._seq, self._sign, self._aes, dict(self.http.cookies))
        if not self._left:
            return
        self._stok, self._seq, self._sign, self._aes, cookies = self._left
        self.http.cookies.clear()
        self.http.cookies.update(cookies)
        self._left, again = None, self._left if now else None
        try:
            self._logout()
        except _Expired:
            pass
        except RouterError as e:
            self._left = None if isinstance(e, _NoPage) else again
        self._drop()

    def _maybe(self, path: str, body: dict):
        """Сторінка, яку має не кожна прошивка: чого немає, того добу не питаємо. Збій сторінки, яка вже працювала, — збій
        знімка: без неї частина клієнтів «зникла» б."""
        if self._now() < self._skip.get(path, 0):
            return None
        try:
            got = self._call(path, body)
        except (_NoPage, _Expired) as e:
            seen, self._bad[path] = path in self._bad, self._bad.get(path, 0) + 1
            if self._bad[path] >= 3 or not seen:
                self._skip[path] = self._now() + (SKIP if isinstance(e, _NoPage) else SKIP_CUT)
                self._again = True                   # без цієї сторінки варто ввійти ще раз
                del self._bad[path]
                if isinstance(e, _NoPage):
                    return None
            raise
        self._bad[path] = 0
        return got

    def _full(self, clients: list[dict]) -> list[dict]:
        """Порожній перелік після повного — радше збій роутера, ніж порожній дім."""
        last = self._shot[1]
        if not clients and last and last["clients"] and self._blank < EMPTY:
            self._blank += 1
            raise RouterError("Роутер не віддав перелік клієнтів.")
        self._blank = 0
        return clients

    def _keep(self, at: float, shot: dict) -> None:
        down, was = (any(not w["up"] for w in (x or {}).get("wan", [])) for x in (shot, self._shot[1]))
        self._quick = down and not was               # одного погляду для тривоги мало: другий — одразу, далі як завжди
        self._shot = (at, {**shot, "at": at})

    def probe(self) -> dict:
        with self.lock:
            def both():
                at, who = self._now(), self._who()
                self._keep(at, self._look())
                return who
            return self._session(both)

    def snapshot(self) -> dict:
        with self.lock:
            at, shot = self._shot
            now = self._now()
            if shot is None or not 0 <= now - at < (_Luci.EVERY if self._quick else self.EVERY):
                self._keep(now, self._session(self._look))
            return copy.deepcopy(self._shot[1])


class Archer(_Luci):
    id = "tplink"
    title = "TP-Link Archer, Mercusys"
    caps = frozenset(("radios", "wan"))
    hint = "Локальний пароль зі сторінки роутера, а не від TP-Link ID. Роутер пускає лише одного: поки ви на його сторінці, Mozok чекає. Моделі 4G (MR) і DSL (VR) не підтримуються."

    @classmethod
    def _ask(cls, h: Http, form: str):
        code, _, raw = h.send("POST", f"/cgi-bin/luci/;stok=/login?form={form}&operation=read", {}, form=True)
        d = _dict(raw).get("data")
        if code in (301, 302, 307, 308):
            raise RouterError(HTTPS)
        return d if isinstance(d, dict) else None

    def _head(self) -> dict:
        return {"Referer": self.url + "/webpages/index.html", "Origin": self.url}

    def _login(self) -> None:
        n, e = self._keys()
        self._plain = n.bit_length() > 1024          # нові прошивки: довгий ключ і звичайний JSON без AES
        body = {"operation": "login", "password": rsa(n, e, self._password.encode())}
        if not self._plain:
            self._challenge()
            body = self._sealed("&".join(f"{k}={v}" for k, v in body.items()), True, 53)
        self._sent = True
        code, _, raw = self.http.send("POST", "/cgi-bin/luci/;stok=/login?form=login", body, self._head(), form=True)
        d = self._open(raw, code)
        got = d.get("data") if isinstance(d.get("data"), dict) else {}
        if _token(got.get("stok")):
            self._stok = got["stok"]
            return
        why = d.get("errorcode") or got.get("errorcode")
        if why == "user conflict":
            self._refuse(TAKEN, WAIT_BUSY, RouterBusy)
        if why == "exceeded max attempts":
            self._refuse("Роутер замкнув вхід після кількох невдалих спроб. Mozok спробує знову за годину.", WAIT_LOCK)
        if why == "login failed":
            self._refuse("Роутер не прийняв пароль.")
        self._odd(ODDLY)

    def _call(self, path: str, body: dict):
        url = f"/cgi-bin/luci/;stok={self._stok}/admin/{path}&operation={body['operation']}"
        text = json.dumps(body, separators=(",", ":"))
        code, _, raw = self.http.send("POST", url, body if self._plain else self._sealed(text, False, 53), {**self._head(), **JSON}, form=not self._plain)
        if code == 404:
            raise _NoPage()
        d = self._open(raw, code)
        inner = d.get("data")
        why = d.get("errorcode") or (inner.get("errorcode") if isinstance(inner, dict) else None)
        if why in OVER:
            raise _Expired
        if d.get("success") is False or why or inner is None:
            raise _NoPage()
        return inner

    def _logout(self) -> None:
        self._call("system?form=logout", {"operation": "write"})

    def _who(self) -> dict:
        d = self._maybe("firmware?form=upgrade", {"operation": "read"})
        d = d if isinstance(d, dict) else {}
        model = str(d.get("model") or "")
        return {"name": model or "TP-Link", "model": model, "version": str(d.get("firmware_version") or "")}

    def _look(self) -> dict:
        s = self._call("status?form=all", {"operation": "read"})
        me = mac(s.get("lan_macaddr")) if isinstance(s, dict) else ""
        lists = [s.get("access_devices_" + k) for k in ("wired", "wireless_host", "wireless_guest")] if me else []
        if not me or all(x is None for x in lists):
            raise RouterError("Роутер не віддав перелік клієнтів.")
        rows: dict[str, dict] = {}
        for x in [x for part in lists for x in _list(part)]:
            if mac(x.get("macaddr")):
                rows[mac(x["macaddr"])] = self._client(mac(x["macaddr"]), x.get("hostname"), x.get("ipaddr"), x.get("wire_type"), me)
        for x in _rows(self._maybe("smart_network?form=game_accelerator", {"operation": "loadDevice"})):      # сигнал, час на зв'язку, мережа для розумних пристроїв
            m, secs = mac(x.get("mac")), num(x.get("onlineTime", x.get("online_time")))
            if not m or x.get("deviceTag") == "offline" or m not in rows and not secs:
                continue
            c = rows.setdefault(m, self._client(m, x.get("deviceName"), x.get("ip"), x.get("deviceTag"), me))
            sig = num(x.get("signal"))
            c.update(uptime=int(secs) if secs else None, signal=sig if sig and sig < 0 and not c["wired"] else None)
        load = s if s.get("cpu_usage") is not None else self._maybe("status?form=perf", {"operation": "read"}) or {}
        clients = self._full(list(rows.values()))
        radios = [{"band": band, "channel": num(s.get(f"wireless_{k}_current_channel")) or num(s.get(f"wireless_{k}_channel")) or None, "width": None, "power": None,
                   "power_mode": None, "min_signal": None, "busy": None, "clients": sum(c["band"] == band for c in clients)}
                  for k, band in BANDS if str(s.get(f"wireless_{k}_enable")).lower() in ("on", "1", "true")]
        root = {"id": me, "name": "TP-Link", "kind": "gateway", "model": "", "ip": s.get("lan_ipv4_ipaddr") or None, "state": "online", "uptime": None, "version": "", "update": None,
                "clients": len(clients), "cpu": _share(load.get("cpu_usage")), "memory": _share(load.get("mem_usage")), "uplink": None, "radios": one_per_band(radios), "ports": []}
        return {"devices": [root], "clients": clients, "wan": self._wan(s), "known": []}

    def _wan(self, s: dict) -> list[dict]:
        """Порожній перелік — «не знаємо»: точка доступу або прошивка, яка про інтернет не каже."""
        kind = str(s.get("wan_ipv4_conntype") or s.get("conn_type") or "").lower()
        raw, six = s.get("wan_ipv4_ipaddr"), str(s.get("wan_ipv6_ip6addr") or "").strip(":0/ ")
        ip = _ip(str(raw or "").split("/")[0])
        if not kind or kind == "none":
            return []
        net = self._maybe("status?form=internet", {"operation": "read"})
        told = str(net.get("internet_status") or "").lower() if isinstance(net, dict) else ""
        if told in ("connected", "online", "true", "1", "on"):
            up = True
        elif told in ("disconnected", "unplugged", "offline", "connecting", "false", "0", "off"):
            up = False
        elif ip or six:
            up = True
        elif raw in ("", "0.0.0.0") and kind != "static":
            up = False
        else:
            return []
        return [{"id": "wan", "name": "WAN", "up": up, "ip": ip, "latency": None, "availability": None, "speed": None}]

    @staticmethod
    def _client(m: str, name, ip, tag, root: str) -> dict:
        tag = str(tag or "").removeprefix("iot_")
        name = str(name or "").strip()
        return _row(m, name if name not in ("", "--") else m, _ip(ip), tag == "wired", root, {"2": "2.4", "5": "5", "6": "6"}.get(tag[:1]))


class Deco(_Luci):
    id = "deco"
    title = "TP-Link Deco"
    EVERY = 600
    RELOGIN = False
    hint = "Спершу в застосунку Deco додайте себе менеджером і заходьте в нього так: кожен вхід власника закриває всі інші, а Mozok входить раз на 10 хвилин. Тут потрібен саме пароль власника, менеджерський не підходить."

    @classmethod
    def _ask(cls, h: Http, form: str):
        code, _, raw = h.send("POST", f"/cgi-bin/luci/;stok=/login?form={form}", {"operation": "read"})
        if code in (301, 302, 307, 308):
            raise RouterError(HTTPS)
        d = _dict(raw).get("result")
        return d if isinstance(d, dict) else None

    def _post(self, path: str, body: dict) -> dict:
        """Deco чекає JSON усередині AES і підпис із ключем у кожному запиті."""
        code, _, raw = self.http.send("POST", f"/cgi-bin/luci/;stok={self._stok}/{path}", self._sealed(json.dumps(body, separators=(",", ":")), True, None), JSON, form=True)
        if code == 403 and not self._stok:           # без _Expired: це відповідь на вхід
            self._odd(TAKEN, RouterBusy)
        if code == 404:
            raise _NoPage()
        return self._open(raw, code)

    def _login(self) -> None:
        n, e = self._keys()
        self._challenge()
        self._sent = True
        d = self._post("login?form=login", {"params": {"password": rsa(n, e, self._password.encode())}, "operation": "login"})
        got = d.get("result") if isinstance(d.get("result"), dict) else {}
        if _token(got.get("stok")):
            self._stok = got["stok"]
            return
        if num(d.get("error_code")) == -5002:
            if num(got.get("attemptsAllowed")) == 0:
                self._refuse("Роутер замкнув вхід після кількох невдалих спроб. Mozok спробує знову за годину.", WAIT_LOCK)
            self._refuse("Роутер не прийняв пароль.")
        self._odd(ODDLY)

    def _call(self, path: str, body: dict):
        d = self._post("admin/" + path, body)
        why = d.get("error_code") or d.get("errorcode")
        if why in OVER:
            raise _Expired
        if why or d.get("result") is None:
            raise _NoPage()
        return d["result"]

    def _logout(self) -> None:
        self._post("admin/system?form=logout", {"operation": "logout"})

    def _decos(self) -> list[dict]:
        d = self._call("device?form=device_list", {"operation": "read"})
        rows = [x for x in _rows(d.get("device_list") if isinstance(d, dict) else None) if mac(x.get("mac"))]
        if not rows:
            raise RouterError("Роутер не віддав перелік своїх точок.")
        return sorted(rows, key=lambda x: x.get("role") != "master")

    def _who(self) -> dict:
        root = self._decos()[0]
        return {"name": _deco_name(root), "model": str(root.get("device_model") or ""), "version": str(root.get("software_ver") or "")}

    def _clients(self, which: str) -> list[dict]:
        got = self._call("client?form=client_list", {"operation": "read", "params": {"device_mac": which}})
        if not isinstance(got, dict) or not isinstance(got.get("client_list"), list):
            raise RouterError("Роутер не віддав перелік клієнтів.")
        return _rows(got["client_list"])

    @staticmethod
    def _add(clients: dict, c: dict, device: str | None) -> None:
        cid, kind = mac(c.get("mac")), str(c.get("connection_type") or "")
        if cid and c.get("online") is not False:
            clients.setdefault(cid, _row(cid, _name(c.get("name")) or cid, _ip(c.get("ip")), "wired" in (kind, c.get("wire_type")), device,
                                         {"band2_4": "2.4", "band5": "5", "band5_2": "5", "band6": "6"}.get(kind)))

    def _look(self) -> dict:
        decos = self._decos()
        load = self._maybe("network?form=performance", {"operation": "read"})
        load = load if isinstance(load, dict) else {}
        root, devices, clients, lost, whole = mac(decos[0]["mac"]), [], {}, [], False
        for i, x in enumerate(decos):
            m, on = mac(x["mac"]), x.get("group_status") == "connected" or not i
            devices.append({"id": m, "name": _deco_name(x), "kind": "ap" if i else "gateway", "model": str(x.get("device_model") or ""), "ip": _ip(x.get("device_ip")),
                            "state": "online" if on else "offline", "uptime": None, "version": str(x.get("software_ver") or ""), "update": None, "clients": None,
                            "cpu": None if i else _share(load.get("cpu_usage")), "memory": None if i else _share(load.get("mem_usage")), "uplink": None, "radios": [], "ports": []})
            if not on:
                continue
            try:
                got = self._clients(x["mac"])
            except RouterError:                      # одна точка збилася: її клієнти не «зникли», про них не знаємо
                lost.append(m)
                continue
            for c in got:
                self._add(clients, c, m)
        if lost and len(lost) == sum(d["state"] == "online" for d in devices):
            for c in self._clients("default"):       # деякі прошивки віддають перелік лише так, без точки
                self._add(clients, c, None)
            lost, whole = [d["id"] for d in devices], True
        self._full(list(clients.values()))
        for d in devices:
            d["clients"] = None if d["id"] in lost else sum(c["device"] == d["id"] for c in clients.values())
        inet = decos[0].get("inet_status")
        inet = {"online": True, "connected": True, "up": True, "true": True, "1": True, "offline": False, "disconnected": False, "down": False, "false": False, "0": False}.get(str(inet).lower())
        wan = [{"id": "wan", "name": "WAN", "up": inet, "ip": None, "latency": None, "availability": None, "speed": None}] if inet is not None else []
        return {"devices": devices, "clients": list(clients.values()), "wan": wan, "known": [], "blind": lost, "whole": whole}


def _list(v) -> list[dict]:
    """Обов'язковий перелік: порожній — це порожньо, а незнайомий вигляд — помилка, не «всі зникли»."""
    if v in (None, "", {}):
        return []
    if not isinstance(v, list) and not (isinstance(v, dict) and any(isinstance(v.get(k), list) for k in ("list", "data"))):
        raise RouterError("Роутер не віддав перелік клієнтів.")
    return _rows(v)


def _dict(raw: bytes) -> dict:
    try:
        d = json.loads(raw)
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _rows(v) -> list[dict]:
    """Перелік буває просто списком, а буває {"list": [...]}."""
    if isinstance(v, dict):
        v = next((v[k] for k in ("list", "data") if isinstance(v.get(k), list)), None)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _key(v) -> tuple[int, int] | None:
    try:
        n, e = int(v[0], 16), int(v[1], 16)
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return (n, e) if n.bit_length() >= 512 and n.bit_length() <= 8192 and 2 < e < 2 ** 32 else None


def _token(v) -> bool:
    return isinstance(v, str) and re.fullmatch(r"[\w-]{8,128}", v) is not None


def _ip(v) -> str | None:
    v = str(v or "").strip()
    return v if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", v) and v != "0.0.0.0" else None


def _share(v):
    """Частка 0…1 → відсотки."""
    v = num(v)
    return round(v * 100, 1) if v is not None and 0 <= v <= 1 else None


def _name(v) -> str:
    """Deco кодує назви в base64, але не кожна прошивка."""
    v = str(v or "")
    try:
        s = base64.b64decode(v, validate=True).decode()
        return s if s.isprintable() and s else v
    except ValueError:
        return v


def _deco_name(x: dict) -> str:
    return _name(x.get("custom_nickname")) or str(x.get("nickname") or "").replace("_", " ").capitalize() or str(x.get("device_model") or "Deco")


def _row(m: str, name: str, ip, wired: bool, device: str | None, band) -> dict:
    return {"id": m, "name": name, "ip": ip, "wired": wired, "device": device, "port": None, "band": None if wired else band, "channel": None, "signal": None, "uptime": None,
            "tx": None, "rx": None, "retries": None, "pinned": None, "network": None, "ssid": None, "vendor": "", "blocked": False}
