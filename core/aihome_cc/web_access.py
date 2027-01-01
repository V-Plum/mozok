"""Доступ до застосунку з домашньої мережі (AH-163): налаштування, під'єднання пристроїв, сеанси.

Модель:
  • Вимкнено типово. Увімкнений — ядро відкриває ДРУГИЙ порт на всіх адресах; 127.0.0.1:8787
    для вікна застосунку й MCP працює як раніше і від цього не залежить.
  • Пристрій під'єднується одноразовим кодом, який показує вікно застосунку (6 цифр, 5 хвилин).
    У відповідь отримує власний ключ сеансу (cookie HttpOnly). Токен оболонки в мережу не йде.
  • У файлі лежить лише SHA-256 ключа сеансу: украдений файл не дає увійти.
  • Ключ браузера з двох половин (AH-317): cookie й те, що сторінка тримає у своєму сховищі. Саму cookie браузер віддає
    кожному порту цього комп'ютера, тож агент, відкривши тут свою сторінку, дістав би її. Відбиток — від обох разом
    (joined), тому файл і печатка ті самі, що й були. need_key (Linux) — без другої половини не пускаємо зовсім.
  • Три рівні пристрою (AH-257, AH-207), обирає власник у вікні, коли видає код, і змінює там само:
      «перегляд» (view)  — стан дому, журнал, копії, оновлення; без дій, без агентів і їхніх розмов;
      «дії» (act)        — ще й дії, оновлення, паузи, схвалення запитів агентів; без розмов і терміналів;
      «повний» (full)    — ще й розмови, доручення й термінал агентів, тобто командний рядок цього комп'ютера.
    Нова установка пропонує «перегляд»; далі — рівень, який власник обрав минулого разу. Пристрої, під'єднані до цієї
    зміни, лишаються з повним контролем (рішення власника 25.12.2026): «дії дозволено» означало саме його.
  • З'єднання шифроване власним сертифікатом установки (web_tls.py, AH-187); звичайний HTTP на тому самому порту —
    свідомий вибір власника. В інтернет цей порт не виставляти.

  • Обидва файли стану запечатано (seal.py, AH-287). Сеанс, дописаний у файл не через Mozok, дав би програмі на цьому
    комп'ютері повний контроль через мережевий порт, де підпис власника не потрібен. Тому файл сеансів, змінений чи
    стертий не через Mozok, не дає жодного сеансу (пристрої під'єднують заново), а змінені налаштування означають
    «вимкнено». Вигляд файлів той самий, що й раніше: відбиток лежить лише в сховищі паролів.

Файли: state/web_access.json (увімкнено, порт), state/web_sessions.json (сеанси).
"""
from __future__ import annotations
import hashlib
import hmac
import ipaddress
import json
import math
import pathlib
import secrets
import socket
import threading
import time

from . import paths
from .file_seal import REDO, Background, FileSeal, SealDown

SEAL_SESSIONS, SEAL_SETTINGS = "web_sessions", "web_access"
SESSIONS_CHANGED = ("Перелік під'єднаних пристроїв змінено не через Mozok: жоден пристрій із нього не має доступу. "
                    "Під'єднайте потрібні пристрої заново")
SETTINGS_CHANGED = ("Налаштування доступу з мережі змінено не через Mozok: доступ вимкнено. "
                    "Увімкніть його заново, якщо він потрібен")
CONSOLE_CHANGED = {"settings": "Налаштування доступу з мережі змінено не через Mozok: доступ вимкнено. Нічого не зроблено; щоб видати посилання, повторіть команду.",
                   "sessions": "Перелік під'єднаних пристроїв змінено не через Mozok: жоден пристрій із нього не має доступу. Нічого не зроблено; щоб видати посилання, повторіть команду."}
SEALED = {"sessions": "Сеанси під'єднаних пристроїв запечатано: зміни не через Mozok тепер буде видно",
          "settings": "Налаштування доступу з мережі запечатано: зміни не через Mozok тепер буде видно"}

OLD_CLIENT = ("Цей пристрій просить доступ старим способом, без другого ключа. Перечитайте сторінку або оновіть інтеграцію Mozok "
              "у Home Assistant і введіть код ще раз.")

_SETTINGS = paths.STATE / "web_access.json"
_SESSIONS = paths.STATE / "web_sessions.json"

DEFAULT_PORT = 8788
CODE_TTL = 300            # код під'єднання живе 5 хвилин
CODE_TRIES = 5            # стільки хибних спроб — і код згорає
IP_TRIES = 8              # хибних спроб з однієї адреси за вікно
IP_WINDOW = 600
MAX_SESSIONS = 20
STALE_DAYS = 7            # місць немає — новий пристрій займає місце того, якого не бачили стільки: найчастіше це він сам, із втраченим ключем
IDLE_DAYS = 90            # сеанс, яким не користувались 90 діб, зникає сам
SEEN_SAVE_SEC = 300       # як часто писати «останній раз бачили» на диск
LEVELS = ("view", "act", "full", "ask")      # ask (AH-325) — не «вище» чи «нижче»: лише короткий стан і запитання до агента, без сторінок
OFFERED = ("view", "act", "full")             # що вікно пропонує для наступного пристрою: ask видають на вимогу, для Home Assistant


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


def is_loopback(addr: str) -> bool:
    """Адреса цього ж комп'ютера; IPv4 на сокеті IPv6 — теж."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_loopback or bool(getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped.is_loopback)


def joined(token: str, key: str) -> str:
    """Повний ключ сеансу з двох половин: cookie і ключа сторінки. У виданих нами двокрапки не буває."""
    return f"{token}:{key}" if token and key else token


def _load(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _read(path: pathlib.Path):
    """(вміст, чи файл є). Файл, що є, але не читається, — (None, True)."""
    try:
        return json.loads(path.read_text(encoding="utf-8")), True
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError):
        return None, True


def _number(v) -> bool:
    """Звичайне скінченне число: JSON у Python приймає й Infinity з NaN, а далі на них падає арифметика."""
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:                         # ціле, більше за будь-яке дробове
        return False


def _sessions_payload(items, legacy: bool = False) -> bytes:
    """Те, що покриває печатка сеансів: хто під'єднаний і з яким рівнем, і доба, коли пристрій востаннє бачили
    (від неї залежить, чи сеанс іще чинний: давно не бачений зникає сам). Точний час і адреса змінюються щохвилини
    й прав не дають."""
    def day(v):
        return int(v // 86400) if _number(v) else None
    rows = [{**{k: s.get(k) for k in ("id", "hash", "level", "can_act", "name", "created")}, **({"owner": s["owner"]} if "owner" in s else {}), **({} if legacy else {"seen_day": day(s.get("seen"))})}
            for s in items if isinstance(s, dict)]      # legacy — вигляд перших збірок із печаткою, без доби
    return json.dumps(sorted(rows, key=lambda r: str(r.get("id"))), ensure_ascii=False, sort_keys=True).encode("utf-8")


def _settings_payload(data) -> bytes:
    d = data if isinstance(data, dict) else {}
    return json.dumps({k: d.get(k) for k in ("enabled", "port", "default_level")}, ensure_ascii=False, sort_keys=True).encode("utf-8")


def _sound(s) -> bool:
    """Чи схожий запис на сеанс: один зіпсований рядок не має зірвати старт ядра чи вхід решти пристроїв."""
    return isinstance(s, dict) and all(isinstance(s.get(k), str) and s[k] for k in ("id", "hash")) \
        and all(_number(s.get(k, 0)) for k in ("seen", "created"))


def _save(path: pathlib.Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class WebAccess:
    def __init__(self, log, settings_path: pathlib.Path = _SETTINGS,
                 sessions_path: pathlib.Path = _SESSIONS, clock=time.time, seal=None, tls=None, need_key: bool = False, near: bool = False):
        self.log = log
        self.on_rekey = None                      # WebPush.forget: що зробили зі старим ключем пристрою, з новим не діє
        self.push_ids = set                       # web_push.WebPush.on_ids: кому йдуть сповіщення (AH-210)
        self.need_key = need_key                  # чи відмовляти ключам без другої половини: Linux, де агенти — окремий користувач
        self.near = near                          # Linux (AH-322): порт завжди приймає вікно на цьому ж комп'ютері; «увімкнено» — лише про мережу
        self.near_up = False                      # чи порт зараз відкрито хоча б для цього комп'ютера; виставляє HTTP-адаптер
        self.tls = tls                            # web_tls.Tls або None: тоді порт говорить лише HTTP (тести)
        self._ways: dict[str, bool] = {}          # сеанс → чи востаннє він прийшов шифрованим каналом (лише в пам'яті)
        self._new: dict[str, tuple[str, str]] = {}      # сеанс → (новий ключ, його відбиток), виданий і ще не вжитий: див. rotate()
        self._late: dict[str, tuple[str, float]] = {}      # відбиток заміненого ключа → (сеанс, доки діє)
        self._sp, self._ssp, self._now = settings_path, sessions_path, clock
        self._lock = threading.RLock()
        self.seal = seal                          # seal.Seal або None (тести без печатки)
        self._seals = {n: FileSeal(seal, n) for n in (SEAL_SETTINGS, SEAL_SESSIONS)}
        self.tell = None                          # журнал, коли ядро вже працює: (дія, ок, текст)
        self._later = Background()                # звірка для циклу подій: сам він на сховище не чекає
        self._untold: set[str] = set()            # про це ще не сказано в консолі власника (verify_first)
        self._just: set[str] = set()              # щойно виявлене посеред зміни: та сама зміна позначки не знімає
        self.changed: list[str] = []              # що з файлів змінено не через Mozok: "sessions", "settings" — для вікна
        self.notes: list[tuple[str, bool, str]] = []      # рядки журналу; ядро забирає їх, щойно журнал готовий
        # Що лежить на диску й відоме сховищу (назва печатки → вміст під печаткою). None — файл змінено не через Mozok
        # або печатки немає: тоді після невдалого запису повертати сховищу нема чого.
        self._disk: dict[str, bytes | None] = {}
        s, there = _read(settings_path)
        raw_set = _settings_payload(s)
        st_set = self._verdict(SEAL_SETTINGS, raw_set, there and not isinstance(s, dict))
        if st_set == "bad":
            self._unsigned("settings")
            s = {}                                # і порт, і пропонований рівень із такого файла не беремо
        s = s if isinstance(s, dict) else {}
        self._enabled = bool(s.get("enabled", False))
        self._port = s.get("port") if isinstance(s.get("port"), int) and not isinstance(s.get("port"), bool) and 1024 <= s["port"] <= 65535 and s["port"] != 8787 else DEFAULT_PORT
        raw, there_ss = _read(sessions_path)
        raw_ss = _sessions_payload(raw if isinstance(raw, list) else [])
        st_ss = self._verdict(SEAL_SESSIONS, raw_ss, there_ss and not isinstance(raw, list))
        if st_ss == "bad" and isinstance(raw, list):      # запечатано першою збіркою з печаткою (без доби «востаннє бачили»):
            old = _sessions_payload(raw, legacy=True)     # приймаємо один раз і нижче перепечатуємо по-новому
            if seal.check(SEAL_SESSIONS, old) == "ok":
                st_ss, raw_ss = "new", old
        if st_ss == "bad":
            self._unsigned("sessions")
            raw = []
        self._sessions: list[dict] = [x for x in raw if _sound(x)] \
            if isinstance(raw, list) else []
        for x in self._sessions:                  # запис, зроблений проміжною версією: «дії» не мають бути «can_act» для старішого ядра
            if x.get("level") in ("view", "act") and x.get("can_act") is True:
                x["can_act"] = False
        # Рівень, який вікно пропонує для нового пристрою. Установка, де вже є під'єднані пристрої з часів двох рівнів,
        # лишається з «повним» (рішення власника); решта починає з перегляду. Зі зміненого файла — завжди перегляд.
        self._default = s.get("default_level") if s.get("default_level") in OFFERED else ("full" if self._sessions and st_set != "bad" else "view")
        self._was = {SEAL_SETTINGS: raw_set, SEAL_SESSIONS: raw_ss}      # прочитане з файлів: до відповіді сховища — неперевірене (AH-332)
        self._was_old = _sessions_payload(raw if isinstance(raw, list) else [], legacy=True)
        self._from_file = {x.get("id") for x in self._sessions}
        self._code: dict | None = None            # {"code", "until", "tries"}
        self._fails: dict[str, list[float]] = {}  # адреса → часи хибних спроб
        self._dirty_at = 0.0
        self.listening: bool = False              # виставляє HTTP-адаптер
        self.listen_error: str = ""
        if seal is None:
            return
        # Перший запуск із печаткою запечатує обидві назви — і файл із версії без печатки, і те, що файла ще немає.
        # Саме тому файл, якого раніше не було, не може з'явитись «як із старої версії»: сховище вже знає, що він порожній.
        for name, part, st, was, there_now, now_payload in (
                (SEAL_SETTINGS, "settings", st_set, raw_set, there, self._settings_now()),
                (SEAL_SESSIONS, "sessions", st_ss, raw_ss, there_ss, _sessions_payload(self._sessions))):
            if st == "ok":
                self._disk[name] = was
            if st not in ("ok", "new") or (st == "ok" and (not there_now or now_payload == was)):
                continue
            try:
                if not there_now:                 # файла немає: печатка «порожньо», сам файл не створюємо
                    if seal.stamp(name, was):
                        self._disk[name] = was
                    continue
                if st == "new":                   # файл із версії без печатки: спершу печатка на те, що лежить, —
                    if not seal.stamp(name, was):     # тоді невдалий запис нижче не лишить сховище з відбитком, якого на диску немає
                        continue
                    self._disk[name] = was
                if now_payload != was:            # у пам'яті файл уже впорядковано, на диску має бути те саме
                    self._save_settings() if part == "settings" else self._commit(self._sessions, "")
                if st == "new" and self._disk.get(name) is not None:
                    self._say("web.seal", True, SEALED[part])
            except (OSError, WebAccessError) as e:
                self.log.error("доступ із мережі: файл не запечатано (%r)", e)

    def _verdict(self, name: str, payload: bytes, unreadable: bool) -> str:
        """Що каже печатка про файл: "ok", "new" (сховище про нього ще не чуло), "bad" (змінено, стерто чи підкладено
        не через Mozok), "off" (сховища паролів немає). Відсутній файл і порожній — одне й те саме."""
        st = self._seals[name].check(payload)
        return "bad" if st == "ok" and unreadable else st      # сміття на місці запечатаного порожнього — теж зміна

    def _say(self, *row) -> None:
        if self.tell is None:
            self.notes.append(row)
            return
        try:
            self.tell(*row)
        except Exception as e:                    # noqa: BLE001 — журнал зайнятий: те, що вже вирішено про файл, від нього не залежить
            self.log.warning("доступ із мережі: рядок журналу не записано: %r", e)

    def _unsigned(self, part: str) -> None:
        if part not in self.changed:
            self.changed.append(part)
        self._untold.add(part)
        self.log.error("доступ із мережі: файл налаштувань змінено не через Mozok — доступ вимкнено" if part == "settings"
                       else "доступ із мережі: файл сеансів змінено не через Mozok — жоден пристрій із нього не має доступу")
        self._say("web.unsigned", False, SETTINGS_CHANGED if part == "settings" else SESSIONS_CHANGED)

    def _soon(self) -> None:
        """Звірити у фоні, не частіше, ніж раз на file_seal.EVERY: сюди ходить цикл подій, а сховище може мовчати довго."""
        self._later.nudge(list(self._seals.values()), self._verify)

    def _verify(self, force: bool = False) -> None:
        """Сховище мовчало на старті (AH-332): щойно воно відповість, звірити прочитане. force — перед кожною зміною, під замком."""
        if force:
            self._just.clear()
        if not any(x.waiting for x in self._seals.values()):
            return
        with self._lock:
            for name, part in ((SEAL_SETTINGS, "settings"), (SEAL_SESSIONS, "sessions")):
                st = self._seals[name].again(force)
                if st is None:
                    continue
                if st == "bad" and part == "sessions" and self.seal.check(name, self._was_old) == "ok":      # печатка першої збірки: див. вище
                    st = "new"
                try:
                    self._judge(name, part, st)
                except (OSError, WebAccessError) as e:      # сховище чи диск знову підвели: запечатається з наступним записом
                    self.log.error("доступ із мережі: файл не запечатано (%r)", e)
                    self._seals[name].owe()

    def _judge(self, name: str, part: str, st: str) -> None:
        save = self._save_settings if part == "settings" else lambda: self._commit(self._sessions, "")
        if st == "bad":                           # спершу забрати доступ, потім казати й писати
            self._just.add(part)
            if part == "settings":                # як і на старті: зі зміненого файла не беремо ні порту, ні рівня
                self._enabled, self._port, self._default, self._code = False, DEFAULT_PORT, "view", None
            else:
                self._sessions = [s for s in self._sessions if s.get("id") not in self._from_file]
            self._unsigned(part)
            if part == "sessions" and self._sessions:                    # пристрої, які власник під'єднав уже за цей запуск, лишаються
                save()
        elif st == REDO:
            save()
        elif st == "new":
            if (self._sp if part == "settings" else self._ssp).exists():
                save()
                self._say("web.seal", True, SEALED[part])
            elif self._seals[name].stamp(self._was[name]):
                self._disk[name] = self._was[name]
        elif (self._settings_now() if part == "settings" else _sessions_payload(self._sessions)) == self._was[name]:
            self._disk[name] = self._was[name]
        else:                                     # поки сховище мовчало, файл переписували без печатки
            save()

    def _settings_now(self) -> bytes:
        return _settings_payload({"enabled": self._enabled, "port": self._port, "default_level": self._default})

    def _stamped(self, name: str, payload: bytes, write) -> None:
        """Відбиток у сховище, потім файл. Сховище щойно зникло — WebAccessError, і нічого не записано. Файл не
        записався — сховищу повертаємо відбиток того, що справді лежить на диску (а не того, що в пам'яті)."""
        try:
            mac = self._seals[name].stamp(payload)
        except SealDown as e:
            raise WebAccessError(str(e)) from None
        try:
            write()
        except OSError:
            if mac and self._disk.get(name) is not None:
                try:
                    self.seal.stamp(name, self._disk[name])
                except OSError:
                    pass
            raise
        self._disk[name] = payload if mac else None

    def _commit(self, sessions: list[dict], part: str = "sessions") -> None:
        """Записати новий перелік сеансів і лише тоді взяти його в роботу: у пам'яті не має бути того, чого немає на диску."""
        self._stamped(SEAL_SESSIONS, _sessions_payload(sessions), lambda: _save(self._ssp, sessions))
        self._sessions = sessions
        self._settled(part)

    def verify_first(self) -> None:
        """Перед запрошенням власника з консолі: якщо файл змінено не через Mozok, а консолі про це ще не сказано, —
        сказати й не робити нічого. Вікна, де видно позначку, там немає, а вмикання доступу її б прибрало."""
        with self._lock:
            self._verify(True)
            if self._untold:
                part = "settings" if "settings" in self._untold else "sessions"
                self._untold.clear()
                raise WebAccessError(CONSOLE_CHANGED[part])

    def accept(self, part: str) -> None:
        """Власник прочитав «змінено не через Mozok» і лишає те, що Mozok має зараз (зі зміненого файла не взято
        нічого): запечатати це й прибрати позначку."""
        if part == "tls" and self.tls is not None:
            return self.tls.accept()              # поза замком сеансів: сховище паролів може відповідати довго
        with self._lock:
            self._verify(True)
            if part == "sessions":
                self._commit(self._sessions)
            elif part == "settings":
                self._save_settings()
                self._settled("settings")
            else:
                raise WebAccessError("accept: sessions або settings")

    def _settled(self, part: str) -> None:
        """Власник щойно сам змінив цю частину у вікні — позначка «змінено не через Mozok» своє відслужила."""
        if part in self.changed and part not in self._just:
            self.changed.remove(part)
            self._untold.discard(part)

    # ---- налаштування ----
    @property
    def enabled(self) -> bool:
        self._soon()                              # це питає й цикл, що тримає порт: підкинуте «увімкнено» має закритись саме
        return self._enabled

    def lets_in(self, ip: str) -> bool:
        """Чи приймаємо зараз пристрої з цієї адреси: з мережі — коли доступ увімкнено, із цього ж комп'ютера — ще й за near."""
        return self._enabled or (self.near and is_loopback(ip))

    @property
    def port(self) -> int:
        return self._port

    def configure(self, enabled: bool | None = None, port: int | None = None) -> None:
        with self._lock:
            self._verify(True)
            was = (self._enabled, self._port)
            if port is not None:
                if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
                    raise WebAccessError("Порт — число від 1024 до 65535.")
                if port == 8787:
                    raise WebAccessError("Порт 8787 зайнятий самим ядром. Виберіть інший.")
                self._port = port
            if enabled is not None:
                self._enabled = bool(enabled)
            try:
                self._save_settings()
            except (OSError, WebAccessError):
                self._enabled, self._port = was
                raise
            if not self._enabled and not self.near:
                self._code = None
            self._settled("settings")

    def _save_settings(self) -> None:
        data = {"enabled": self._enabled, "port": self._port, "default_level": self._default}
        self._stamped(SEAL_SETTINGS, _settings_payload(data), lambda: _save(self._sp, data))

    def used(self) -> bool:
        """Чи доступом із мережі вже користуються (для web_tls: таку установку без HTTP не лишаємо)."""
        return self._enabled or bool(self._sessions)

    # ---- під'єднання ----
    def new_code(self, level: str | None = None) -> dict:
        """Код під'єднання для одного пристрою з рівнем level (без нього — той, що пропонує вікно)."""
        with self._lock:
            self._verify(True)
            if not self._enabled and not self.near:
                raise WebAccessError("Спершу ввімкніть доступ із мережі.")
            if level is not None and level not in LEVELS:
                raise WebAccessError("Рівень пристрою: view, act, full або ask.")
            level = level or self._default
            if level != self._default and level in OFFERED:
                was = self._default
                self._default = level
                try:
                    self._save_settings()
                except (OSError, WebAccessError):
                    self._default = was
                    raise
            self._code = {"code": f"{secrets.randbelow(10**6):06d}", "until": self._now() + CODE_TTL, "tries": 0, "level": level}
            return {"code": self._code["code"], "until": self._code["until"], "level": level}

    def _blocked(self, ip: str) -> bool:
        if self.near and is_loopback(ip):         # за цією адресою і вікно власника, і агенти: чужі хибні спроби не мають його зачинити; код і так живе п'ять спроб
            return False
        now = self._now()
        hits = [t for t in self._fails.get(ip, []) if now - t < IP_WINDOW]
        self._fails[ip] = hits
        return len(hits) >= IP_TRIES

    def pair(self, code: str, name: str, ip: str, agent: str = "", key: str = "") -> tuple[str, dict]:
        """Обмін коду на ключ сеансу. Повертає (ключ для cookie, публічний опис сеансу). key — друга половина ключа."""
        if self.need_key and not key:             # до перевірки коду: він лишається чинним, спроба не рахується
            raise WebAccessError(OLD_CLIENT)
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
                raise WebAccessError("Код не підходить або вже не діє. Новий беруть на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі.")
            level = c.get("level") if c.get("level") in LEVELS else "view"
            got = self._enter(name, ip, agent, key, level)
            self._code = None                       # код одноразовий; якщо запис не вдався, він ще діє — пристрій спробує знову
            return got

    def admit_owner(self, name: str, ip: str, agent: str, key: str, instead: str | None = None) -> tuple[str, dict]:
        """Сеанс власника (AH-317): хто його заслужив, вирішує owner_access. Лише з другою половиною ключа.
        instead — попередній сеанс того самого браузера: його місце й займаємо."""
        if not key:
            raise WebAccessError(OLD_CLIENT)
        if not self.lets_in(ip):
            raise WebAccessError("Спершу ввімкніть доступ із мережі.")
        with self._lock:
            return self._enter(name, ip, agent, key, "full", {"owner": True}, instead)

    def owners(self) -> list[dict]:
        with self._lock:
            self._verify(True)
            return [self._public(s) for s in self._pruned() if s.get("owner") is True]

    def _enter(self, name: str, ip: str, agent: str, key: str, level: str, more: dict | None = None,
               instead: str | None = None) -> tuple[str, dict]:
        """Новий сеанс, уже на диску. Під замком."""
        self._verify(True)
        if not self.lets_in(ip):                  # щойно з'ясувалось, що «увімкнено» підкинули у файл: і код, виданий за ним, не діє
            raise WebAccessError("Спершу ввімкніть доступ із мережі.")
        now, live, gone = self._now(), [s for s in self._pruned() if s["id"] != instead], None
        if len(live) >= MAX_SESSIONS:
            gone = min(live, key=lambda s: s.get("seen", 0))
            if now - gone.get("seen", 0) < STALE_DAYS * 86400 and not more:      # власник, що втратив пристрій, має увійти завжди
                raise WebAccessError("Під'єднано забагато пристроїв. Зайві відкликають на комп'ютері з Mozok або з пристрою власника: Налаштування → Доступ із мережі.")
            live = [s for s in live if s is not gone]
        token = secrets.token_urlsafe(32)
        name = " ".join(str(name or "").split())[:40] or "Пристрій"
        sess = {"id": secrets.token_hex(6), "hash": _hash(joined(token, key)), "name": name, "created": now,
                "seen": now, "ip": ip, "agent": str(agent or "")[:200], "level": level, "can_act": level == "full", **(more or {})}
        self._commit([*live, sess])               # і знімає позначку «змінено не через Mozok»: вона сама радить під'єднати пристрої заново
        self.log.info("доступ із мережі: під'єднано пристрій «%s» (%s), рівень %s", name, ip, level)
        return token, {**self._public(sess), **({"instead": gone["name"]} if gone else {})}

    # ---- сеанси ----
    def _pruned(self) -> list[dict]:
        limit = self._now() - IDLE_DAYS * 86400
        return [s for s in self._sessions if s.get("seen", 0) >= limit]

    def _prune(self) -> None:
        """Давно не бачені сеанси зникають із пам'яті; на диск це піде з наступним записом."""
        self._sessions = self._pruned()

    @property
    def plain_ok(self) -> bool:
        """Чи приймати з'єднання без шифрування."""
        return self.tls is None or self.tls.plain

    def rotate(self, token: str) -> str | None:
        """Новий ключ для сеансу, чий теперішній ходив мережею без шифрування. У файл він потрапляє, лише коли пристрій прийде
        з ним: до того чинний старий, тож ні загублена відповідь, ні перезапуск, ні повернення старішого ядра пристрою не
        від'єднують. Далі старий діє ще хвилину (сусідні запити сторінки вже в дорозі), але нового за нього вже не видають.
        Того, хто підслухав старий ключ і прийшов раніше за пристрій, відрізнити неможливо: від цього — лише нове під'єднання."""
        h = _hash(token)
        with self._lock:
            for s in self._sessions:
                if hmac.compare_digest(s["hash"], h):
                    if s["id"] not in self._new:      # сторінка спитала двічі — той самий новий ключ
                        new = secrets.token_urlsafe(32)
                        self._new[s["id"]] = (new, _hash(new))
                    return self._new[s["id"]][0]
        return None

    def pending(self, sid: str) -> bool:
        """Новий ключ уже видано, але на диску досі старий — його ще рано прибирати з пристрою."""
        with self._lock:
            return sid in self._new

    def _find(self, h: str) -> dict | None:
        """Сеанс за відбитком ключа — чинного, щойно виданого або щойно заміненого."""
        now = self._now()
        for s in self._sessions:
            if hmac.compare_digest(s["hash"], h):
                return s
            new = self._new.get(s["id"])
            if new is not None and hmac.compare_digest(new[1], h):      # пристрій прийшов із новим ключем
                fresh = dict(s, hash=h)
                try:
                    self._commit([fresh if x is s else x for x in self._sessions], "")
                except (OSError, WebAccessError) as e:
                    self.log.warning("доступ із мережі: ключ пристрою ще не замінено (%r)", e)
                    return s                      # обидва ключі діють, наступний запит спробує знову
                self._late[s["hash"]] = (s["id"], now + 60)
                del self._new[s["id"]]
                if self.on_rekey is not None:
                    self.on_rekey(s["id"])
                return fresh
        sid, until = self._late.get(h, ("", 0.0))
        if now > until:
            self._late.pop(h, None)
            return None
        return next((s for s in self._sessions if s["id"] == sid), None)

    def auth(self, token: str, ip: str = "", secure: bool | None = None) -> dict | None:
        """Сеанс за ключем або None. Оновлює «останній раз бачили»."""
        self._soon()
        if not token or not self.lets_in(ip) or (self.need_key and ":" not in token):
            return None
        h = _hash(token)
        with self._lock:
            s = self._find(h)
            if s is not None:
                now = self._now()
                if now - s.get("seen", 0) > IDLE_DAYS * 86400:
                    return None
                s["seen"] = now
                if secure is not None:
                    self._ways[s["id"]] = secure
                if ip:
                    s["ip"] = ip
                if now - self._dirty_at > SEEN_SAVE_SEC:
                    self._dirty_at = now
                    try:                      # «востаннє бачили» — не привід відмовити пристроєві у вході
                        self._commit(self._sessions, "")
                    except (OSError, WebAccessError) as e:
                        self.log.warning("доступ із мережі: «востаннє бачили» не записано (%r)", e)
                return {**self._public(s), "late": True} if h in self._late else self._public(s)      # late — замінений ключ у свою останню хвилину
        return None

    def revoke(self, sid: str) -> str:
        with self._lock:
            self._verify(True)
            for s in self._sessions:
                if s["id"] == sid:
                    self._commit([x for x in self._sessions if x is not s])
                    self.log.info("доступ із мережі: відкликано пристрій «%s»", s["name"])
                    return s["name"]
        raise KeyError(sid)

    def revoke_token(self, token: str) -> None:
        h = _hash(token)
        with self._lock:
            self._verify(True)
            gone = self._find(h)
            self._commit([s for s in self._sessions if s is not gone], "")

    def set_level(self, sid: str, level: str) -> str:
        if level not in LEVELS:
            raise WebAccessError("Рівень пристрою: view, act, full або ask.")
        with self._lock:
            self._verify(True)
            for s in self._sessions:
                if s["id"] == sid:
                    if s.get("owner") is True:
                        raise WebAccessError("Це пристрій власника: рівень у нього завжди повний. Його можна лише відкликати.")
                    new = dict(s, level=level, can_act=level == "full")      # can_act — для старішого ядра (див. level_of)
                    self._commit([new if x is s else x for x in self._sessions])
                    return s["name"]
        raise KeyError(sid)

    def set_can_act(self, sid: str, can_act: bool) -> str:
        """Запит від вікна старішої версії: там «дії» означали повний контроль."""
        return self.set_level(sid, "full" if can_act else "view")

    def _public(self, s: dict) -> dict:
        lv = level_of(s)
        return {**{k: s.get(k) for k in ("id", "name", "created", "seen", "ip", "agent")}, "level": lv,
                "can_act": lv in ("act", "full"), "agents": lv == "full", "owner": s.get("owner") is True, "secure": self._ways.get(s["id"])}

    def bases(self) -> list[str]:
        """Адреси мережевого порту: за IP і, останньою, за ім'ям комп'ютера."""
        scheme = "https" if self.tls is not None and self.tls.context is not None else "http"
        return [f"{scheme}://{h}:{self._port}" for h in [*lan_addresses(), socket.gethostname().lower()]]

    def level(self, sid: str) -> str | None:
        """Рівень сеансу для сповіщень (AH-210): "" — доступ вимкнено зовсім, None — такого пристрою (вже) немає."""
        with self._lock:
            s = next((s for s in self._pruned() if s["id"] == sid), None)
            return None if s is None else level_of(s) if self._enabled else ""

    def describe(self) -> dict:
        self._soon()
        bases, tls, pushed = self.bases(), self.tls.describe() if self.tls is not None else None, self.push_ids()
        with self._lock:
            self._prune()
            code = self._code if self._code and self._now() <= self._code["until"] else None
            return {
                "enabled": self._enabled, "port": self._port,
                "listening": self.listening, "error": self.listen_error or (tls["error"] if tls and not tls["plain"] else ""),
                "host": socket.gethostname(),
                "urls": bases[:-1], "named_url": bases[-1],
                "tls": tls,
                "code": {"code": code["code"], "until": code["until"], "level": code.get("level", "view")} if code else None,
                "default_level": self._default,
                "changed": list(self.changed),       # що змінено не через Mozok і тому не діє: вікно каже про це
                "sessions": sorted(({**self._public(s), "push": s["id"] in pushed} for s in self._sessions),
                                   key=lambda x: -x["seen"]),
            }
