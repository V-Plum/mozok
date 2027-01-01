"""The key to the password store (core/aihome_cc/vault_file.py): made once, shown once, readable by root alone."""
import base64
import getpass
import os
import pathlib
import secrets

from layout import CORE, ETC, run
import talk
from words import WINDOW, Fail, ask, say, t

KEY = ETC / "vault.key"
MIN = 32                             # as in vault_file.py
OPEN = """
from aihome_cc import paths, vault_file as v
try:
    v.FileVault(paths.STATE / "vault.bin", v.read_key(v.key_file())).get_password("-", "-")
except v.VaultError:
    raise SystemExit(3)
"""


def _new(key: str) -> pathlib.Path:
    """Next to its place, not in it yet."""
    ETC.mkdir(mode=0o755, exist_ok=True)
    tmp = KEY.with_name(".vault.key")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(fd, "w", encoding="ascii") as f:
        f.write(key + "\n")
        f.flush()
        os.fsync(f.fileno())
    return tmp


def _opens(key: pathlib.Path, place: pathlib.Path) -> bool:
    """Does this key open the passwords that are here? Tried as the core would: under its user, by its own code."""
    r = run("systemd-run", "--wait", "--pipe", "--quiet", "--collect", "-p", "User=mozok", "-p", "StateDirectory=mozok", "-p", "StateDirectoryMode=0700",
               "-p", f"LoadCredential=vault-key:{key}", "-p", f"WorkingDirectory={place / 'core'}", "-E", f"MOZOK_DATA={CORE}",
               str(place / "python/bin/python3"), "-B", "-X", "utf8", "-c", OPEN, ok=True)
    if r.returncode not in (0, 3):   # not about the key at all: asking for it again would never end
        KEY.with_name(".vault.key").unlink(missing_ok=True)
        raise Fail(t("Не вдалося перевірити ключ паролів: ", "The key to the passwords could not be tried: ") + (r.stderr or r.stdout).strip()[-600:])
    return r.returncode == 0


def ensure(place: pathlib.Path, tty: bool) -> None:
    """place: the release, already where it will stay."""
    made, kept = os.path.lexists(CORE / "vault.made"), os.path.lexists(CORE / "state/vault.bin")
    if made and not kept:
        raise Fail(t(f"Файл паролів Mozok зник: {CORE}/state/vault.bin. Поверніть його з копії. Щоб почати з порожнього, видаліть {CORE}/vault.made.",
                     f"Mozok's password file is gone: {CORE}/state/vault.bin. Bring it back from a backup. To start with an empty one, delete {CORE}/vault.made."))
    if os.path.lexists(KEY) and (not kept or _opens(KEY, place)):
        return
    if kept:                         # a new key would not open what is there
        return _old(place, tty)
    raw = base64.b32encode(secrets.token_bytes(32)).decode().rstrip("=")
    key = " ".join(raw[i:i + 4] for i in range(0, len(raw), 4))
    os.replace(_new(key), KEY)
    if WINDOW:
        talk.tell(key=key)
    elif tty:                        # without a terminal it would stay in somebody's log
        say()
        say(t("Ключ відновлення паролів Mozok. Збережіть його не на цьому сервері: без нього паролі з копії не відкрити.",
              "The recovery key for Mozok's passwords. Keep it somewhere else: without it the passwords in a backup cannot be opened."))
        say()
        say("  " + key)
        say()
        say(t(f"Тут він лежить у {KEY}, читає його лише root.", f"On this server it is in {KEY}, for root alone."))
        ask(t("Збережено? Натисніть Enter. ", "Saved? Press Enter. "))
    else:
        say(t(f"Ключ відновлення паролів — у {KEY}. Збережіть його копію не на цьому сервері.", f"The recovery key for the passwords is in {KEY}. Keep a copy somewhere else."))


def _old(place: pathlib.Path, tty: bool) -> None:
    say(t("Тут уже є файл паролів Mozok, а ключа, який його відкриває, немає.", "There is a Mozok password file here already, but no key that opens it."))
    if not tty and not WINDOW:
        raise Fail(t("Запустіть установник у терміналі й введіть ключ відновлення.", "Run the installer in a terminal and enter the recovery key."))
    wrong = False
    while True:                      # Ctrl+C ends it; nothing has been put in place
        key = talk.key(wrong) if WINDOW else getpass.getpass(t("Ключ відновлення: ", "Recovery key: "))
        if key is None:
            raise Fail(t("Ключ відновлення не введено.", "The recovery key was not entered."))
        key, wrong = key.strip(), True
        if len("".join(key.split())) >= MIN and key.isascii():
            tmp = _new(key)
            if _opens(tmp, place):
                if os.path.lexists(KEY):
                    os.replace(KEY, KEY.with_name("vault.key.old"))
                os.replace(tmp, KEY)
                return
            tmp.unlink()
        if not WINDOW:
            say(t("Цей ключ не відкриває паролів. Спробуйте ще раз (Ctrl+C — скасувати).", "This key does not open the passwords. Try again (Ctrl+C to cancel)."))
