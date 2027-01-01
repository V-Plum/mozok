"""Ізоляція тестів: код — із цього репозиторію, дані — в одноразовій теці. Імпортувати ПЕРШИМ.

MOZOK_DATA задається безумовно: у терміналі агента ця змінна вже вказує на справжні дані Mozok.
"""
import atexit
import os
import pathlib
import shutil
import sys
import tempfile

CORE = pathlib.Path(__file__).resolve().parents[1]
DATA = pathlib.Path(tempfile.mkdtemp(prefix="mozok-test-"))
(DATA / "state").mkdir()
(DATA / "state" / "api_token").write_text("t" * 43, encoding="ascii")
os.environ["MOZOK_DATA"] = str(DATA)
os.environ["MOZOK_HOUSE"] = ""
os.environ["MOZOK_OWNER"] = "none"         # ...і змін без ключа власника не приймає (test_owner_shut.py)
os.environ["MOZOK_VAULT"] = "keyring"      # у Linux ядро без ключа від systemd не стартує; тут systemd немає (test_vault_file.py)
for k in ("HA_URL", "HA_TOKEN", "AIHOME_HA_CREDENTIALS"):
    os.environ.pop(k, None)
sys.path.insert(0, str(CORE))


def local(path: str) -> str:
    """Шлях Windows — таким, яким він був би на цій системі: D:\\Copy → /D/Copy."""
    return path if os.name == "nt" else "/" + path.replace("\\", "/").replace(":", "").strip("/")


class _Vault:
    """Сховище паролів у пам'яті: справжнє сховище власника тестам недосяжне, навіть якщо тест забув передати своє."""
    _d: dict = {}

    def get_password(self, s, a): return self._d.get((s, a))
    def set_password(self, s, a, v): self._d[(s, a)] = v
    def delete_password(self, s, a): del self._d[(s, a)]


try:
    import keyring
    keyring.set_keyring = lambda *_: None
    keyring.get_keyring = _Vault
    keyring.get_password, keyring.set_password, keyring.delete_password = _Vault().get_password, _Vault().set_password, _Vault().delete_password
    if sys.platform == "win32":
        import keyring.backends.Windows
        keyring.backends.Windows.WinVaultKeyring = _Vault
except ImportError:
    pass


def _free_ports():
    """AH-355. Закрите з'єднання Windows тримає ще дві хвилини разом із портом, а портів на весь комп'ютер 16 тисяч. Повний прогін
    відкриває тисячі з'єднань сам із собою (кожен цикл asyncio — теж), тож кілька прогонів поспіль забирали всі, і падало що завгодно.
    Тут з'єднання закривається одразу (RST): відповідь HTTP на ту мить прочитано, а пара сокетів asyncio нікому більше не потрібна.

    Чого через це на Windows не видно: клієнт здався за часом, а сервер запит усе ж прочитав і виконав. Такий тест пишіть на голих
    сокетах. І підставний сервер після `wfile.write` хай нічого не записує: клієнт міг уже закритись, тоді той рядок не виконається."""
    import http.client
    import socket
    import struct
    at_once = struct.pack("hh", 1, 0)
    pair, connect = socket.socketpair, http.client.HTTPConnection.connect

    def socketpair(*a, **k):
        both = pair(*a, **k)
        for s in both:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, at_once)
        return both

    def connected(self):
        connect(self)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, at_once)
    socket.socketpair, http.client.HTTPConnection.connect = socketpair, connected


if sys.platform == "win32":
    _free_ports()
atexit.register(lambda: shutil.rmtree(DATA, ignore_errors=True))
