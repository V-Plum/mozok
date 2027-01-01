"""The key to the password store (core/aihome_cc/vault_file.py): made once, shown once, readable by root alone."""
import base64
import getpass
import os
import secrets

from layout import CORE, ETC
from words import Fail, ask, say, t

KEY = ETC / "vault.key"
MIN = 32                             # as in vault_file.py


def _write(key: str) -> None:
    ETC.mkdir(mode=0o755, exist_ok=True)
    tmp = KEY.with_name(".vault.key")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(fd, "w", encoding="ascii") as f:
        f.write(key + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, KEY)


def ensure(tty: bool) -> None:
    if os.path.lexists(KEY):
        return
    if any(os.path.lexists(p) for p in (CORE / "vault.made", CORE / "state/vault.bin")):      # a new key would not open what is there
        say(t("Тут уже є файл паролів Mozok, а ключа до нього немає.", "There is a Mozok password file here already, but not the key to it."))
        if not tty:
            raise Fail(t("Запустіть установник у терміналі й введіть ключ відновлення.", "Run the installer in a terminal and enter the recovery key."))
        key = getpass.getpass(t("Ключ відновлення: ", "Recovery key: ")).strip()
        if len("".join(key.split())) < MIN or not key.isascii():
            raise Fail(t("Це не ключ відновлення Mozok.", "This is not a Mozok recovery key."))
        return _write(key)
    raw = base64.b32encode(secrets.token_bytes(32)).decode().rstrip("=")
    key = " ".join(raw[i:i + 4] for i in range(0, len(raw), 4))
    _write(key)
    if tty:                          # without a terminal it would stay in somebody's log
        say()
        say(t("Ключ відновлення паролів Mozok. Збережіть його не на цьому сервері: без нього паролі з копії не відкрити.",
              "The recovery key for Mozok's passwords. Keep it somewhere else: without it the passwords in a backup cannot be opened."))
        say()
        say("  " + key)
        say()
        ask(t("Збережено? Натисніть Enter. ", "Saved? Press Enter. "))
    else:
        say(t(f"Ключ відновлення паролів — у {KEY}. Збережіть його копію не на цьому сервері.", f"The recovery key for the passwords is in {KEY}. Keep a copy somewhere else."))
