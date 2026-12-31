"""Підпис власника (AH-253).

Токен API лежить у файлі, який читає будь-яка програма користувача, зокрема агент. Тому все, що змінює стан,
приймається лише з підписом: оболонка Mozok створює ключ у пам'яті, передає його ядру через оточення процесу
(ядро одразу його звідти прибирає) і підписує ним кожен запит свого вікна. Сам ключ мережею не йде ніколи —
навіть тому, хто зайняв порт ядра замість нього, дістається лише підпис одного конкретного запиту.

Підпис покриває: час, одноразове число, адресата («core» — ядро, «host» — хост терміналів), мітку запуску
адресата (нова на кожен його старт), метод, адресу з параметрами й відбиток тіла. Перехоплений підпис не годиться
ні для іншого запиту, ні для того самого вдруге, ні після перезапуску, ні для іншого адресата. Вікно застосунку
підписує лише для ядра (так вирішує оболонка, не сторінка); для хоста підписує тільки саме ядро.

Без ключа. У Windows ядро, запущене без оболонки (розробка), приймає зміни за самим токеном. У Linux вікна з ключем немає
зовсім: власник — браузер на мережевому порту (AH-317), тож тут зміни не приймаються ні від кого (`closed`).

Це планка проти «прочитав файл — викликав API», а не межа між користувачами: програма того самого користувача,
яка читає пам'ять процесу чи підміняє код ядра, її обходить (AH-254).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time

HEADER = "x-mozok-sign"
WINDOW = 60.0            # на скільки секунд годинник підпису може розійтися з нашим (той самий комп'ютер)


def _mac(key: str, ts: str, nonce: str, aud: str, boot: str, method: str, target: str, body_sha: str) -> str:
    msg = "\n".join((ts, nonce, aud, boot, method.upper(), target, body_sha)).encode("utf-8")
    return hmac.new(key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _clean(*fields: str) -> bool:
    """Поля йдуть у підпис через новий рядок: поле з керівним символом зсунуло б межі між ними."""
    return all(f.isascii() and f.isprintable() for f in fields)


def sign(key: str, aud: str, boot: str, method: str, target: str, body: bytes = b"") -> str:
    """Підпис запиту: «час.число.підпис». Без ключа або з негодящими полями — порожній рядок."""
    if not key or not _clean(aud, boot, method, target):
        return ""
    ts, nonce = str(int(time.time())), secrets.token_hex(12)
    return f"{ts}.{nonce}.{_mac(key, ts, nonce, aud, boot, method, target, hashlib.sha256(body).hexdigest())}"


def closed(key: str) -> bool:
    """Ключа немає й не буде: відмовляти в усіх змінах. `MOZOK_OWNER=none` — без перевірки: лише для розробки."""
    return not key and os.name != "nt" and os.environ.get("MOZOK_OWNER") != "none"


class Verifier:
    """Перевіряє підписи одним ключем. Без ключа пропускає все (розробка) або, коли shut, не пропускає нічого."""

    def __init__(self, key: str, aud: str, shut: bool = False):
        self.key = key
        self.shut = shut and not key
        self.aud = aud
        self.boot = secrets.token_hex(16)
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def plausible(self, stamp: str | None) -> bool:
        """Чи схоже це на свіжий підпис. Запит зовсім без підпису відсіюється ще до читання тіла; від навмисно
        великого тіла це не захист (вигляд підпису підробити легко) — його тут і не обіцяємо."""
        if not self.key:
            return not self.shut
        parts = (stamp or "").split(".")
        return (len(parts) == 3 and parts[0].isascii() and parts[0].isdigit() and len(parts[0]) < 12
                and 0 < len(parts[1]) <= 64 and len(parts[2]) == 64 and _clean(*parts)
                and abs(time.time() - int(parts[0])) <= WINDOW)

    def check(self, stamp: str | None, method: str, target: str, body: bytes = b"") -> bool:
        if not self.key:
            return not self.shut
        if not self.plausible(stamp) or not _clean(method, target):
            return False
        ts, nonce, got = (stamp or "").split(".")
        now = time.time()
        want = _mac(self.key, ts, nonce, self.aud, self.boot, method, target, hashlib.sha256(body).hexdigest())
        if not hmac.compare_digest(got.encode("utf-8"), want.encode("utf-8")):
            return False
        with self._lock:                       # число запам'ятовуємо лише за справжнім підписом: чужий сміттям пам'ять не заб'є
            for old in [n for n, t in self._seen.items() if now - t > 2 * WINDOW]:
                del self._seen[old]
            if nonce in self._seen:
                return False
            self._seen[nonce] = now
        return True


def target_of(scope) -> str:
    """Адреса запиту так, як її надіслав клієнт: шлях (незмінений) і параметри."""
    raw = scope.get("raw_path")
    path = raw.decode("latin-1") if raw else scope.get("path", "")
    path = path.split("?", 1)[0]
    query = scope.get("query_string", b"").decode("latin-1")
    return path + ("?" + query if query else "")
