"""Сховище паролів у Linux: один зашифрований файл, ключ до якого systemd дає лише ядру (AH-315, AH-317).

У Windows паролі тримає сам Windows (Credential Manager). На сервері без вікна такого немає, а GNOME Keyring без пароля
людини не відкривається. Тому — файл `state/vault.bin` під AES-256-GCM. Ключ лежить поза текою даних, у
`/etc/mozok/vault.key` (читає лише root); systemd під час старту служби кладе його в теку `$CREDENTIALS_DIRECTORY`
(`LoadCredential=`), яку бачить тільки ця служба. Звідси:

  * копія теки даних паролів не відкриває; ключ відновлення власник зберігає окремо;
  * після знеструмлення дім стартує без людини;
  * агенти під своїм користувачем не читають ні файла, ні ключа.

Поруч із текою стану лежить позначка `vault.made`: сховище вже створювали. Є позначка, а файла немає — його втрачено.

Немає ключа, він не той, файл зіпсовано або зник — ядро не стартує й каже чому. Тихо почати порожнє сховище не можна: разом із
паролями зникли б печатки файлів стану (seal.py), і підмінений файл зійшов би за ще не запечатаний.

Не захищає від root і від програм самого користувача ядра. Файл можна підмінити його ж давнішою копією: це видно лише
там, де зберігся новіший запечатаний файл стану.
"""
from __future__ import annotations
import contextlib
import json
import os
import pathlib
import secrets
import sys
import threading

from . import paths

CREDENTIAL = "vault-key"            # ім'я в LoadCredential= юніта mozok.service
MAGIC = b"MOZOKVLT1\n"              # початок файла; він же під захистом шифру
MIN_KEY = 32                        # байтів у файлі ключа: коротший — радше помилка, ніж ключ
MAX_FILE = 16 * 2 ** 20


class VaultError(RuntimeError):
    """Сховище не відкрити; текст — для людини, без секретів."""


def key_file() -> pathlib.Path:
    folder = os.environ.get("CREDENTIALS_DIRECTORY")
    if not folder:
        raise VaultError("Немає ключа сховища паролів: Mozok запущено не службою systemd. Запустіть його так: systemctl start mozok.")
    return pathlib.Path(folder) / CREDENTIAL


def read_key(path: pathlib.Path) -> bytes:
    """Ключ шифру з файла. Пробіли й перенос рядка не важать: ключ відновлення могли ввести руками."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    try:
        raw = b"".join(path.read_bytes().split())
    except OSError as e:
        raise VaultError(f"Ключ сховища паролів не читається ({type(e).__name__}). Перевірте /etc/mozok/vault.key.") from None
    if len(raw) < MIN_KEY:
        raise VaultError("Ключ сховища паролів закороткий. Поверніть справжній ключ у /etc/mozok/vault.key.")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"mozok vault 1").derive(raw)


class FileVault:
    """Те саме, що `keyring`: get_password, set_password, delete_password. Файл читається щоразу: змінити його може й
    процес колектора, а записів у ньому кілька десятків."""

    def __init__(self, path: pathlib.Path, key: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self._path, self._aes, self._lock = path, AESGCM(key), threading.RLock()
        self._made = path.parent.parent / "vault.made"

    # ---- файл ----
    def _load(self) -> dict[str, dict[str, str]]:
        try:
            with open(self._path, "rb") as f:
                raw = f.read(MAX_FILE + 1)
        except FileNotFoundError:                 # порожнє створює лише check() і лише вперше
            raise VaultError(f"Файл паролів зник: {self._path}. Поверніть його з копії. Щоб почати з порожнього й ввести паролі заново, видаліть {self._made}.") from None
        except OSError as e:
            raise VaultError(f"Файл паролів не читається ({type(e).__name__}): {self._path}.") from None
        from cryptography.exceptions import InvalidTag
        n = len(MAGIC)
        try:
            if raw[:n] != MAGIC or len(raw) > MAX_FILE:
                raise ValueError
            data = json.loads(self._aes.decrypt(raw[n:n + 12], raw[n + 12:], MAGIC))
        except (InvalidTag, ValueError):
            raise VaultError(f"Файл паролів не відкривається: ключ від іншої установки або файл зіпсовано ({self._path}). Поверніть ключ відновлення або файл із копії.") from None
        return data

    def _save(self, data: dict) -> None:
        nonce = secrets.token_bytes(12)
        raw = MAGIC + nonce + self._aes.encrypt(nonce, json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8"), MAGIC)
        if len(raw) > MAX_FILE:
            raise VaultError("Файл паролів завеликий: зміну не збережено.")
        tmp = self._path.with_name(self._path.name + ".tmp")
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()                          # лишився від збою; права нового — лише власникові
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with open(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._path)
        if os.name != "nt":                       # щоб після знеструмлення лишилась нова назва, а не стара
            d = os.open(self._path.parent, os.O_RDONLY)
            try:
                os.fsync(d)
            finally:
                os.close(d)

    @contextlib.contextmanager
    def _alone(self):
        """Прочитати, змінити й записати має хтось один — серед потоків і серед процесів."""
        with self._lock:
            if os.name == "nt":
                yield
                return
            import fcntl
            with open(self._path.with_name(self._path.name + ".lock"), "a") as f:
                fcntl.flock(f, fcntl.LOCK_EX)     # знімається разом із закриттям файла, навіть після збою
                yield

    # ---- як keyring ----
    def get_password(self, service: str, username: str) -> str | None:
        return self._load().get(service, {}).get(username)

    def set_password(self, service: str, username: str, password: str) -> None:
        if not isinstance(password, str):
            raise TypeError("password must be a string")
        with self._alone():
            data = self._load()
            if data.get(service, {}).get(username) != password:
                data.setdefault(service, {})[username] = password
                self._save(data)

    def delete_password(self, service: str, username: str) -> None:
        from keyring.errors import PasswordDeleteError
        with self._alone():
            data = self._load()
            if username not in data.get(service, {}):
                raise PasswordDeleteError("not found")
            del data[service][username]
            if not data[service]:
                del data[service]
            self._save(data)

    def check(self) -> None:
        """Чи відкривається. На найпершому старті створюємо порожнє: файл, що не пишеться, має бути видно одразу."""
        with self._alone():
            if not os.path.lexists(self._path) and not self._made.exists():
                self._save({})
            self._load()
            if not self._made.exists():           # після файла: збій між ними не має видати нове сховище за втрачене
                self._made.write_text("The Mozok password store has been created. See state/vault.bin.\n", encoding="ascii")


def install() -> None:
    """Дати бібліотеці keyring це сховище — на початку кожного процесу ядра, якому потрібні паролі. У Windows нічого не
    робить. VaultError — без сховища працювати не можна. `MOZOK_VAULT=keyring` — сховище системи: лише для розробки."""
    if sys.platform == "win32" or os.environ.get("MOZOK_VAULT") == "keyring":
        return
    try:
        vault = FileVault(paths.STATE / "vault.bin", read_key(key_file()))
        vault.check()
    except OSError as e:
        raise VaultError(f"Файл паролів не записується ({type(e).__name__}): {paths.STATE / 'vault.bin'}.") from None
    import keyring
    from keyring.backend import KeyringBackend

    class MozokVault(KeyringBackend):
        priority = 1

        def get_password(self, service, username):          # саме методи: keyring обгортає set_password і передає self
            return vault.get_password(service, username)

        def set_password(self, service, username, password):
            vault.set_password(service, username, password)

        def delete_password(self, service, username):
            vault.delete_password(service, username)

    keyring.set_keyring(MozokVault())             # задане явно: ані оточення, ані файл налаштувань keyring його не змінять
