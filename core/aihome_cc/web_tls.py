"""Шифрування мережевого порту (AH-187, AH-258): власний сертифікат цієї установки й один порт на HTTPS та HTTP.

Модель:
  • Кожна установка має власний кореневий сертифікат (CA) і підписаний ним сертифікат сервера. Ключі обох лежать у
    сховищі паролів Windows, не у файлах: копія теки даних їх не містить. Самі сертифікати — не секрет (state/web_tls.json).
  • Клієнт Mozok запам'ятовує CA під час під'єднання й далі довіряє лише йому: сертифікат сервера можна перевипускати
    (нова адреса, строк) — клієнт цього не помітить, а підставний сервер не пройде. Перші 20 знаків відбитка CA
    видно з обох боків, щоб людина могла звірити їх під час під'єднання.
  • Браузер такого сертифіката не знає й попереджає, доки власник не додасть CA на пристрій (адреса CA_PATH). CA діє
    лише для імен цього комп'ютера й приватних адрес (name constraints) і лише для сайтів: навіть із викраденим ключем
    він не підійде для чужого сайту.
  • HTTP на тому самому порту — свідомий вибір (plain). Установка, де доступ із мережі вже користувались до цієї версії,
    лишається з ним, щоб не від'єднати пристрої; нова починає без нього: сторінку веде на https, решті відмовляє.
  • Новий CA — це «ключ сервера змінився» в усіх клієнтів, тож сам він з'являється лише тоді, коли ключа справді немає.
    Сховище мовчить — TLS не піднімається, і це видно у вікні; файл стерто — CA повертається зі сховища, де лежить його копія.
  • Сертифікатів сервера два: для з'єднань за ім'ям (без адрес) і за адресою. Програми на BoringSSL (Claude Code) не
    вміють обмежень CA для IP і відмовляють сертифікатові з адресами; за ім'ям вони працюють.
"""
from __future__ import annotations
import asyncio
import base64
import datetime as dt
import hashlib
import ipaddress
import json
import os
import pathlib
import secrets
import socket
import ssl
import tempfile
import threading
import time
from asyncio import sslproto

from . import paths
from .file_seal import REDO, Background, FileSeal, SealDown

SEAL = "web_tls"
SERVICE = "Mozok"
CA_PATH = "/mozok-ca.crt"
SUFFIXES = ("local", "lan", "home", "home.arpa", "internal", "localdomain")
PRIVATE_NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8", "fc00::/7", "fe80::/10")
CA_DAYS = 20 * 365
LEAF_DAYS = 390           # iOS не приймає понад 825 діб навіть від доданого вручну CA
RENEW_DAYS = 30
CHANGED = ("Налаштування шифрування доступу з мережі змінено не через Mozok: з'єднання без шифрування вимкнено. "
           "Дозвольте їх заново, якщо вони потрібні")
NEW_CA = "Створено новий сертифікат доступу з мережі: клієнти Mozok попросять під'єднатись заново, а доданий на пристрої старий сертифікат більше не діє"


class TlsError(Exception):
    """Помилка з текстом для людини."""


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def short(fp: str) -> str:
    """Те, що людина звіряє очима: перші 80 бітів відбитка, «A1B2 C3D4 …»."""
    s = fp[:20].upper()
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


def home_ips(ips) -> list[str]:
    """Лише адреси, які дозволяє CA: одна чужа (адаптер VPN) зробила б недійсним увесь сертифікат."""
    nets = [ipaddress.ip_network(n) for n in PRIVATE_NETS]
    return sorted({i for i in ips if any(a.version == n.version and a in n for a in [ipaddress.ip_address(i)] for n in nets)})


def own_names(host: str, fqdn: str = "") -> list[str]:
    """Імена цього комп'ютера, які приймає мережевий порт (ті самі, що й перевірка Host)."""
    h = host.strip().lower().rstrip(".")
    if not h or not h.isascii() or any(not (c.isalnum() or c in "-.") for c in h):
        return []
    out = [h, *(f"{h}.{s}" for s in SUFFIXES)]
    f = fqdn.strip().lower().rstrip(".")
    if f.startswith(h + ".") and f.isascii() and all(c.isalnum() or c in "-." for c in f) and f not in out:
        out.append(f)
    return out


def _make_ca(names: list[str], label: str, now: float):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    at = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    who = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Mozok"),
                     x509.NameAttribute(NameOID.COMMON_NAME, f"Mozok ({label or 'server'})"[:64])])
    allowed = [x509.DNSName(n) for n in names] or [x509.DNSName("mozok.invalid")]
    allowed += [x509.IPAddress(ipaddress.ip_network(n)) for n in PRIVATE_NETS]
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(at - dt.timedelta(days=1)).not_valid_after(at + dt.timedelta(days=CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.NameConstraints(permitted_subtrees=allowed, excluded_subtrees=None), critical=True)
            .sign(key, hashes.SHA256()))
    return key, cert


def _allowed(ca) -> list[str]:
    from cryptography import x509
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints).value
    return [n.value for n in nc.permitted_subtrees or [] if isinstance(n, x509.DNSName)]


def _make_leaf(ca_key, ca, key, names: list[str], ips: list[str], now: float):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    at = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    san = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    return (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mozok")])).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(at - dt.timedelta(days=1)).not_valid_after(at + dt.timedelta(days=LEAF_DAYS))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .sign(ca_key, hashes.SHA256()))


def _key_text(key) -> str:
    from cryptography.hazmat.primitives import serialization as s
    return base64.b64encode(key.private_bytes(s.Encoding.DER, s.PrivateFormat.PKCS8, s.NoEncryption())).decode()


def _key_from(text: str):
    from cryptography.hazmat.primitives.serialization import load_der_private_key
    return load_der_private_key(base64.b64decode(text), None)


def _pem(cert) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding
    return cert.public_bytes(Encoding.PEM).decode("ascii")


def _der(cert) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding
    return cert.public_bytes(Encoding.DER)


def _context(leaf, key, ca) -> ssl.SSLContext:
    """Python приймає ключ лише з файла: на мить пишемо його в тимчасовий, зашифрованим одноразовим паролем."""
    from cryptography.hazmat.primitives import serialization as s
    word = secrets.token_hex(32).encode("ascii")
    pem = key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.BestAvailableEncryption(word))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_alpn_protocols(["http/1.1"])
    fd, name = tempfile.mkstemp(prefix="mozok-tls-", suffix=".pem")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(pem + _pem(leaf).encode() + _pem(ca).encode())
        ctx.load_cert_chain(name, password=word)
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    return ctx


def _payload(d: dict) -> bytes:
    return json.dumps({k: d.get(k) for k in ("plain", "ca", "leaf", "named")}, sort_keys=True).encode("utf-8")


class Tls:
    """Сертифікати цієї установки й дозвіл на з'єднання без шифрування."""

    def __init__(self, log, used_before: bool, path: pathlib.Path | None = None, seal=None, vault=None,
                 clock=time.time, host=None, addresses=None):
        self.log, self._now, self.seal = log, clock, FileSeal(seal, SEAL)
        self._path = path or paths.STATE / "web_tls.json"
        self._vault = vault or (seal.vault if seal is not None else self._keyring)
        self._user = "tls:" + hashlib.sha256(str(paths.DATA).lower().encode("utf-8")).hexdigest()[:16]
        self._host = host or (lambda: (socket.gethostname(), self._fqdn()))
        self._ips = addresses or (lambda: [])
        self._lock = threading.RLock()
        self.context: ssl.SSLContext | None = None
        self.error = ""
        self.notes: list[tuple[str, bool, str]] = []
        self.changed = self._just = False         # _just — з'ясувалось щойно, посеред зміни: та сама зміна позначки не знімає
        self._later = Background()                # звірка для циклу подій: сам він на сховище не чекає
        self._ca = self._leaf = self._named = None
        self._sig = None                          # для яких імен і адрес випущено чинний сертифікат
        self._tried = 0.0
        data, there = self._read()
        st = self.seal.check(_payload(data))
        if st == "bad" or (st == "ok" and there and not data):
            self._unsigned()
            data = {**data, "plain": False}       # сертифікати однаково звіряються з ключами зі сховища
        # Файла ще немає: установка, де доступом із мережі вже користувались, лишається з HTTP.
        self._plain = data["plain"] if isinstance(data.get("plain"), bool) else (used_before and not self.changed)
        self._data = data
        self._was = _payload(data)                # прочитане: поки сховище не відповіло — неперевірене (AH-332)
        self._disk = self._was if st == "ok" else None

    def _unsigned(self) -> None:
        self.log.error("доступ із мережі: файл шифрування змінено не через Mozok — без шифрування не приймаємо")
        self.changed = True
        self.notes.append(("web.unsigned", False, CHANGED))

    def _verify(self, force: bool = False) -> None:
        """Сховище мовчало на старті: щойно воно відповість, звірити прочитане."""
        if force:
            self._just = False
        if not self.seal.waiting:
            return
        with self._lock:
            st = self.seal.again(force)
            if st == "bad":
                self._plain, self._data, self._just = False, {**self._data, "plain": False}, True
                self._unsigned()
            elif st == "ok" and _payload(self._data) == self._was:
                self._disk = self._was
            elif st in ("ok", REDO) or st == "new" and self._path.exists():      # переписано без печатки або ще з версії без неї
                try:
                    self._save(self._plain)
                except (OSError, TlsError) as e:
                    self.log.error("доступ із мережі: файл шифрування не запечатано (%r)", e)
                    self.seal.owe()

    @staticmethod
    def _keyring():
        from .seal import _keyring
        return _keyring()

    @staticmethod
    def _fqdn() -> str:
        try:
            return socket.getfqdn()
        except OSError:
            return ""

    def _read(self) -> tuple[dict, bool]:
        for left in (2, 1, 0):
            try:
                d = json.loads(self._path.read_text(encoding="utf-8"))
                return (d if isinstance(d, dict) else {}), True
            except FileNotFoundError:
                return {}, False
            except ValueError:
                break
            except OSError:                       # файл на мить тримає антивірус чи копіювання
                if left:
                    time.sleep(0.2)
        return {}, True

    def _save(self, plain: bool, certs: dict | None = None) -> None:
        """Печатка, потім файл — як у web_access. Не вийшло — у роботі лишається попереднє. Без certs сертифікати у файлі
        лишаються ті самі (зокрема коли сховище мовчить і в роботу їх ще не взято)."""
        data = {"plain": plain, **{k: (certs if certs is not None else self._data).get(k) for k in ("ca", "leaf", "named")}}
        try:
            mac = self.seal.stamp(_payload(data))
        except SealDown as e:
            raise TlsError(str(e)) from None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(self._path)
        except OSError:
            if mac and self._disk is not None:
                try:
                    self.seal.stamp(self._disk)
                except OSError:
                    pass
            raise
        self._disk = _payload(data) if mac else None
        self._data, self._plain = data, plain

    # ---- дозвіл на HTTP ----
    @property
    def plain(self) -> bool:
        self._later.nudge([self.seal], self._verify)      # питає цикл подій: чекати на сховище йому не можна
        return self._plain

    def set_plain(self, on: bool) -> None:
        with self._lock:
            self._verify(True)
            if not on and self.context is None:
                raise TlsError("Шифрування ще не працює: без нього вимкнути звичайні з'єднання не можна.")
            self._save(bool(on))
            self.changed = self._just

    def accept(self) -> None:
        """Власник прочитав «змінено не через Mozok»: запечатати те, що діє зараз."""
        with self._lock:
            self._verify(True)
            self._save(self._plain)
            self.changed = self._just

    # ---- сертифікати ----
    def _keys(self, fresh: bool):
        """(ключ CA, ключ сервера, чи щойно створені). Сховище мовчить — виняток: створювати новий ключ тоді не можна."""
        from cryptography.hazmat.primitives.asymmetric import ec
        kr = self._vault()
        raw = None if fresh else kr.get_password(SERVICE, self._user)
        if raw:
            try:
                rec = json.loads(raw)
                return _key_from(rec["ca"]), _key_from(rec["leaf"]), False
            except (ValueError, KeyError, TypeError):
                self.log.error("доступ із мережі: ключ сертифіката у сховищі пошкоджено — створюю новий")
        return None, ec.generate_private_key(ec.SECP256R1()), True

    def _put(self, user: str, text: str) -> None:
        kr = self._vault()
        kr.set_password(SERVICE, user, text)
        if kr.get_password(SERVICE, user) != text:
            raise RuntimeError("the password store did not keep the value")

    @property
    def _ca_user(self) -> str:
        """Копія сертифіката CA — окремим записом: разом із ключами він не вміщається в межу Windows (2560 байтів)."""
        return self._user + ":ca"

    def _ca_kept(self):
        from cryptography import x509
        raw = self._vault().get_password(SERVICE, self._ca_user)
        try:
            return x509.load_der_x509_certificate(base64.b64decode(raw)) if raw else None
        except ValueError:
            return None

    @staticmethod
    def _load(text):
        from cryptography import x509
        try:
            return x509.load_pem_x509_certificate(str(text or "").encode("ascii"))
        except ValueError:
            return None

    def ensure(self, renew: bool = False) -> bool:
        """Сертифікат чинний і знає всі нинішні адреси. Дешево, коли нічого не змінилось; викликати з потоку.
        False — TLS зараз немає (error пояснює)."""
        host, fqdn = self._host()                 # ім'я й адреси питаємо до замка: домашній DNS буває повільним
        sig = (tuple(own_names(host, fqdn)), tuple(home_ips(self._ips())))
        with self._lock:
            now = self._now()
            if self.context is not None and not renew and sig == self._sig and self._left(now) > RENEW_DAYS:
                return True
            if self.context is None and not renew and self._tried and 0 <= now - self._tried < 30:
                return False
            self._tried = now
            try:
                self._build(sig, host, now, renew)
                self.error = ""
            except Exception as e:                # noqa: BLE001 — сховище, диск, бібліотека: у вікно, а не в падіння порту
                self.log.error("доступ із мережі: сертифікат не готовий: %r", e)
                self.error = str(e) if isinstance(e, TlsError) else "Не вдалося підготувати сертифікат: сховище паролів або диск не відповідає."
                if renew:
                    raise TlsError(self.error) from None
            return self.context is not None

    def _left(self, now: float) -> float:
        ends = [c.not_valid_after_utc.timestamp() for c in (self._leaf, self._named) if c is not None]
        return (min(ends) - now) / 86400 if ends else 0.0

    def _leaf_ok(self, leaf, key, ca, want: set, now: float) -> bool:
        from cryptography import x509
        if leaf is None:
            return False
        try:
            san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            have = {*san.get_values_for_type(x509.DNSName), *(str(i) for i in san.get_values_for_type(x509.IPAddress))}
            leaf.verify_directly_issued_by(ca)
            return (leaf.public_key() == key.public_key() and want <= have and leaf.not_valid_before_utc.timestamp() <= now
                    and leaf.not_valid_after_utc.timestamp() >= now + RENEW_DAYS * 86400)
        except Exception:                         # noqa: BLE001 — будь-що незвичне в сертифікаті: випускаємо новий
            return False

    def _build(self, sig, host: str, now: float, renew: bool) -> None:
        names, ips = sig
        self._verify(True)                        # нижче сертифікати пишуться у файл разом із дозволом на HTTP
        ca_key, key, made = self._keys(renew)
        old = [self._load(self._data.get("ca"))]
        had = old[0] is not None or self._ca is not None
        if not made:
            old.append(self._ca_kept())
            fits = [c for c in old if c is not None and c.public_key() == ca_key.public_key()
                    and c.not_valid_after_utc.timestamp() >= now + LEAF_DAYS * 86400]
            made = not fits                       # від ключа не лишилось сертифіката ні у файлі, ні у сховищі, або він добігає кінця
            ca = fits[0] if fits else None
        before = None
        if made:
            kr = self._vault()
            before = [(u, kr.get_password(SERVICE, u)) for u in (self._ca_user, self._user)]
            ca_key, ca = _make_ca(names, host, now)
        known = _allowed(ca)
        names = [n for n in names if n in known]
        leaf, named = (None, None) if made else (self._load(self._data.get(k)) for k in ("leaf", "named"))
        if not self._leaf_ok(leaf, key, ca, {*names, *ips}, now):
            leaf = _make_leaf(ca_key, ca, key, names, ips, now)
        if not names:
            named = None
        elif not self._leaf_ok(named, key, ca, set(names), now):
            named = _make_leaf(ca_key, ca, key, names, [], now)
        ctx = _context(leaf, key, ca)
        if named is not None:
            by_name = _context(named, key, ca)

            def choose(conn, asked, _ctx):        # ім'я в рукостисканні є лише тоді, коли клієнт прийшов за іменем
                if asked:
                    conn.context = by_name
            ctx.sni_callback = choose
        certs = {"ca": _pem(ca), "leaf": _pem(leaf), "named": _pem(named) if named is not None else None}
        ca_text = base64.b64encode(_der(ca)).decode("ascii")
        if made:                                  # сховище — перед файлом; файл не записався — повертаємо попереднє
            self._put(self._ca_user, ca_text)
            self._put(self._user, json.dumps({"ca": _key_text(ca_key), "leaf": _key_text(key)}))
        elif self._vault().get_password(SERVICE, self._ca_user) != ca_text:
            self._put(self._ca_user, ca_text)
        if {**certs, "plain": self._plain} != {k: self._data.get(k) for k in ("ca", "leaf", "named", "plain")}:
            try:
                self._save(self._plain, certs)
            except (OSError, TlsError):
                for user, text in before or []:
                    if text:
                        self._put(user, text)
                raise
        self._ca, self._leaf, self._named, self._sig = ca, leaf, named, sig
        self.context = ctx
        if made and had:
            self.notes.append(("web.tls", True, NEW_CA))

    def covers(self, ip: str) -> bool:
        """Чи нинішній сертифікат діє для цієї адреси. Без замка, як і describe()."""
        sig = self._sig
        return self.context is not None and bool(sig) and ip in sig[1]

    def ca_pem(self) -> str | None:
        return _pem(self._ca) if self._ca is not None else None

    def fingerprints(self) -> dict:
        """SHA-256 сертифікатів, як їх показує браузер: server — той, що бачить прийшлий за адресою, ca — кореневий."""
        def text(cert):
            return ":".join(f"{b:02X}" for b in hashlib.sha256(_der(cert)).digest()) if cert is not None else ""
        return {"server": text(self._leaf), "ca": text(self._ca)}

    def describe(self) -> dict:
        """Без замка: ensure() тримає його, доки відповідає сховище паролів, а вікно й запити чекати не мають."""
        ca, sig = self._ca, self._sig
        return {"on": self.context is not None, "plain": self._plain, "error": self.error, "changed": self.changed,
                "key": short(fingerprint(_der(ca))) if ca is not None else "",
                # комп'ютер перейменовано: за новим ім'ям сертифікат не підійде, лише за адресою
                "named": ca is None or not sig or bool(sig[0]) and sig[0][0] in _allowed(ca)}


def doorman(tls: Tls, first_byte_sec: float = 15.0, handshake_sec: float = 15.0, lets_in=lambda ip: True):
    """Клас протоколу для uvicorn: перший байт з'єднання каже, чи це TLS (0x16), чи HTTP. Далі працює звичайний
    протокол uvicorn — поверх TLS або напряму. Чи приймати HTTP, вирішує вже _LanGuard: він знає шлях і може повести
    браузер на https. lets_in(адреса) — чи приймаємо з неї взагалі: решті не відповідаємо нічим, навіть сертифікатом."""
    from uvicorn.protocols.http.h11_impl import H11Protocol

    class Doorman(asyncio.Protocol):
        def __init__(self, config, server_state, app_state, _loop=None):
            self._make = lambda: H11Protocol(config=config, server_state=server_state, app_state=app_state, _loop=_loop)
            self._loop = _loop or asyncio.get_event_loop()
            self._open = server_state.connections      # uvicorn під час зупинки кличе shutdown() кожного з'єднання
            self._transport = self._timer = None

        def connection_made(self, transport):
            self._transport = transport
            if not lets_in((transport.get_extra_info("peername") or ("",))[0]):
                transport.abort()
                return
            self._open.add(self)
            self._timer = self._loop.call_later(first_byte_sec, transport.abort)

        def connection_lost(self, exc):
            self._done()

        def eof_received(self):
            return None

        def _done(self, *_):
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._open.discard(self)

        def shutdown(self):
            self._transport.abort()
            self._open.discard(self)

        def data_received(self, data):
            if self._timer is None:              # щойно відмовлено, а байти вже були в дорозі
                return
            self._timer.cancel()
            if data[0] != 0x16:
                self._done()
                p = self._make()
                self._transport.set_protocol(p)
                p.connection_made(self._transport)
                p.data_received(data)
                return
            ctx = tls.context
            if ctx is None:
                self._transport.abort()
                return
            # Публічний loop.start_tls не вміє врахувати вже прочитані байти, тому збираємо те саме вручну.
            ready = self._loop.create_future()
            ready.add_done_callback(lambda f: (f.cancelled() or f.exception(), self._done()))
            p = sslproto.SSLProtocol(self._loop, self._make(), ctx, ready, server_side=True, ssl_handshake_timeout=handshake_sec,
                                      ssl_shutdown_timeout=3.0)      # заснулий телефон не має півхвилини тримати порт, що закривається
            self._transport.set_protocol(p)
            p.connection_made(self._transport)
            view = memoryview(data)
            while view:
                room = p.get_buffer(len(view))
                n = min(len(room), len(view))
                room[:n] = view[:n]
                p.buffer_updated(n)
                view = view[n:]

    return Doorman
