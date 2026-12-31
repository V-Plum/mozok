"""Печатка файлів стану (AH-269).

Список захищеного від агентів і перелік увімкнених плагінів — звичайні файли в теці стану. Вартовий файлів не пускає
туди агентів, запущених із Mozok, але будь-яка інша програма користувача могла б їх тихо переписати чи стерти.
Тому поруч із вмістом лежить його відбиток, порахований із секретом зі сховища паролів Windows, а в самому сховищі —
позначка «цей файл уже запечатано». Звідси три висновки під час читання:

  * відбиток збігається — файл той, що його записав Mozok;
  * позначки немає — файл ще з версії без печатки: його приймають і запечатують (один раз);
  * позначка є, а відбитка немає, він чужий або файл зник — вміст змінено не через Mozok.

Ключ підпису власника (AH-253) сюди не годиться: він живе лише в пам'яті й новий на кожен запуск, а печатка має
пережити перезапуск.

Це планка, а не межа: програма того самого користувача Windows може прочитати секрет зі сховища й порахувати
відбиток сама (AH-254). Але «дописати рядок у файл» уже не досить. Якщо сховище паролів недоступне, печатки немає
зовсім і файли читаються, як раніше, — про це видно у вікні.
"""
from __future__ import annotations
import hashlib
import hmac
import secrets

SERVICE = "Mozok"
USER = "state-seal"
OK, NEW, BAD, OFF = "ok", "new", "bad", "off"


def _keyring():
    import keyring
    return keyring


class Seal:
    def __init__(self, log=None, keyring_fn=_keyring, service: str = SERVICE):
        self.log, self._kr, self._service = log, keyring_fn, service
        self._key: str | None = None

    def _get(self, user: str) -> str | None:
        return self._kr().get_password(self._service, user)

    def _secret(self, create: bool) -> str | None:
        """Секрет печатки. None — його ще немає (і створювати не просили). Помилки сховища летять далі."""
        if self._key:
            return self._key
        key = self._get(USER)
        if not key and create:
            key = secrets.token_hex(32)
            self._kr().set_password(self._service, USER, key)
        self._key = key or None
        return self._key

    def _mac(self, key: str, name: str, payload: bytes) -> str:
        return hmac.new(key.encode("utf-8"), name.encode("utf-8") + b"\n" + payload, hashlib.sha256).hexdigest()

    def state(self, name: str, payload: bytes, got) -> str:
        """Що каже печатка про прочитаний файл: OK, NEW (ще не запечатували), BAD (змінено не через Mozok), OFF."""
        try:
            marked = self._get("sealed:" + name) == "1"
            key = self._secret(False)
        except Exception as e:                   # noqa: BLE001 — сховище паролів недоступне: працюємо без печатки
            self._warn(e)
            return OFF
        if not marked:
            return NEW
        if not key or not isinstance(got, str):
            return BAD
        return OK if hmac.compare_digest(got.encode("utf-8"), self._mac(key, name, payload).encode("utf-8")) else BAD

    def missing(self, name: str) -> bool:
        """Файла немає, а він був запечатаний: його стерли не через Mozok."""
        try:
            return self._get("sealed:" + name) == "1"
        except Exception as e:                   # noqa: BLE001
            self._warn(e)
            return False

    def stamp(self, name: str, payload: bytes) -> str | None:
        """Відбиток для запису у файл. None — сховище недоступне, пишемо без печатки."""
        try:
            return self._mac(self._secret(True), name, payload)
        except Exception as e:                   # noqa: BLE001
            self._warn(e)
            return None

    def mark(self, name: str) -> None:
        """Позначка «файл запечатано» — після того, як файл із відбитком справді ліг на диск."""
        try:
            if self._get("sealed:" + name) != "1":
                self._kr().set_password(self._service, "sealed:" + name, "1")
        except Exception as e:                   # noqa: BLE001
            self._warn(e)

    def _warn(self, e: Exception) -> None:
        if self.log is not None and not getattr(self, "_warned", False):
            self._warned = True
            self.log.warning("печатка файлів стану: сховище паролів Windows недоступне (%s) — файли читаються без перевірки", type(e).__name__)
