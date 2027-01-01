"""Файл профілю (AH-218): зашифрований цілком, ключ — з пароля. Без пароля не видно нічого, крім того, що це профіль Mozok."""
from __future__ import annotations
import hashlib
import json
import os

MAGIC = b"MOZOK-PROFILE-1\n"                 # він же каже, як саме виведено ключ: параметри з файла не беруться
SALT, NONCE = 16, 12
MIN_PASSWORD = 10
WRONG = "Пароль не підходить або файл пошкоджено."
NOT_OURS = "Це не файл профілю Mozok."
NEWER = "Цей профіль зробила новіша версія Mozok. Спершу оновіть Mozok тут."


class ProfileError(Exception):
    """Текст для людини."""


# ---- файл ----
def _key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=1 << 17, r=8, p=1, maxmem=256 << 20, dklen=32)


def lock(data: dict, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ProfileError("Пароль закороткий: щонайменше 10 символів. У файлі — ключі від вашого дому.")
    salt, nonce = os.urandom(SALT), os.urandom(NONCE)
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return MAGIC + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, body, MAGIC)


def unlock(blob: bytes, password: str) -> dict:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(MAGIC):
        raise ProfileError(NEWER if blob.startswith(b"MOZOK-PROFILE-") else NOT_OURS)
    head = len(MAGIC)
    salt, nonce, body = blob[head:head + SALT], blob[head + SALT:head + SALT + NONCE], blob[head + SALT + NONCE:]
    try:
        data = json.loads(AESGCM(_key(str(password), salt)).decrypt(nonce, body, MAGIC))
    except (InvalidTag, ValueError, RecursionError):
        raise ProfileError(WRONG) from None
    if not isinstance(data, dict):
        raise ProfileError(WRONG)
    return data
