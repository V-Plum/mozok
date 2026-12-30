"""Профіль дому (AH-159): де Home Assistant, яким токеном туди ходити й що ця установка вміє.

  адреса  — HA_URL (змінна) → config.yaml: ha.url → http://homeassistant:8123, якщо є тека дому зі своїм токеном;
  токен   — HA_TOKEN → файл AIHOME_HA_CREDENTIALS → сховище облікових даних Windows → файл у теці дому.
            Далі заголовка запиту він не йде: ні в лог, ні у відповідь API, ні агентові;
  види    — os | supervised | container | core: від цього залежить, які дії показувати. Додатки, хост і
            Supervisor є лише в перших двох; питаємо сам Home Assistant, а не вгадуємо.
"""
from __future__ import annotations
import ipaddress
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

from . import paths

_SERVICE, _ACCOUNT = "Mozok", "home-assistant-token"
KINDS = {"Home Assistant OS": "os", "Home Assistant Supervised": "supervised",
         "Home Assistant Container": "container", "Home Assistant Core": "core"}
KIND_TITLES = {"os": "Home Assistant OS", "supervised": "Home Assistant Supervised",
               "container": "Home Assistant Container", "core": "Home Assistant Core"}
_HOUSE_CRED = paths.house("ha_agent", "credentials.txt")
MIN_VERSION = (2024, 1)


class HomeError(Exception):
    """Текст для людини; секретів не містить."""


def _keyring():
    import keyring
    return keyring


def _file_token(path) -> str | None:
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
        return next((lines[i + 1].strip() for i, l in enumerate(lines[:-1]) if "Long-Lived Access Token" in l), None)
    except OSError:
        return None


def clean_url(text: str) -> str:
    """«ha.local», «192.168.1.5:8123», «https://ha.example/lovelace» → адреса без шляху."""
    s = str(text or "").strip()
    if not s:
        raise HomeError("Вкажіть адресу Home Assistant.")
    bare = "://" not in s
    p = urllib.parse.urlsplit("http://" + s if bare else s)
    try:
        port = p.port
    except ValueError:
        raise HomeError("Порт в адресі записано неправильно.") from None
    if p.scheme not in ("http", "https") or not p.hostname or re.search(r"[\s@]", p.netloc):
        raise HomeError("Це не схоже на адресу Home Assistant. Приклад: http://homeassistant.local:8123")
    host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
    if port is None and bare:
        port = 8123
    return f"{p.scheme}://{host}" + (f":{port}" if port else "")


class Link:
    """Єдине місце, звідки ядро бере адресу й токен Home Assistant."""

    def __init__(self, service: str = _SERVICE, keyring_fn=_keyring):
        self._config = None                 # Config ядра; None — окремий процес: читаємо файл
        self._service, self._kr = service, keyring_fn
        self._lock = threading.Lock()
        self._tok: tuple[float, str | None] | None = None
        self._states: tuple[float, list[dict]] | None = None

    def bind(self, config) -> None:
        self._config = config

    def _conf(self) -> dict:
        if self._config is not None:
            return self._config.get("ha", {}) or {}
        try:
            return (yaml.safe_load(paths.CONFIG.read_text(encoding="utf-8")) or {}).get("ha") or {}
        except (OSError, yaml.YAMLError, AttributeError):
            return {}

    # ---- адреса й токен ----
    def url(self) -> str:
        u = os.environ.get("HA_URL") or self._conf().get("url") or ("http://homeassistant:8123" if _HOUSE_CRED.is_file() else "")
        return str(u).rstrip("/")

    def _stored(self) -> str | None:
        with self._lock:
            if self._tok and time.time() - self._tok[0] < 60:
                return self._tok[1]
        try:
            t = self._kr().get_password(self._service, _ACCOUNT) or None
        except Exception:                   # noqa: BLE001 — сховища немає: лишаються файли
            t = None
        with self._lock:
            self._tok = (time.time(), t)
        return t

    def token(self) -> str | None:
        if os.environ.get("HA_TOKEN"):
            return os.environ["HA_TOKEN"]
        f = os.environ.get("AIHOME_HA_CREDENTIALS")
        if f:
            return _file_token(f)
        return self._stored() or _file_token(_HOUSE_CRED)

    def configured(self) -> bool:
        return bool(self.url() and self.token())

    # ---- запити ----
    def request(self, method: str, path: str, body=None, timeout: float = 20):
        url, tok = self.url(), self.token()
        if not url or not tok:
            raise HomeError("Home Assistant ще не під'єднано.")
        return request(url, tok, method, path, body, timeout)

    def states(self, max_age: float = 20) -> list[dict]:
        with self._lock:
            if self._states and time.time() - self._states[0] < max_age:
                return self._states[1]
        rows = self.request("GET", "/api/states", timeout=30)
        with self._lock:
            self._states = (time.time(), rows)
        return rows

    def ws(self, *commands: dict, timeout: float = 20) -> list:
        url, tok = self.url(), self.token()
        if not url or not tok:
            raise HomeError("Home Assistant ще не під'єднано.")
        return ws_call(url, tok, *commands, timeout=timeout)

    # ---- під'єднання ----
    def connect(self, url: str, token: str | None) -> dict:
        """Перевірити адресу й токен, і лише тоді зберегти. Без токена — лишається збережений."""
        url = clean_url(url)
        token = (token or "").strip() or None
        same = url == self.url()
        if token is None:
            if not same or not self.token():      # чинний токен на іншу адресу не надсилаємо
                raise HomeError("Для нової адреси потрібен токен.")
        info = probe(url, token or self.token())
        if token:
            try:
                self._kr().set_password(self._service, _ACCOUNT, token)
            except Exception:               # noqa: BLE001
                raise HomeError("Не вдалося зберегти токен у сховищі облікових даних Windows.") from None
        with self._lock:
            self._tok = self._states = None
        if self._config is None:
            raise HomeError("Немає конфігурації ядра.")
        self._config.set("ha", {**self._conf(), "url": url, "kind": info["kind"], "name": info["name"],
                                "version": info["version"], "admin": info["admin"]})
        return info

    def refresh(self) -> dict:
        """Оновити відоме про установку (версія, вид) — після оновлень Home Assistant чи переїзду."""
        info = probe(self.url(), self.token() or "")
        if self._config is not None:
            old = self._conf()
            new = {**old, "kind": info["kind"], "name": info["name"], "version": info["version"], "admin": info["admin"]}
            if new != old:
                self._config.set("ha", new)
        return info

    def forget(self) -> None:
        try:
            self._kr().delete_password(self._service, _ACCOUNT)
        except Exception:                   # noqa: BLE001
            pass
        with self._lock:
            self._tok = self._states = None
        if self._config is not None:
            self._config.set("ha", {})

    def describe(self) -> dict:
        c = self._conf()
        kind = c.get("kind")
        return {"configured": self.configured(), "url": self.url(), "kind": kind, "kind_title": KIND_TITLES.get(kind, ""),
                "name": c.get("name") or "", "version": c.get("version") or "", "admin": c.get("admin"),
                "own_token": bool(self._stored()), "supervisor": self.supervisor(), "token_page": self.url() + "/profile/security" if self.url() else ""}

    def supervisor(self) -> bool:
        """Чи є додатки й керування хостом. Вид ще невідомий — вважаємо, що є: дії самі скажуть, якщо ні."""
        return self._conf().get("kind") not in ("container", "core")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Токен не має піти слідом за переспрямуванням на чужу адресу."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def request(url: str, token: str, method: str, path: str, body=None, timeout: float = 20):
    req = urllib.request.Request(url + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with _open(req, timeout=timeout) as f:
        raw = f.read()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace")


def ws_call(url: str, token: str, *commands: dict, timeout: float = 20) -> list:
    """Кілька команд WebSocket за одне з'єднання. Помилка команди → None на її місці."""
    from websockets.sync.client import connect
    out = []
    with connect(url.replace("http", "ws", 1) + "/api/websocket", open_timeout=10, max_size=16 * 2**20) as ws:
        ws.recv(timeout=10)
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(ws.recv(timeout=10)).get("type") != "auth_ok":
            raise HomeError("Home Assistant не прийняв токен.")
        for i, cmd in enumerate(commands, 1):
            ws.send(json.dumps({**cmd, "id": i}))
            res = None
            while True:
                m = json.loads(ws.recv(timeout=timeout))
                if m.get("id") != i:
                    continue
                if m.get("type") == "result":
                    if not m.get("success"):
                        break
                    res = m.get("result")
                    if cmd["type"] != "system_health/info":
                        break
                elif m.get("type") == "event":     # system_health/info віддає підсумок першою подією
                    res = m.get("event")
                    break
            out.append(res)
    return out


def probe(url: str, token: str) -> dict:
    """Чи це Home Assistant, чи дійсний токен і який це вид установки. Нічого не змінює."""
    try:
        cfg = request(url, token, "GET", "/api/config", timeout=10)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise HomeError("Home Assistant не прийняв токен. Створіть новий і вставте його повністю.") from None
        if 300 <= e.code < 400:
            raise HomeError("Ця адреса переспрямовує на іншу. Вкажіть кінцеву адресу Home Assistant (можливо, https://).") from None
        raise HomeError(f"За цією адресою відповів не Home Assistant (код {e.code}).") from None
    except UnicodeError:
        raise HomeError("У токені є зайві символи. Скопіюйте його ще раз.") from None
    except Exception as e:                  # noqa: BLE001
        if "CERTIFICATE" in str(e).upper():
            raise HomeError("Сертифікат цієї адреси не пройшов перевірку. Спробуйте адресу, що починається з http://.") from None
        raise HomeError("За цією адресою ніхто не відповідає. Перевірте адресу й чи ввімкнений Home Assistant.") from None
    if not isinstance(cfg, dict) or "version" not in cfg or "components" not in cfg:
        raise HomeError("За цією адресою відповів не Home Assistant.")
    kind, admin = None, None
    try:
        user, health = ws_call(url, token, {"type": "auth/current_user"}, {"type": "system_health/info"})
        admin = (user or {}).get("is_admin")
        info = (((health or {}).get("data") or {}).get("homeassistant") or {}).get("info") or {}
        kind = KINDS.get(info.get("installation_type"))
    except HomeError:
        raise
    except Exception:                       # noqa: BLE001 — старіша версія: вид визначимо грубіше
        pass
    if kind is None:
        kind = "os" if "hassio" in cfg["components"] else None
    v = tuple(int(x) for x in re.findall(r"\d+", str(cfg["version"]))[:2])
    return {"version": cfg["version"], "name": cfg.get("location_name") or "", "kind": kind, "admin": admin,
            "old": v < MIN_VERSION, "country": cfg.get("country"), "language": cfg.get("language")}


# ---- пошук у мережі ----
def _answers(url: str) -> dict | None:
    """Home Assistant без токена впізнаємо за /manifest.json (назва застосунку)."""
    try:
        with urllib.request.urlopen(url + "/manifest.json", timeout=2.5) as f:
            m = json.loads(f.read(200_000))
        return {"url": url, "name": m.get("name") or "Home Assistant"} if "home assistant" in json.dumps(m).lower() else None
    except Exception:                       # noqa: BLE001
        return None


def find(timeout: float = 3.0) -> list[dict]:
    """Home Assistant у цій мережі: оголошення mDNS і звичні адреси."""
    found: dict[str, dict] = {}
    try:
        from zeroconf import ServiceBrowser, Zeroconf
        zc, names = Zeroconf(), []

        class L:
            def add_service(self, z, t, n): names.append((t, n))
            def update_service(self, *a): pass
            def remove_service(self, *a): pass
        try:
            ServiceBrowser(zc, "_home-assistant._tcp.local.", L())
            time.sleep(timeout)
            for t, n in names:
                i = zc.get_service_info(t, n, 1500)
                if i is None:
                    continue
                props = {k.decode(): (v or b"").decode("utf-8", "replace") for k, v in (i.properties or {}).items()}
                v4 = [a for a in i.parsed_addresses() if ipaddress.ip_address(a).version == 4]
                url = props.get("internal_url") or (f"http://{v4[0]}:{i.port}" if v4 else "")
                if url:
                    found[url.rstrip("/")] = {"url": url.rstrip("/"), "name": props.get("location_name") or n.split(".")[0],
                                              "version": props.get("version") or ""}
        finally:
            zc.close()
    except Exception:                       # noqa: BLE001 — mDNS недоступний: лишаються звичні адреси
        pass
    known = {_ip(u) for u in found}
    todo = [u for u in ("http://homeassistant.local:8123", "http://homeassistant:8123", "http://127.0.0.1:8123")]
    lock = threading.Lock()

    def one(u):
        r, ip = _answers(u), _ip(u)
        with lock:
            if r and ip not in known:
                known.add(ip)
                found[u] = {**r, "version": ""}
    ts = [threading.Thread(target=one, args=(u,), daemon=True) for u in todo]
    [t.start() for t in ts]
    [t.join(4) for t in ts]
    return list(found.values())


def _ip(url: str) -> str:
    try:
        return socket.gethostbyname(urllib.parse.urlsplit(url).hostname or "")
    except OSError:
        return url


link = Link()
