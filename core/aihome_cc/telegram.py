"""Налаштування Telegram для сповіщень (API v1, сторінка «Налаштування» застосунку).

Де що лежить:
  • токен бота — у системному сховищі секретів (Windows Credential Manager, через keyring);
    у файли, логи, журнал і відповіді API він не потрапляє — назовні йде лише «…хвіст» із 4 знаків;
  • чат і маршрут — state/telegram.json (не секрет).

Поки в застосунку нічого не задано, діє СТАРЕ джерело — watchdog\\config.json (source="legacy"),
і поведінка сповіщень не міняється.

Маршрут:
  ha     — як було: через Home Assistant (script.health_notify), напряму лише коли HA лежить;
  direct — усе одразу в чат Telegram, без Home Assistant.
"""
from __future__ import annotations
import json
import pathlib
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import paths
from . import secrets as legacy

ROUTES = ("ha", "direct")
_SERVICE = "Mozok"
_ACCOUNT = "telegram-bot-token"
_TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,64}$")
_CHAT_RE = re.compile(r"^(-?\d{5,20}|@[A-Za-z][A-Za-z0-9_]{3,31})$")
_STATE = paths.STATE / "telegram.json"


class TelegramError(Exception):
    """Текст показується користувачеві як є; секретів не містить. code — код відповіді Telegram (409 — бота слухає хтось інший)."""

    def __init__(self, text: str = "", code: int = 0, after: int = 0):
        super().__init__(text)
        self.code, self.after = code, after     # after — скільки секунд Telegram просить почекати (429)


def _keyring():
    import keyring  # лінивий імпорт: ядро працює й без пакета (тоді лише старе джерело)
    return keyring


class TelegramSettings:
    def __init__(self, path: pathlib.Path = _STATE, service: str = _SERVICE, use_legacy: bool = True):
        self._path = path
        self._service = service
        self._use_legacy = use_legacy
        self._lock = threading.Lock()
        self._conf = self._load()

    # ---- сховище ----
    def _load(self) -> dict:
        try:
            d = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        return {"chat_id": d.get("chat_id") or None,
                "route": d.get("route") if d.get("route") in ROUTES else "ha",
                "bot": d.get("bot") or None}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._conf, ensure_ascii=False), encoding="utf-8")

    def _app_token(self) -> str | None:
        try:
            return _keyring().get_password(self._service, _ACCOUNT) or None
        except Exception:
            return None

    def creds(self) -> tuple[str | None, str | None, str]:
        """(токен, чат, джерело): app — задано в застосунку, legacy — старий конфіг, none — немає."""
        token = self._app_token()
        if token and self._conf["chat_id"]:
            return token, self._conf["chat_id"], "app"
        if self._use_legacy:
            lt, lc = legacy.telegram()
            if lt and lc:
                return lt, lc, "legacy"
        return None, None, "none"

    @property
    def route(self) -> str:
        return self._conf["route"]

    def describe(self) -> dict:
        """Стан для інтерфейсу — без секрету."""
        token, chat, source = self.creds()
        return {"configured": source != "none", "source": source,
                "token_hint": ("…" + token[-4:]) if token else "",
                "chat_id": chat or "", "route": self.route,
                "bot": self._conf["bot"] if source == "app" else None,
                "secure_store": self._store_ok()}

    def _store_ok(self) -> bool:
        try:
            _keyring().get_keyring()
            return True
        except Exception:
            return False

    # ---- зміни ----
    def save(self, token: str | None = None, chat_id: str | None = None, route: str | None = None) -> dict:
        with self._lock:
            if route is not None:
                if route not in ROUTES:
                    raise TelegramError("Невідомий маршрут.")
            if chat_id is not None:
                chat_id = str(chat_id).strip()
                if not _CHAT_RE.match(chat_id):
                    raise TelegramError("Чат — це число (наприклад -1001234567890) або @назва каналу.")
            if token is not None:
                token = token.strip()
                if not _TOKEN_RE.match(token):
                    raise TelegramError("Це не схоже на токен бота. Він має вигляд 123456789:AA… — його дає @BotFather.")
                if not (chat_id or self._conf["chat_id"]):
                    raise TelegramError("Разом із токеном вкажіть чат.")
                bot = self.check_token(token)        # TelegramError, якщо Telegram його не прийняв
                try:
                    _keyring().set_password(self._service, _ACCOUNT, token)
                except Exception:
                    raise TelegramError("Не вдалося зберегти токен у сховищі облікових даних Windows.")
                self._conf["bot"] = bot
            elif chat_id is not None and not self._app_token():
                raise TelegramError("Щоб змінити чат, вкажіть і токен бота: старий токен лежить у файлі вартового, "
                                    "а нові налаштування зберігаються окремо.")
            if chat_id is not None:
                self._conf["chat_id"] = chat_id
            if route is not None:
                self._conf["route"] = route
            self._save()
        return self.describe()

    def clear(self) -> dict:
        """Прибрати задане в застосунку; сповіщення повертаються на старе джерело."""
        with self._lock:
            try:
                _keyring().delete_password(self._service, _ACCOUNT)
            except Exception:
                pass
            self._conf.update(chat_id=None, bot=None)
            self._save()
        return self.describe()

    # ---- Telegram ----
    @staticmethod
    def _api(token: str, method: str, params: dict | None = None, timeout: int = 20) -> dict:
        data = urllib.parse.urlencode(params).encode() if params else None
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=data)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read().decode("utf-8"))
                desc, after = body.get("description", ""), int((body.get("parameters") or {}).get("retry_after") or 0)
            except Exception:
                desc, after = "", 0
            if e.code in (401, 404):
                raise TelegramError("Telegram не прийняв токен бота.", e.code)
            raise TelegramError(f"Telegram відповів помилкою {e.code}" + (f": {desc}" if desc else "."), e.code, after)
        except Exception as e:      # мережа; текст помилки без адреси (в адресі токен)
            raise TelegramError(f"Немає зв'язку з Telegram ({type(e).__name__}).")

    def check_token(self, token: str) -> str:
        """Питає в Telegram, чий це токен. Повідомлень не шле. Повертає @ім'я бота."""
        me = self._api(token, "getMe").get("result") or {}
        return "@" + (me.get("username") or "bot")

    def send(self, text: str) -> None:
        token, chat, source = self.creds()
        if source == "none":
            raise TelegramError("Telegram не налаштовано.")
        self._api(token, "sendMessage", {"chat_id": chat, "text": text})
