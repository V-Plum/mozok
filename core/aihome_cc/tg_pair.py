"""Під'єднати бота Telegram без ручного пошуку номерів чатів (AH-183).

Людина вставляє токен від @BotFather, Mozok показує одноразовий код, людина пише код боту (або в канал, де бот — адміністратор).
Хто написав код, той і власник; де написано — туди й сповіщення. Токен живе в пам'яті ядра, доки його не збережено
в сховищі облікових даних Windows; ні інтерфейс, ні агент його назад не отримують.
"""
from __future__ import annotations
import secrets
import threading
import time

from .telegram import _TOKEN_RE, TelegramError, TelegramSettings

TTL = 15 * 60


def same_bot(a: str | None, b: str | None) -> bool:
    """Той самий бот — за номером до двокрапки: після перевипуску токена секрет інший, а слухач однаково один."""
    return bool(a and b) and a.strip().split(":")[0] == b.strip().split(":")[0]


class Pairing:
    def __init__(self, api=TelegramSettings._api, now=time.time):
        self._api, self._now = api, now
        self._lock = threading.Lock()
        self._cur: dict | None = None

    def begin(self, token: str, private: bool) -> dict:
        """private — код має прийти особистим повідомленням (для помічника); інакше підійде й канал."""
        token = (token or "").strip()
        if not _TOKEN_RE.match(token):
            raise TelegramError("Це не схоже на токен бота. Він має вигляд 123456789:AA… — його дає @BotFather.")
        me = self._api(token, "getMe").get("result") or {}
        # Телеграм віддає щонайбільше сто найдавніших оновлень: за чужими повідомленнями коду було б не видно. Починаємо з останнього.
        last = self._api(token, "getUpdates", {"timeout": 0, "offset": -1, "allowed_updates": '["message","channel_post"]'}).get("result") or []
        with self._lock:
            self._cur = {"offset": int(last[-1].get("update_id") or 0) + 1 if last else 0, "token": token, "bot": "@" + (me.get("username") or "bot"), "code": f"{secrets.randbelow(10**6):06d}",
                         "private": private, "until": self._now() + TTL, "since": self._now() - 60, "chat": None}
        return self.public()

    @property
    def offset(self) -> int:
        return (self._cur or {}).get("offset", 0)

    def public(self) -> dict | None:
        with self._lock:
            if self._cur is not None and self._now() > self._cur["until"]:      # і знайдений код не чекає вічно: з ним у пам'яті токен
                self._cur = None
            c = self._cur
        if c is None:
            return None
        return {"bot": c["bot"], "code": c["code"], "private": c["private"], "found": c["chat"] and c["chat"]["title"], "who": c["chat"] and c["chat"]["who"]}

    def poll(self) -> dict:
        with self._lock:
            c = self._cur
        if c is None or self._now() > c["until"]:
            self._cur = None
            raise TelegramError("Час на код минув. Почніть спочатку.")
        if c["chat"] is None:
            res = self._api(c["token"], "getUpdates", {"timeout": 0, "offset": c["offset"], "allowed_updates": '["message","channel_post"]'}).get("result") or []
            for u in res:
                c["offset"] = int(u.get("update_id") or 0) + 1
                m = u.get("message") or u.get("channel_post") or {}
                chat = m.get("chat") or {}
                if (m.get("text") or "").strip() != c["code"] or (m.get("date") or 0) < c["since"]:
                    continue
                if c["private"] and chat.get("type") != "private":
                    continue
                title = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x) or str(chat["id"])
                # Ім'я кожен вигадує сам; @ім'я чи номер підробити не можна.
                c["chat"] = {"id": str(chat["id"]), "type": chat.get("type"), "title": title,
                             "who": f"{title} ({'@' + chat['username'] if chat.get('username') else 'id ' + str(chat['id'])})"}
                break
        return self.public()

    def take(self) -> dict:
        """Забрати результат для збереження. Одноразово."""
        with self._lock:
            c = self._cur
            if c is None or c["chat"] is None or self._now() > c["until"]:
                raise TelegramError("Код ще не прийшов.")
            self._cur = None
            return c

    def holds(self, token: str | None) -> bool:
        """Чи чекаємо код саме від цього бота: іншого слухача тоді бути не має."""
        with self._lock:
            return self._cur is not None and self._now() <= self._cur["until"] and same_bot(self._cur["token"], token)

    def cancel(self) -> None:
        self._cur = None
