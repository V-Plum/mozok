"""Власник там, де немає вікна застосунку (AH-317): запрошення з консолі сервера, PIN і відкриті ним права.

  • Запрошення. `mozok owner` (root, owner_console.py) дає одноразове посилання на 10 хвилин. Браузер, що його відкрив,
    стає власником не одразу: сторінка показує чотири цифри, і їх треба ввести в консолі. Якщо посилання відкрив хтось
    інший, власник своїх цифр не бачить і підтвердити чужий браузер навіть помилково не зможе. Хибні спроби посилання не спалюють: вгадати його не можна, а зіпсувати чужий вхід не має бути легко.
  • PIN. Відбиток scrypt лежить у сховищі паролів. Його питають лише в чинного сеансу власника, тож агент без сеансу не може
    ні вгадувати, ні вичерпати спроби. Спробу записано до перевірки; пауза росте до 15 хвилин і переживає перезапуск ядра.
  • Відкрито. Після PIN сеанс може те саме, що вікно застосунку, доки ним користуються: 15 хвилин тиші — і PIN знову.
    Ключ цього відкриття живе в пам'яті сторінки й у пам'яті ядра.
"""
from __future__ import annotations
import hashlib
import hmac
import json
import secrets
import threading
import time

from . import paths
from .web_access import WebAccessError, is_loopback

SERVICE = "Mozok"
LINK_TTL, TICKET_TTL = 600, 120
OPEN_SEC = 900                    # стільки права лишаються відкритими без жодного запиту
PIN_MIN, PIN_MAX = 6, 64
FREE_TRIES, PAUSE_FIRST, PAUSE_MAX = 3, 30, 900
DIGIT_TRIES = 3
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}

BAD_LINK = "Посилання власника не підходить або вже не діє. Отримайте нове на сервері: sudo mozok owner."
USED_LINK = "Це посилання вже відкрили на іншому пристрої. Якщо це були не ви, натисніть у консолі Enter без цифр і отримайте нове: sudo mozok owner."
SAID_NO = "У консолі сервера цей браузер не підтвердили. Отримайте нове посилання: sudo mozok owner."
NO_PIN = "PIN ще не задано. Задайте його на сервері: sudo mozok owner."
BAD_PIN = "PIN не підходить."
SHORT_PIN = "PIN має бути від 6 до 64 знаків."


class OwnerError(WebAccessError):
    """Відмова з текстом для людини; wait — скільки секунд чекати до наступної спроби."""

    def __init__(self, text: str, wait: int = 0):
        super().__init__(text)
        self.wait = wait


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def pause_after(fails: int) -> int:
    return 0 if fails < FREE_TRIES else min(PAUSE_MAX, PAUSE_FIRST * 2 ** min(fails - FREE_TRIES, 10))


class OwnerAccess:
    def __init__(self, web, log, vault, clock=time.time):
        """vault — функція, що віддає сховище паролів."""
        self.web, self.log, self._vault, self._now = web, log, vault, clock
        self._user = "owner:" + _sha(str(paths.DATA).lower())[:16]
        self._lock = threading.RLock()            # запрошення й відкриті права: відповідає миттєво, його беруть і в циклі подій
        self._pin_lock = threading.Lock()         # запис PIN: scrypt триває довго, тому окремо
        self._told = 0.0
        self._invite: dict | None = None          # {"hash", "until", "claim": None | {...}}
        self._open: dict[str, tuple[str, float]] = {}      # сеанс → (відбиток ключа, коли ним користувались)

    # ---- PIN ----
    def _pin(self) -> dict | None:
        try:
            rec = json.loads(self._vault().get_password(SERVICE, self._user) or "null")
        except ValueError:
            return None
        return rec if isinstance(rec, dict) and rec.get("hash") and rec.get("salt") else None

    def _put(self, rec: dict) -> None:
        self._vault().set_password(SERVICE, self._user, json.dumps(rec))

    @staticmethod
    def _scrypt(pin: str, salt: str) -> str:
        return hashlib.scrypt(pin.encode("utf-8", "surrogatepass"), salt=bytes.fromhex(salt), dklen=32, **SCRYPT).hex()

    def has_pin(self) -> bool:
        return self._pin() is not None

    def set_pin(self, pin: str) -> None:
        if not isinstance(pin, str) or not PIN_MIN <= len(pin) <= PIN_MAX:
            raise OwnerError(SHORT_PIN)
        salt = secrets.token_hex(16)
        with self._pin_lock:
            self._put({"salt": salt, "hash": self._scrypt(pin, salt), "fails": 0, "until": 0})
            with self._lock:
                self._open.clear()

    def unlock(self, sid: str, pin: str) -> str:
        """PIN від чинного сеансу власника (це перевіряє той, хто кличе). Повертає ключ відкриття."""
        with self._pin_lock:
            rec, now = self._pin(), self._now()
            if rec is None:
                raise OwnerError(NO_PIN)
            left = float(rec.get("until") or 0) - now
            if left > PAUSE_MAX:                  # годинник перевели назад: відлік починаємо від нового часу, а не від того, що вже не настане
                left = PAUSE_MAX
                self._put({**rec, "until": now + left})
            if left > 0:
                raise OwnerError("Забагато хибних спроб. Зачекайте перед наступною.", int(left) + 1)
            fails = int(rec.get("fails") or 0) + 1
            self._put({**rec, "fails": fails, "until": now + pause_after(fails)})      # спершу запис: вимкнення посеред перевірки не дарує спроби
            if not (isinstance(pin, str) and len(pin) <= PIN_MAX and hmac.compare_digest(self._scrypt(pin, rec["salt"]), rec["hash"])):
                raise OwnerError(BAD_PIN, pause_after(fails))
            self._put({**rec, "fails": 0, "until": 0})
            key = secrets.token_urlsafe(32)
            with self._lock:
                self._open[sid] = (_sha(key), self._now())
            return key

    def opened(self, sid: str, key: str, use: bool = True) -> bool:
        """Чи права цього сеансу зараз відкрито; кожна зміна (use) подовжує."""
        with self._lock:
            got, now = self._open.get(sid), self._now()
            if got is None or not key or not hmac.compare_digest(got[0], _sha(key)):
                return False
            if not 0 <= now - got[1] <= OPEN_SEC:
                del self._open[sid]
                return False
            if use:
                self._open[sid] = (got[0], now)
            return True

    def close(self, sid: str) -> None:
        with self._lock:
            self._open.pop(sid, None)

    # ---- консоль ----
    def invite(self, pin: str | None = None, reset: bool = False, window: bool = False) -> str:
        """Нове посилання (секрет із нього); попереднє більше не діє. reset — відкликати всіх власників, PIN задати новий.
        window — для вікна на цьому ж комп'ютері (AH-322): доступу з мережі не вмикає, приймається лише звідси й без цифр.
        Цифри доводять, що посилання відкрив той, хто сидить у консолі; тут його ніхто не бачить і не переносить: від root
        воно йде каналом просто у вікно, яке щойно назвало пароль адміністратора."""
        self.web.verify_first()
        if pin is not None:
            self.set_pin(pin)
        elif reset or not self.has_pin():
            raise OwnerError(NO_PIN)
        with self._lock:
            if reset:
                for s in self.web.owners():
                    try:
                        self.web.revoke(s["id"])
                    except KeyError:              # сховище щойно відповіло, і сеанс зник разом з усім неперевіреним
                        pass
            if not self.web.enabled and not window:
                self.web.configure(enabled=True)
            secret = secrets.token_urlsafe(24)
            self._invite = {"hash": _sha(secret), "until": self._now() + LINK_TTL, "claim": None, "window": window}
            return secret

    def mine(self, secret: str) -> bool:
        """Чи чинне посилання — те саме: інша консоль могла видати своє."""
        with self._lock:
            inv = self._live()
            return inv is not None and hmac.compare_digest(inv["hash"], _sha(secret))

    def cancel(self, secret: str) -> None:
        """Консоль закрили: посилання, про яке вже нікому відповісти, не діє. Сказане вже лишається: сторінка має його почути."""
        with self._lock:
            if self.mine(secret) and (self._invite["claim"] or {}).get("state") not in ("yes", "no", "in"):
                self._invite = None

    @staticmethod
    def minutes() -> int:
        return LINK_TTL // 60

    def asked(self) -> dict:
        """Що показати в консолі: state — wait (ніхто ще не відкрив), claim (хтось просить), in (увійшов), gone (строк минув)."""
        with self._lock:
            inv = self._live()
            if inv is None:
                return {"state": "gone"}
            c = inv["claim"]
            if c is None:
                return {"state": "wait", "left": int(inv["until"] - self._now())}
            return {"state": {"ask": "claim"}.get(c["state"], c["state"]), **{k: c[k] for k in ("name", "ip", "agent")}}

    def answer(self, digits: str) -> str:
        """Цифри з екрана браузера: yes — ті самі, again — ні, але можна ще раз, no — відмовлено (порожньо або спроби вичерпано)."""
        with self._lock:
            inv = self._live()
            if inv is None or inv["claim"] is None or inv["claim"]["state"] != "ask":
                raise OwnerError(BAD_LINK)
            c = inv["claim"]
            good = bool(digits) and hmac.compare_digest(c["check"].encode(), str(digits).encode("utf-8", "replace"))
            c["tries"] += 1
            if digits and not good and c["tries"] < DIGIT_TRIES:
                return "again"
            c["state"] = "yes" if good else "no"
            inv["until"] = self._now() + TICKET_TTL      # стільки сторінка має, щоб забрати відповідь
            return c["state"]

    def _live(self) -> dict | None:
        if self._invite is not None and self._now() > self._invite["until"]:
            self._invite = None
        return self._invite

    # ---- браузер ----
    def claim(self, secret: str, name: str, ip: str, agent: str) -> dict:
        """Браузер приніс секрет із посилання. Повертає квиток, із яким сторінка чекає відповіді, і цифри для звірки."""
        with self._lock:
            inv = self._live()
            if inv is None or not hmac.compare_digest(inv["hash"], _sha(str(secret))) or (inv["window"] and not is_loopback(ip)):
                if not 0 <= self._now() - self._told < 60:      # хто шле навмання, не має витіснити з журналу решту
                    self._told = self._now()
                    self.log.warning("вхід власника: посилання не підходить (%s)", ip)
                raise OwnerError(BAD_LINK)
            if inv["claim"] is not None:
                self.log.warning("вхід власника: посилання відкрили вдруге (%s)", ip)
                raise OwnerError(USED_LINK)
            ticket = secrets.token_urlsafe(24)
            shown = lambda s: " ".join("".join(ch if ch.isprintable() else " " for ch in str(s or "")).split())      # noqa: E731 — це піде в термінал root
            inv["claim"] = {"state": "ask", "ticket": _sha(ticket), "tries": 0, "check": f"{secrets.randbelow(10 ** 4):04d}", "ip": ip,
                            "name": shown(name)[:40] or "Браузер", "agent": shown(agent)[:200]}
            if inv["window"]:
                inv["claim"].update(state="yes", check="")
                inv["until"] = self._now() + TICKET_TTL
            return {"ticket": ticket, "check": inv["claim"]["check"]}

    def take(self, ticket: str, key: str, instead: str | None = None) -> tuple[str, dict] | None:
        """Сторінка питає, що відповіли: None — ще чекаємо; (ключ для cookie, сеанс) — увійшла. key — друга половина ключа,
        instead — сеанс, під яким цей браузер уже ходив: новий заступає саме його."""
        with self._lock:
            inv = self._live()
            c = inv["claim"] if inv else None
            if c is None or not hmac.compare_digest(c["ticket"], _sha(str(ticket))) or c["state"] == "in":
                raise OwnerError(BAD_LINK)
            if c["state"] == "ask":
                return None
            if c["state"] == "no":
                self._invite = None
                raise OwnerError(SAID_NO)
            got = self.web.admit_owner(c["name"], c["ip"], c["agent"], key, instead)
            c["state"] = "in"
            return got
