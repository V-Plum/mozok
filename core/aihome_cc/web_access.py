"""Доступ до застосунку з домашньої мережі (AH-163): налаштування, під'єднання пристроїв, сеанси.

Модель:
  • Вимкнено типово. Увімкнений — ядро відкриває ДРУГИЙ порт на всіх адресах; 127.0.0.1:8787
    для вікна застосунку й MCP працює як раніше і від цього не залежить.
  • Пристрій під'єднується одноразовим кодом, який показує вікно застосунку (6 цифр, 5 хвилин).
    У відповідь отримує власний ключ сеансу (cookie HttpOnly). Токен оболонки в мережу не йде.
  • У файлі лежить лише SHA-256 ключа сеансу: украдений файл не дає увійти.
  • Три рівні пристрою (AH-257, AH-207), обирає власник у вікні, коли видає код, і змінює там само:
      «перегляд» (view)  — стан дому, журнал, копії, оновлення; без дій, без агентів і їхніх розмов;
      «дії» (act)        — ще й дії, оновлення, паузи, схвалення запитів агентів; без розмов і терміналів;
      «повний» (full)    — ще й розмови, доручення й термінал агентів, тобто командний рядок цього комп'ютера.
    Нова установка пропонує «перегляд»; далі — рівень, який власник обрав минулого разу. Пристрої, під'єднані до цієї
    зміни, лишаються з повним контролем (рішення власника 25.12.2026): «дії дозволено» означало саме його.
  • З'єднання — звичайний HTTP: лише для домашньої мережі, якій довіряють. В інтернет цей порт не виставляти.

Файли: state/web_access.json (увімкнено, порт), state/web_sessions.json (сеанси).
"""
from __future__ import annotations
import hashlib
import hmac
import ipaddress
import json
import pathlib
import secrets
import socket
import threading
import time

from . import paths

_SETTINGS = paths.STATE / "web_access.json"
_SESSIONS = paths.STATE / "web_sessions.json"

DEFAULT_PORT = 8788
CODE_TTL = 300            # код під'єднання живе 5 хвилин
CODE_TRIES = 5            # стільки хибних спроб — і код згорає
IP_TRIES = 8              # хибних спроб з однієї адреси за вікно
IP_WINDOW = 600
MAX_SESSIONS = 20
IDLE_DAYS = 90            # сеанс, яким не користувались 90 діб, зникає сам
SEEN_SAVE_SEC = 300       # як часто писати «останній раз бачили» на диск
LEVELS = ("view", "act", "full")


def level_of(s: dict) -> str:
    """Рівень сеансу. Сеанс із часів двох рівнів (без поля level): «дії дозволено» тоді означало повний контроль.

    Поле can_act у файлі — для старішого ядра, якщо до нього повернуться: воно знає лише «усе або перегляд», тому
    true там стоїть тільки в повного рівня. Якщо старіше ядро після відкату звузило пристрій (can_act: false, а level
    лишився «full»), вірити треба йому. Незрозумілий level — це перегляд, а не «як було колись»."""
    lv = s.get("level")
    if lv is None:
        return "full" if s.get("can_act") is True else "view"
    if lv not in LEVELS or (lv == "full" and s.get("can_act") is False):
        return "view"
    return lv


class WebAccessError(Exception):
    """Помилка з текстом для людини."""


def is_private(ip: str) -> bool:
    """Адреса з домашньої мережі (RFC 1918, link-local, loopback, IPv6 ULA)."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_private or a.is_loopback or a.is_link_local


def lan_addresses() -> list[str]:
    """Приватні IPv4-адреси цього комп'ютера; перша — та, з якої він ходить у мережу."""
    out: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.168.255.255", 9))     # пакет не надсилається, лише вибір маршруту
            out.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            out.append(info[4][0])
    except OSError:
        pass
    seen: list[str] = []
    for ip in out:
        if ip not in seen and is_private(ip) and not ip.startswith(("127.", "169.254.")):
            seen.append(ip)
    return seen


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _load(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(path: pathlib.Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class WebAccess:
    def __init__(self, log, settings_path: pathlib.Path = _SETTINGS,
                 sessions_path: pathlib.Path = _SESSIONS, clock=time.time):
        self.log = log
        self._sp, self._ssp, self._now = settings_path, sessions_path, clock
        self._lock = threading.RLock()
        s = _load(settings_path, {})
        s = s if isinstance(s, dict) else {}
        self._enabled = bool(s.get("enabled", False))
        self._port = s.get("port") if isinstance(s.get("port"), int) else DEFAULT_PORT
        raw = _load(sessions_path, [])
        self._sessions: list[dict] = [x for x in raw if isinstance(x, dict) and x.get("hash")] \
            if isinstance(raw, list) else []
        for x in self._sessions:                  # запис, зроблений проміжною версією: «дії» не мають бути «can_act» для старішого ядра
            if x.get("level") in ("view", "act") and x.get("can_act") is True:
                x["can_act"] = False
        # Рівень, який вікно пропонує для нового пристрою. Установка, де вже є під'єднані пристрої з часів двох рівнів,
        # лишається з «повним» (рішення власника); решта починає з перегляду.
        self._default = s.get("default_level") if s.get("default_level") in LEVELS else ("full" if self._sessions else "view")
        self._code: dict | None = None            # {"code", "until", "tries"}
        self._fails: dict[str, list[float]] = {}  # адреса → часи хибних спроб
        self._dirty_at = 0.0
        self.listening: bool = False              # виставляє HTTP-адаптер
        self.listen_error: str = ""

    # ---- налаштування ----
    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def port(self) -> int:
        return self._port

    def configure(self, enabled: bool | None = None, port: int | None = None) -> None:
        with self._lock:
            if port is not None:
                if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
                    raise WebAccessError("Порт — число від 1024 до 65535.")
                if port == 8787:
                    raise WebAccessError("Порт 8787 зайнятий самим ядром. Виберіть інший.")
                self._port = port
            if enabled is not None:
                self._enabled = bool(enabled)
                if not self._enabled:
                    self._code = None
            self._save_settings()

    def _save_settings(self) -> None:
        _save(self._sp, {"enabled": self._enabled, "port": self._port, "default_level": self._default})

    # ---- під'єднання ----
    def new_code(self, level: str | None = None) -> dict:
        """Код під'єднання для одного пристрою з рівнем level (без нього — той, що пропонує вікно)."""
        with self._lock:
            if not self._enabled:
                raise WebAccessError("Спершу ввімкніть доступ із мережі.")
            if level is not None and level not in LEVELS:
                raise WebAccessError("Рівень пристрою: view, act або full.")
            level = level or self._default
            if level != self._default:
                self._default = level
                self._save_settings()
            self._code = {"code": f"{secrets.randbelow(10**6):06d}", "until": self._now() + CODE_TTL, "tries": 0, "level": level}
            return {"code": self._code["code"], "until": self._code["until"], "level": level}

    def _blocked(self, ip: str) -> bool:
        now = self._now()
        hits = [t for t in self._fails.get(ip, []) if now - t < IP_WINDOW]
        self._fails[ip] = hits
        return len(hits) >= IP_TRIES

    def pair(self, code: str, name: str, ip: str, agent: str = "") -> tuple[str, dict]:
        """Обмін коду на ключ сеансу. Повертає (ключ, публічний опис сеансу)."""
        with self._lock:
            now = self._now()
            if self._blocked(ip):
                raise WebAccessError("Забагато спроб із цього пристрою. Спробуйте за 10 хвилин.")
            c = self._code
            good = (c is not None and now <= c["until"]
                    and hmac.compare_digest(str(code).strip().encode(), c["code"].encode()))
            if not good:
                self._fails.setdefault(ip, []).append(now)
                if c is not None:
                    c["tries"] += 1
                    if c["tries"] >= CODE_TRIES or now > c["until"]:
                        self._code = None
                self.log.warning("доступ із мережі: хибний код під'єднання з %s", ip)
                raise WebAccessError("Код не підходить або вже не діє. Отримайте новий у вікні застосунку.")
            level = c.get("level") if c.get("level") in LEVELS else "view"
            self._code = None                       # код одноразовий
            self._prune()
            if len(self._sessions) >= MAX_SESSIONS:
                raise WebAccessError("Під'єднано забагато пристроїв. Відкличте зайві у вікні застосунку.")
            token = secrets.token_urlsafe(32)
            name = " ".join(str(name or "").split())[:40] or "Пристрій"
            sess = {"id": secrets.token_hex(6), "hash": _hash(token), "name": name, "created": now,
                    "seen": now, "ip": ip, "agent": str(agent or "")[:200], "level": level, "can_act": level == "full"}
            self._sessions.append(sess)
            _save(self._ssp, self._sessions)
            self.log.info("доступ із мережі: під'єднано пристрій «%s» (%s), рівень %s", name, ip, level)
            return token, self._public(sess)

    # ---- сеанси ----
    def _prune(self) -> None:
        limit = self._now() - IDLE_DAYS * 86400
        self._sessions = [s for s in self._sessions if s.get("seen", 0) >= limit]

    def auth(self, token: str, ip: str = "") -> dict | None:
        """Сеанс за ключем або None. Оновлює «останній раз бачили»."""
        if not token or not self._enabled:
            return None
        h = _hash(token)
        with self._lock:
            for s in self._sessions:
                if hmac.compare_digest(s["hash"], h):
                    now = self._now()
                    if now - s.get("seen", 0) > IDLE_DAYS * 86400:
                        return None
                    s["seen"] = now
                    if ip:
                        s["ip"] = ip
                    if now - self._dirty_at > SEEN_SAVE_SEC:
                        self._dirty_at = now
                        _save(self._ssp, self._sessions)
                    return self._public(s)
        return None

    def revoke(self, sid: str) -> str:
        with self._lock:
            for s in self._sessions:
                if s["id"] == sid:
                    self._sessions.remove(s)
                    _save(self._ssp, self._sessions)
                    self.log.info("доступ із мережі: відкликано пристрій «%s»", s["name"])
                    return s["name"]
        raise KeyError(sid)

    def revoke_token(self, token: str) -> None:
        h = _hash(token)
        with self._lock:
            self._sessions = [s for s in self._sessions if not hmac.compare_digest(s["hash"], h)]
            _save(self._ssp, self._sessions)

    def set_level(self, sid: str, level: str) -> str:
        if level not in LEVELS:
            raise WebAccessError("Рівень пристрою: view, act або full.")
        with self._lock:
            for s in self._sessions:
                if s["id"] == sid:
                    s["level"], s["can_act"] = level, level == "full"      # can_act — для старішого ядра (див. level_of)
                    _save(self._ssp, self._sessions)
                    return s["name"]
        raise KeyError(sid)

    def set_can_act(self, sid: str, can_act: bool) -> str:
        """Запит від вікна старішої версії: там «дії» означали повний контроль."""
        return self.set_level(sid, "full" if can_act else "view")

    @staticmethod
    def _public(s: dict) -> dict:
        lv = level_of(s)
        return {**{k: s.get(k) for k in ("id", "name", "created", "seen", "ip", "agent")}, "level": lv,
                "can_act": lv != "view", "agents": lv == "full"}

    def describe(self) -> dict:
        with self._lock:
            self._prune()
            code = self._code if self._code and self._now() <= self._code["until"] else None
            return {
                "enabled": self._enabled, "port": self._port,
                "listening": self.listening, "error": self.listen_error,
                "host": socket.gethostname(),
                "urls": [f"http://{ip}:{self._port}" for ip in lan_addresses()],
                "code": {"code": code["code"], "until": code["until"], "level": code.get("level", "view")} if code else None,
                "default_level": self._default,
                "sessions": sorted((self._public(s) for s in self._sessions),
                                   key=lambda x: -x["seen"]),
            }
