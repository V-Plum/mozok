"""Договір роутера (AH-181): що Mozok питає в будь-якого роутера чи контролера мережі.

Обов'язкове — `probe` і `snapshot`. Решту роутер оголошує в `caps`, і чого там немає, того Mozok не показує й не
пропонує: домашній роутер зазвичай знає лише клієнтів та інтернет, а контролер — ще радіо, порти й журнал подій.
Роутер без журналу (`events`) теж придатний для розбору обривів: історію під'єднань Mozok веде сам, порівнюючи знімки.

Знімок — словник:
  devices — [{id, name, kind: gateway|ap|switch|other, model, ip, state: online|busy|offline, uptime, version, update,
              clients, cpu, memory, uplink: {device, port, speed}|None, radios: [...], ports: [...]}]
      radio — {band: "2.4"|"5"|"6", channel, width, power (dBm), power_mode, min_signal (dBm|None), busy (%), clients}
      port  — {id, name, up, speed (Мбіт/с), poe (умикається), poe_on, watts, errors, peer (mac)}
  clients — [{id (mac малими), name, ip, wired, device (id), port, band, channel, signal, uptime, tx, rx (Мбіт/с),
              retries (%), pinned (id пристрою|None), network, ssid, vendor, blocked}]
  wan     — [{id, name, up, ip, latency (мс), availability (%), speed}]
  known   — [{id, name, pinned}] — клієнти, які зараз не на зв'язку (не обов'язково)
  forwards — [{name, port, to_ip, to_port, proto, enabled}] — переадресація портів з інтернету (не обов'язково; AH-204).
             Ключа немає або None — роутер цього не показує: тоді Mozok каже «не знаю», а не «нічого не відкрито»
  at      — коли роутер справді запитали (не обов'язково): провайдер, що віддає запам'ятований знімок, має це сказати,
            інакше нагляд порахує один погляд за кілька й підніме хибну тривогу
  blind   — [id пристроїв], чиїх клієнтів роутер зараз не віддав (не обов'язково): це «не знаємо», а не «від'єднались»
  whole   — True: перелік клієнтів повний, невідомо лише, хто на якій із точок `blind` (не обов'язково)
Невідоме значення — None: вигадувати не треба. Подія — {at, kind: connected|disconnected|roamed|device|other, client,
name, device, to, signal, band, lasted, text}.
"""
from __future__ import annotations
import hashlib
import http.client
import json
import math
import re
import ssl
import threading
import urllib.parse

# можливість → метод, який за неї відповідає (None — це частина знімка)
CAPS: dict[str, str | None] = {
    "radios": None, "ports": None, "wan": None,
    "events": "events",
    "client_reconnect": "client_reconnect", "client_pin": "client_pin",
    "radio_set": "radio_set", "port_cycle": "port_cycle", "device_restart": "device_restart",
}


class RouterError(Exception):
    """Текст для людини; паролів не містить."""
    held = False                          # True — роутер не питали: це попередня відмова, ще триває пауза


class RouterAuth(RouterError):
    """Роутер не прийняв ім'я чи пароль: повторювати ті самі не можна, інакше він заблокує вхід."""


class RouterBusy(RouterError):
    """Роутер тримає один сеанс, і в ньому зараз людина. Це не збій: нагляд чекає мовчки."""


class RouterCert(RouterError):
    """Сертифікат інший, ніж під час під'єднання."""


class Http:
    """З'єднання з роутером. Власний сертифікат роутера запам'ятовується під час під'єднання (`pin`), і надалі пароль
    іде лише йому. pin = "ca" — сертифікат перевіряє система; відбиток sha256 — саме цей; None — ще не під'єднано."""

    def __init__(self, url: str, pin: str | None = None, timeout: float = 15):
        p = urllib.parse.urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            raise RouterError("Адреса має починатися з http:// або https://")
        self.secure, self.host, self.port = p.scheme == "https", p.hostname, p.port
        self.pin, self.timeout = pin, timeout
        self.cookies: dict[str, str] = {}

    def _connect(self, verify: bool):
        if not self.secure:
            return http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        ctx = ssl.create_default_context()
        if not verify:
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        return http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout, context=ctx)

    def learn(self) -> str | None:
        """Відбиток для нового під'єднання; запит при цьому не надсилається."""
        if not self.secure:
            return None
        try:
            c = self._connect(True)
            c.connect()
            c.close()
            self.pin = "ca"
        except ssl.SSLError:
            c = self._connect(False)
            c.connect()
            self.pin = hashlib.sha256(c.sock.getpeercert(True)).hexdigest()
            c.close()
        return self.pin

    def send(self, method: str, path: str, body=None, headers: dict | None = None, form: bool = False):
        """(код, заголовки, тіло байтами). Переспрямувань не виконує: пароль не має піти на іншу адресу."""
        if self.secure and not self.pin:
            raise RouterCert("Сертифікат роутера ще не підтверджено. Під'єднайте роутер заново.")
        h = {"Accept": "application/json", **(headers or {})}
        data = None
        if body is not None:
            data = (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
            h.setdefault("Content-Type", "application/x-www-form-urlencoded" if form else "application/json")
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        c = self._connect(self.pin == "ca")
        try:
            c.connect()
            if self.secure and self.pin != "ca" and hashlib.sha256(c.sock.getpeercert(True)).hexdigest() != self.pin:
                raise RouterCert("Сертифікат роутера змінився. Якщо ви його оновлювали або скидали, під'єднайте роутер заново.")
            c.request(method, path, data, h)
            r = c.getresponse()
            raw = r.read()
            for v in r.headers.get_all("Set-Cookie") or []:
                k, _, rest = v.partition("=")
                self.cookies[k.strip()] = rest.split(";", 1)[0]
            return r.status, r.headers, raw
        except ssl.SSLError:
            raise RouterCert("Сертифікат роутера змінився. Якщо ви його оновлювали або скидали, під'єднайте роутер заново.") from None
        except (OSError, http.client.HTTPException):
            raise RouterError("Роутер не відповідає.") from None
        finally:
            c.close()


class Router:
    id = ""                               # вид: "unifi", "asuswrt"…
    title = ""
    fields: tuple = ("user", "password")  # що питати під час під'єднання
    labels: dict = {}                     # свої назви цих полів, якщо це не ім'я й пароль: {"user": "Client ID"}
    caps: frozenset = frozenset()         # з CAPS
    hint = ""                             # порада, якого користувача створити

    def __init__(self, url: str, user: str, password: str, pin: str | None = None, options: dict | None = None):
        self.url, self.user, self._password = url.rstrip("/"), user, password
        self.options = options or {}
        self.http = Http(self.url, pin)
        self.lock = threading.RLock()

    @classmethod
    def detect(cls, url: str) -> bool:
        """Чи схожа ця адреса на такий роутер. Без входу; сумніваєтесь — False."""
        return False

    # обов'язкове
    def probe(self) -> dict:
        """Увійти й назвати себе: {name, model, version}. Відмова — RouterAuth або RouterError."""
        raise NotImplementedError

    def snapshot(self) -> dict:
        raise NotImplementedError

    # за можливостями
    def events(self, hours: float, client: str | None = None, kinds: tuple | None = None) -> list[dict]:
        """Події від найновішої."""
        raise NotImplementedError

    def client_reconnect(self, client: str) -> None:
        raise NotImplementedError

    def client_pin(self, client: str, device: str | None) -> None:
        raise NotImplementedError

    def radio_set(self, device: str, band: str, change: dict) -> dict:
        """change: power_mode, channel, min_signal. Повертає попередні налаштування — для відкату й копії."""
        raise NotImplementedError

    def port_cycle(self, device: str, port: str) -> None:
        raise NotImplementedError

    def device_restart(self, device: str) -> None:
        raise NotImplementedError


def mac(v) -> str:
    s = re.sub(r"[^0-9a-f]", "", str(v or "").lower())
    return ":".join(s[i:i + 2] for i in range(0, 12, 2)) if len(s) == 12 else ""


def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return int(f) if f == int(f) else round(f, 2)


def one_per_band(rows: list[dict]) -> list[dict]:
    """Діапазон у знімку — ключ радіо. Де роутер має два радіо на 5 ГГц, лишається один запис, а різні значення стають невідомими."""
    out: dict[str, dict] = {}
    for x in rows:
        old = out.get(x["band"])
        out[x["band"]] = {k: v if old[k] == v else None for k, v in x.items()} if old else x
    return list(out.values())
