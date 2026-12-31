"""Профіль дому (AH-159): де Home Assistant, яким токеном туди ходити й що ця установка вміє.

  адреса  — HA_URL (змінна) → config.yaml: ha.url → http://homeassistant:8123, якщо є тека дому зі своїм токеном;
  токен   — HA_TOKEN → файл AIHOME_HA_CREDENTIALS → сховище облікових даних Windows → файл у теці дому.
            Далі заголовка запиту він не йде: ні в лог, ні у відповідь API, ні агентові. У сховищі — або довгостроковий
            токен, вставлений рукою, або (окремим записом) вхід через браузер, ha_login.py: токен оновлення разом з
            адресою, якій він належить. Короткий токен доступу з нього живе лише в пам'яті;
  види    — os | supervised | container | core: від цього залежить, які дії показувати. Додатки, хост і
            Supervisor є лише в перших двох; питаємо сам Home Assistant, а не вгадуємо.
"""
from __future__ import annotations
import http.client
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
_LOGIN = "home-assistant-login"      # окремо: версія без входу через браузер не має прийняти його за токен
KINDS = {"Home Assistant OS": "os", "Home Assistant Supervised": "supervised",
         "Home Assistant Container": "container", "Home Assistant Core": "core"}
KIND_TITLES = {"os": "Home Assistant OS", "supervised": "Home Assistant Supervised",
               "container": "Home Assistant Container", "core": "Home Assistant Core"}
_HOUSE_CRED = paths.house("ha_agent", "credentials.txt")
MIN_VERSION = (2024, 1)


class HomeError(Exception):
    """Текст для людини; секретів не містить."""


class TokenRefused(HomeError):
    """Home Assistant відмовив саме цьому токену."""


REFUSED = "Home Assistant більше не приймає вхід Mozok. Увійдіть знову в налаштуваннях Home Assistant."
BLOCKED = "Home Assistant не пускає Mozok: він заблокував цей комп'ютер або користувача. Перевірте список заблокованих адрес (ip_bans.yaml) і самого користувача."
PROXY = "Home Assistant відхилив запит Mozok ще до перевірки входу. Найчастіше це налаштування проксі: перевірте trusted_proxies у розділі http його конфігурації."
GONE = 5                            # стільки секунд після невдалого зв'язку не пробуємо знову: інакше запити стоять у черзі
HOLD = 300                          # після відмови не стукаємо частіше: це був би потік невдалих входів у журналі HA
WAITS = (HOLD, 900, 3600)           # не пускає раз по раз — питаємо дедалі рідше: кожна спроба для HA — невдалий вхід
HOLD_OUT = 24 * 3600                # відкликаний вхід сам не оживе, тож про нього питаємо раз на добу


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
        self._tok: tuple[float, str | None, dict | None] | None = None
        self._change = threading.RLock()                        # під'єднання змінює хтось один
        self._ref_lock = threading.Lock()                       # оновлює хтось один, решта чекає готового
        self._access: tuple[str, str, float] | None = None      # (токен оновлення, токен доступу, до якого часу)
        self._refused: tuple[str, float, str] | None = None     # (токен оновлення, до якого часу не питати, пояснення)
        self._down: tuple[float, Exception] | None = None       # щойно не було зв'язку
        self._fails = 0                                         # відмов поспіль: з кожною чекаємо довше
        self._known: tuple | None = None                        # що сховище сказало востаннє
        self._silent = False                                    # сховище мовчить, а що в ньому було, ще не знаємо
        self._gen = 0                                           # росте з кожною зміною входу
        self._kept = ""                                         # токен доступу, якому відмовили й одразу після оновлення: справа в правах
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

    def _vault(self) -> tuple[str | None, dict | None]:
        """(токен, вставлений рукою; вхід через браузер)."""
        with self._lock:
            if self._tok and time.time() - self._tok[0] < 60:
                return self._tok[1:]
            gen = self._gen
        try:
            kr = self._kr()
            t, o = kr.get_password(self._service, _ACCOUNT) or None, _login(kr.get_password(self._service, _LOGIN))
            known = (t, o)
        except Exception:                   # noqa: BLE001 — сховище мовчить: це не «від'єднали», тримаємось останнього відомого
            known, (t, o) = None, self._known or (None, None)
        with self._lock:
            if gen == self._gen:            # поки читали, вхід могли змінити: старого не запам'ятовуємо
                self._tok = (time.time(), t, o)
                self._known = known or self._known
                self._silent = self._known is None
        return t, o

    def token(self, timeout: float = 10) -> str | None:
        """Токен для запиту. Вхід через браузер може потребувати нового: тоді TokenRefused або помилка мережі."""
        if os.environ.get("HA_TOKEN"):
            return os.environ["HA_TOKEN"]
        f = os.environ.get("AIHOME_HA_CREDENTIALS")
        if f:
            return _file_token(f)
        stored, o = self._vault()
        if o:
            return self._fresh(o, timeout) if o["url"] == self.url() else None      # вхід належить одній адресі: на іншу не йде
        return stored or _file_token(_HOUSE_CRED)

    def _browser(self) -> dict | None:
        """Вхід через браузер, якщо саме він зараз діє."""
        if os.environ.get("HA_TOKEN") or os.environ.get("AIHOME_HA_CREDENTIALS"):
            return None
        return self._vault()[1]

    def _fresh(self, o: dict, timeout: float) -> str:
        """Чинний токен доступу. Немає зв'язку — звичайна помилка мережі, відмова — TokenRefused."""
        if not self._ref_lock.acquire(timeout=timeout):
            raise TimeoutError("Home Assistant не відповідає")
        try:
            now, gen = time.time(), self._gen
            have, no, down = self._access, self._refused, self._down        # _reset може обнулити їх будь-якої миті
            if have and have[0] == o["refresh"] and now < have[2]:
                return have[1]
            if no and no[0] == o["refresh"] and now < no[1]:
                raise TokenRefused(no[2])
            if down and 0 <= now - down[0] < GONE:
                raise down[1]
            try:
                d = token_request(o["url"], {"grant_type": "refresh_token", "refresh_token": o["refresh"], "client_id": o["client"]}, timeout=timeout)
            except urllib.error.HTTPError as e:
                if e.code not in (400, 401, 403):
                    self._down = (time.time(), e)
                    raise
                out = e.code == 400 and "invalid_grant" in e.read(2000).decode("utf-8", "replace")
                why = REFUSED if out else PROXY if e.code == 400 else BLOCKED
                self._refuse(o["refresh"], why, out, gen)
                raise TokenRefused(why) from None
            except (OSError, http.client.HTTPException) as e:
                self._down = (time.time(), e)
                raise
            self._down = None
            self._access = (o["refresh"], d["access_token"], now + max(30, d["expires_in"] - 60))
            return d["access_token"]
        finally:
            self._ref_lock.release()

    def configured(self) -> bool:
        """Чи під'єднано. Без запиту в мережу: коли HA лежить, він усе одно під'єднаний."""
        o = self._browser()
        return bool(self.url() and (o["url"] == self.url() if o else self.token()))

    def unsure(self) -> bool:
        """Адреса є, а сховище паролів від старту не відповіло: це не «від'єднали», а «ще не знаємо»."""
        return bool(self._silent and self._conf().get("url"))

    # ---- запити ----
    def _with_token(self, call, timeout: float):
        """Токен доступу могли скасувати раніше, ніж він скінчився: тоді один раз беремо новий. HA відповідає 401 і
        тоді, коли бракує прав: новий токен цього не змінить, тож удруге за тим самим не ходимо."""
        o = self._browser()
        key, no = o["refresh"] if o else self.token(timeout), self._refused
        if no and no[0] == key and time.time() < no[1]:
            raise TokenRefused(no[2])
        for attempt in (0, 1):
            url, tok = self.url(), self.token(timeout)
            if not url or not tok:
                raise HomeError("Home Assistant ще не під'єднано.")
            try:
                out = call(url, tok)
                if self._refused:           # пустив — отже, що б не було раніше, вхід діє
                    self._refused, self._fails = None, 0
                return out
            except (urllib.error.HTTPError, TokenRefused) as e:
                if getattr(e, "code", 401) != 401 or tok == self._kept or not self._browser():
                    raise
                if attempt:
                    self._kept = tok
                    raise
                have = self._access
                if have and have[1] == tok:
                    self._access = None

    def request(self, method: str, path: str, body=None, timeout: float = 20):
        if path != "/api/":
            return self._with_token(lambda url, tok: request(url, tok, method, path, body, timeout), timeout)
        o, gen, used = self._browser(), self._gen, []

        def call(url, tok):
            used[:] = [tok]                 # відмова — цьому токену, навіть якщо за мить людина вставить інший
            return request(url, tok, method, path, body, timeout)
        try:                                # сюди пускають кожного, хто ввійшов: відмова тут — про вхід, а не про права
            out = self._with_token(call, timeout)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):        # вставлений токен після 401 сам не оживе; з браузерним усе вирішує токен оновлення
                self._refuse(o["refresh"] if o else used[0], REFUSED if e.code == 401 else BLOCKED, e.code == 401 and not o, gen)
            raise
        return out

    def _refuse(self, key: str, why: str, final: bool, gen: int) -> None:
        """Не пустив: до певного часу з цим входом не ходимо зовсім."""
        if gen != self._gen:                # поки питали, під'єднали заново: це вже не про чинний вхід
            return
        self._refused = (key, time.time() + (HOLD_OUT if final else WAITS[min(self._fails, len(WAITS) - 1)]), why)
        self._fails += 1

    def states(self, max_age: float = 20) -> list[dict]:
        with self._lock:
            if self._states and time.time() - self._states[0] < max_age:
                return self._states[1]
        rows = self.request("GET", "/api/states", timeout=30)
        with self._lock:
            self._states = (time.time(), rows)
        return rows

    def ws(self, *commands: dict, timeout: float = 20) -> list:
        return self._with_token(lambda url, tok: ws_call(url, tok, *commands, timeout=timeout), timeout)

    # ---- під'єднання ----
    def connect(self, url: str, token: str | None) -> dict:
        """Перевірити адресу й токен, і лише тоді зберегти. Без токена — лишається збережений."""
        url = clean_url(url)
        token = (token or "").strip() or None
        same = url == self.url()
        if token is None:
            if not same or not self.configured():      # чинний токен на іншу адресу не надсилаємо
                raise HomeError("Для нової адреси потрібен новий вхід або токен.")
            try:
                token_now = self.token() or ""
            except OSError:
                raise HomeError("За цією адресою ніхто не відповідає. Перевірте адресу й чи ввімкнений Home Assistant.") from None
        info = probe(url, token or token_now)
        self._save(url, info, token=token)
        return info

    def fixed(self, url: str) -> bool:
        """Іншу адресу чи токен задано змінними середовища: сховище тоді нічого не вирішує."""
        return bool(os.environ.get("HA_TOKEN") or os.environ.get("AIHOME_HA_CREDENTIALS") or os.environ.get("HA_URL", url).rstrip("/") != url)

    def connect_login(self, url: str, client: str, code: str, verifier: str = "", still=lambda: True) -> dict:
        """Завершити вхід через браузер: код → токени. Зберігається лише токен оновлення; still — чи цей вхід ще потрібен."""
        try:
            d = token_request(url, {"grant_type": "authorization_code", "code": code, "client_id": client, "code_verifier": verifier})
        except urllib.error.HTTPError:
            raise HomeError("Home Assistant не підтвердив вхід. Спробуйте ще раз.") from None
        except OSError:
            raise HomeError("За цією адресою ніхто не відповідає. Перевірте адресу й чи ввімкнений Home Assistant.") from None
        refresh = d.get("refresh_token")
        if not isinstance(refresh, str) or not refresh:
            raise HomeError("Home Assistant не підтвердив вхід. Спробуйте ще раз.")
        login = {"url": url, "client": client, "refresh": refresh}
        try:
            info = probe(url, d["access_token"])
            self._save(url, info, login=login, still=still)
        except BaseException:
            _revoke(login)                  # не під'єднались — зайвого входу в HA не лишаємо
            raise
        return info

    def _put(self, account: str, value: str | None) -> None:
        kr = self._kr()
        if value:
            kr.set_password(self._service, account, value)
        elif kr.get_password(self._service, account):
            kr.delete_password(self._service, account)

    def _save(self, url: str, info: dict, token: str | None = None, login: dict | None = None, still=lambda: True) -> None:
        if self._config is None:
            raise HomeError("Немає конфігурації ядра.")
        with self._change:
            if not still():
                raise HomeError("Вхід скасовано.")
            old_token, old = self._vault()
            before = {_ACCOUNT: old_token, _LOGIN: json.dumps(old) if old else None}
            after = {_ACCOUNT: token, _LOGIN: json.dumps(login) if login else None} if token or login else before
            try:
                for account in (_LOGIN, _ACCOUNT) if login else (_ACCOUNT, _LOGIN):     # спершу нове, тоді прибрати старе
                    if after[account] != before[account]:
                        self._put(account, after[account])
                self._config.set("ha", {**self._conf(), "url": url, "kind": info["kind"], "name": info["name"],
                                        "version": info["version"], "admin": info["admin"]})
            except Exception as e:          # noqa: BLE001
                for account, value in before.items():
                    try:
                        self._put(account, value)
                    except Exception:       # noqa: BLE001
                        pass
                raise HomeError("Не вдалося записати налаштування Mozok на диск." if isinstance(e, OSError) else
                                "Не вдалося зберегти токен у сховищі облікових даних Windows.") from None
            finally:
                self._reset()
        if (token or login) and old and old["url"] == url:      # на стару адресу не шлемо: там уже може бути хтось інший
            _revoke(old)

    def _reset(self) -> None:
        with self._lock:
            self._tok = self._states = None
            self._gen += 1
        self._access = self._refused = self._down = None
        self._kept, self._known, self._fails = "", None, 0

    def refresh(self) -> dict:
        """Оновити відоме про установку (версія, вид) — після оновлень Home Assistant чи переїзду."""
        info = probe(self.url(), self.token() or "")
        self._refused, self._fails = None, 0        # пустив: людину в HA вимкнули й увімкнули знову
        if self._config is not None:
            old = self._conf()
            new = {**old, "kind": info["kind"], "name": info["name"], "version": info["version"], "admin": info["admin"]}
            if new != old:
                self._config.set("ha", new)
        return info

    def forget(self) -> None:
        with self._change:
            old = self._vault()[1]
            for account in (_ACCOUNT, _LOGIN):
                try:
                    self._put(account, None)
                except Exception:           # noqa: BLE001
                    pass
            self._reset()
            try:
                if self._config is not None:
                    self._config.set("ha", {})
            finally:
                if old:                     # і коли диск відмовив: зі сховища вхід уже прибрано, удруге його не відкликати
                    _revoke(old)

    def describe(self) -> dict:
        c, o = self._conf(), self._browser()
        kind = c.get("kind")
        no = self._refused
        return {"configured": self.configured(), "url": self.url(), "kind": kind, "kind_title": KIND_TITLES.get(kind, ""),
                "name": c.get("name") or "", "version": c.get("version") or "", "admin": c.get("admin"),
                "own_token": any(self._vault()), "login": bool(o),
                "refused": no[2] if no else "", "supervisor": self.supervisor(), "token_page": self.url() + "/profile/security" if self.url() else ""}

    def supervisor(self) -> bool:
        """Чи є додатки й керування хостом. Вид ще невідомий — вважаємо, що є: дії самі скажуть, якщо ні."""
        return self._conf().get("kind") not in ("container", "core")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Токен не має піти слідом за переспрямуванням на чужу адресу."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def _login(stored: str | None) -> dict | None:
    try:
        d = json.loads(stored or "")
        return {k: str(d[k]) for k in ("url", "client", "refresh")}
    except (ValueError, KeyError, TypeError):
        return None


def token_request(url: str, form: dict, path: str = "/auth/token", timeout: float = 10) -> dict:
    """Запит до /auth/*: форма, без заголовка з токеном і без переспрямувань."""
    req = urllib.request.Request(url + path, method="POST", data=urllib.parse.urlencode(form).encode())
    with _open(req, timeout=timeout) as f:
        raw = f.read(100_000)
    if path != "/auth/token":
        return {}
    try:
        d = json.loads(raw)
        return {**d, "access_token": str(d["access_token"]), "expires_in": float(d.get("expires_in") or 0)}
    except (ValueError, KeyError, TypeError):
        raise HomeError("За цією адресою відповів не Home Assistant.") from None


def _revoke(o: dict) -> None:
    """Прибрати вхід Mozok і в самому Home Assistant. Не вийшло — він лишиться в профілі, доки його не приберуть."""
    try:
        token_request(o["url"], {"token": o["refresh"]}, "/auth/revoke", timeout=5)
    except Exception:                       # noqa: BLE001
        pass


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
            raise TokenRefused("Home Assistant не прийняв токен.")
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


def look(url: str) -> None:
    """Чи за адресою Home Assistant, ще до входу. Причини — ті самі, що й у probe."""
    try:
        with _open(url + "/manifest.json", timeout=5) as f:
            ok = "home assistant" in json.dumps(json.loads(f.read(200_000))).lower()
    except urllib.error.HTTPError as e:
        raise _http_error(e.code) from None
    except ValueError:
        ok = False
    except Exception as e:                  # noqa: BLE001
        raise _net_error(e) from None
    if not ok:
        raise HomeError("За цією адресою відповів не Home Assistant.")


def _http_error(code: int) -> HomeError:
    if 300 <= code < 400:
        return HomeError("Ця адреса переспрямовує на іншу. Вкажіть кінцеву адресу Home Assistant (можливо, https://).")
    return HomeError(f"За цією адресою відповів не Home Assistant (код {code}).")


def _net_error(e: Exception) -> HomeError:
    if "CERTIFICATE" in str(e).upper():
        return HomeError("Сертифікат цієї адреси не пройшов перевірку. Спробуйте адресу, що починається з http://.")
    return HomeError("За цією адресою ніхто не відповідає. Перевірте адресу й чи ввімкнений Home Assistant.")


def probe(url: str, token: str) -> dict:
    """Чи це Home Assistant, чи дійсний токен і який це вид установки. Нічого не змінює."""
    try:
        cfg = request(url, token, "GET", "/api/config", timeout=10)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise HomeError("Home Assistant не прийняв токен. Створіть новий і вставте його повністю.") from None
        raise _http_error(e.code) from None
    except UnicodeError:
        raise HomeError("У токені є зайві символи. Скопіюйте його ще раз.") from None
    except Exception as e:                  # noqa: BLE001
        raise _net_error(e) from None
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
