"""Печатка файлів стану (AH-269).

Список захищеного від агентів, перелік увімкнених плагінів, сеанси під'єднаних пристроїв, налаштування доступу з мережі
й сталі дозволи агентів (AH-287) — звичайні файли в теці стану. Вартовий файлів не пускає
туди агентів, запущених із Mozok, але будь-яка інша програма користувача могла б їх тихо переписати чи стерти.
Тому поруч із вмістом лежить його відбиток, порахований із секретом зі сховища паролів Windows, а в самому сховищі —
останній відбиток кожного файла. Звідси висновки під час читання:

  * відбиток у файлі збігається з порахованим і з тим, що в сховищі, — файл той, що його востаннє записав Mozok;
  * у сховищі про цей файл нічого немає — він ще з версії без печатки: його приймають і запечатують (один раз);
  * у сховищі відбиток є, а у файлі його немає, він чужий або давніший, чи файл зник — вміст змінено не через Mozok
    (давніша запечатана копія, наприклад із бекапу, теж сюди: печатка знає лише останній запис).

Запис у сховищі один на теку даних (у назві — відбиток її шляху): друга установка чи тестова тека мають свої печатки.
Бекенд сховища заданий явно (Windows Credential Manager): бібліотека keyring інакше бере його зі змінної оточення чи
файла налаштувань у профілі користувача, і один рядок там вимкнув би печатку без жодного сліду.

Ключ підпису власника (AH-253) сюди не годиться: він живе лише в пам'яті й новий на кожен запуск, а печатка має
пережити перезапуск.

Це планка, а не межа: програма того самого користувача Windows може прочитати секрет зі сховища й порахувати
відбиток сама, а стерши запис сховища разом із відбитком у файлі — видати файл за «ще не запечатаний» (AH-254).
Але «дописати рядок у файл» чи «підкласти стару копію» вже не досить, а прийняття незапечатаного файла лишає рядок
у журналі. Якщо сховище паролів недоступне від самого старту, печатки немає зовсім і файли читаються, як раніше, —
про це видно у вікні; щойно воно відповість, прочитане звіряють (file_seal.py, AH-332). Якщо ж воно працювало й зникло посеред роботи, запис файла відкладається: файл без печатки
наступний старт прийняв би за підміну.
"""
from __future__ import annotations
import hashlib
import hmac
import json
import secrets
import sys
import threading

from . import paths

SERVICE = "Mozok"
OK, NEW, BAD, OFF = "ok", "new", "bad", "off"


class SealDown(OSError):
    """Сховище паролів щойно працювало, а тепер ні: писати файл без печатки не можна."""


def _keyring():
    """Сховище паролів Windows напряму, без вибору бекенда з оточення чи файла налаштувань."""
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring
        return WinVaultKeyring()
    import keyring
    return keyring.get_keyring()


class Seal:
    def __init__(self, log=None, keyring_fn=_keyring, service: str = SERVICE, home=None):
        self.log, self._kr, self._service = log, keyring_fn, service
        self._user = "seal:" + hashlib.sha256(str(home or paths.DATA).lower().encode("utf-8")).hexdigest()[:16]
        self._lock = threading.RLock()
        self._alive = False                        # сховище хоч раз відповіло за цей запуск
        self._warned = False

    # ---- запис сховища: {"key": секрет, "macs": {назва файла: останній відбиток}} ----
    def _read(self) -> dict | None:
        """Запис цієї теки даних або None, якщо його ще немає. Помилки сховища летять далі."""
        raw = self._kr().get_password(self._service, self._user)
        self._alive = True
        if not raw:
            return None
        try:
            rec = json.loads(raw)
        except ValueError:
            rec = None
        if not (isinstance(rec, dict) and isinstance(rec.get("key"), str) and len(rec["key"]) >= 32 and isinstance(rec.get("macs"), dict)):
            return {"key": "", "macs": {"*": "?"}}           # запис зіпсовано: усе запечатане вважаємо зміненим
        return rec

    def _store(self, rec: dict) -> None:
        text = json.dumps(rec, sort_keys=True)
        kr = self._kr()
        kr.set_password(self._service, self._user, text)
        if kr.get_password(self._service, self._user) != text:      # сховище, яке мовчки нічого не зберігає, — не сховище
            raise RuntimeError("the password store did not keep the value")

    @staticmethod
    def _mac(key: str, name: str, payload: bytes) -> str:
        return hmac.new(key.encode("utf-8"), name.encode("utf-8") + b"\n" + payload, hashlib.sha256).hexdigest()

    def _known(self, rec: dict | None, name: str) -> str | None:
        if rec is None:
            return None
        return rec["macs"].get(name) or rec["macs"].get("*")       # "*" — позначка зіпсованого запису: діє на ще не запечатані заново

    def state(self, name: str, payload: bytes, got) -> str:
        """Що каже печатка про прочитаний файл: OK, NEW (ще не запечатували), BAD (змінено не через Mozok), OFF."""
        with self._lock:
            try:
                rec = self._read()
            except Exception as e:               # noqa: BLE001 — сховище паролів недоступне: працюємо без печатки
                self._warn(e)
                return OFF
            last = self._known(rec, name)
            if last is None:
                return NEW
            if not isinstance(got, str) or not rec["key"]:
                return BAD
            want = self._mac(rec["key"], name, payload)
            same = hmac.compare_digest(got.encode("utf-8"), want.encode("utf-8")) and hmac.compare_digest(got.encode("utf-8"), str(last).encode("utf-8"))
            return OK if same else BAD

    def check(self, name: str, payload: bytes) -> str:
        """Те саме для файла, що не носить відбитка в собі (його вигляд має лишатись зрозумілим старішому ядру):
        звіряється лише з останнім відбитком у сховищі."""
        with self._lock:
            try:
                rec = self._read()
            except Exception as e:               # noqa: BLE001
                self._warn(e)
                return OFF
            last = self._known(rec, name)
            if last is None:
                return NEW
            if not rec["key"]:
                return BAD
            return OK if hmac.compare_digest(self._mac(rec["key"], name, payload).encode("utf-8"), str(last).encode("utf-8")) else BAD

    @property
    def alive(self) -> bool:
        """Сховище хоч раз відповіло за цей запуск."""
        return self._alive

    def missing(self, name: str) -> bool | None:
        """Файла немає, а він був запечатаний: його стерли не через Mozok. None — сховище мовчить: спитати згодом."""
        with self._lock:
            try:
                return self._known(self._read(), name) is not None
            except Exception as e:               # noqa: BLE001
                self._warn(e)
                return None

    def stamp(self, name: str, payload: bytes) -> str | None:
        """Відбиток для запису у файл; він же запам'ятовується в сховищі як останній.

        None — сховища немає від самого старту: пишемо без печатки. SealDown — воно щойно працювало: писати не можна.
        Відбиток кладеться в сховище ДО файла: якщо файл потім не запишеться, наступний старт побачить «змінено» й
        спитає власника — це краще, ніж файл із печаткою, якої сховище не знає."""
        with self._lock:
            fresh = False
            try:
                rec = self._read()
                fresh = rec is None                # печатки в цій теці ще не було: втрачати нічого
                if rec is None:
                    rec = {"key": secrets.token_hex(32), "macs": {}}
                elif not rec["key"]:               # запис зіпсовано: новий секрет, а решта файлів лишається «зміненими»,
                    rec = {"key": secrets.token_hex(32), "macs": {"*": "?"}}      # доки кожен не запечатають окремо
                mac = self._mac(rec["key"], name, payload)
                if rec["macs"].get(name) != mac:
                    rec["macs"][name] = mac
                    self._store(rec)
                return mac
            except Exception as e:               # noqa: BLE001
                if self._alive and not fresh:
                    raise SealDown("Сховище паролів Windows зараз не відповідає: зміну не збережено. Спробуйте ще раз.") from None
                self._warn(e)
                return None

    def sign(self, name: str, payloads: list[bytes], make: bool = True) -> list[str] | None:
        """Підписи для записів, які носять їх у собі й ніколи не міняються (роль розмови, AH-326): у сховищі їх не запам'ятовуємо.
        None — сховище мовчить; [] — секрету в ньому немає (make=True — завести)."""
        with self._lock:
            try:
                rec = self._read()
                if not (rec and rec["key"]):
                    if not make:
                        return []
                    rec = {"key": secrets.token_hex(32), "macs": {} if rec is None else {"*": "?"}}
                    self._store(rec)
                return [self._mac(rec["key"], name, x) for x in payloads]
            except Exception as e:               # noqa: BLE001
                self._warn(e)
                return None

    def vault(self):
        """Те саме сховище паролів — для ключів, які треба прибрати."""
        return self._kr()

    def macs(self) -> dict[str, str]:
        """Останні відбитки зі сховища — щоб повернути їх разом із файлами (profile.py). Сховище мовчить — OSError."""
        with self._lock:
            try:
                return dict((self._read() or {"macs": {}})["macs"])
            except Exception as e:               # noqa: BLE001
                raise SealDown(type(e).__name__) from None

    def put_macs(self, macs: dict[str, str | None]) -> None:
        """Повернути відбитки названих файлів; None — файла ще не запечатували. Лише те, що дав macs()."""
        with self._lock:
            try:
                rec = self._read()
                if rec is None:
                    return
                new = {**{k: v for k, v in rec["macs"].items() if k not in macs}, **{k: v for k, v in macs.items() if v}}
                if new != rec["macs"]:
                    self._store({**rec, "macs": new})
            except Exception as e:               # noqa: BLE001
                raise SealDown(type(e).__name__) from None

    def _warn(self, e: Exception) -> None:
        if self.log is not None and not self._warned:
            self._warned = True
            self.log.warning("печатка файлів стану: сховище паролів Windows недоступне (%s) — файли читаються без перевірки", type(e).__name__)
