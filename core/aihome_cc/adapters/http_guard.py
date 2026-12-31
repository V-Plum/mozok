"""Проміжні шари портів: чужі назви хоста й походження, заголовки сторінки, пристрої не з домашньої мережі."""
from __future__ import annotations
import hashlib
import ipaddress
import pathlib
import socket
import time

from starlette.responses import PlainTextResponse

from .. import web_tls
from ..web_access import is_private
from .http_base import _Json


def _host_ok(host: str) -> bool:
    """Host запиту — приватна адреса або ім'я цього комп'ютера (захист від DNS rebinding)."""
    h = host.strip().lower()
    if h.startswith("["):
        h = h[1:].split("]")[0]
    elif h.count(":") == 1:
        h = h.rsplit(":", 1)[0]
    if is_private(h):
        return True
    return _own_name(h)


def _own_name(h: str) -> bool:
    """Ім'я цього комп'ютера — точне, з місцевим суфіксом або з суфіксом, який комп'ютерові дала сама мережа.
    «мій-пк.чужий.сайт» теж починається з імені, тож довільний хвіст не годиться (DNS rebinding)."""
    me = socket.gethostname().lower()
    if not h or not me:
        return False
    if h == me or any(h == f"{me}.{s}" for s in LOCAL_SUFFIXES):
        return True
    try:
        fqdn = socket.getfqdn().lower().rstrip(".")
    except OSError:
        return False
    return fqdn.startswith(me + ".") and h == fqdn


LOCAL_SUFFIXES = web_tls.SUFFIXES


def _host_name(host: str) -> str:
    h = host.strip().lower()
    if h.startswith("["):
        return h[1:].split("]")[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def _loopback(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_loopback or bool(getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped.is_loopback)


def local_host_ok(host: str, client: str) -> bool:
    """Основний порт: Host — цей комп'ютер за петлевою адресою (захист від DNS rebinding: чужий сайт у
    браузері власника може навести своє ім'я на 127.0.0.1, але Host тоді буде його іменем).

    Якщо власник сам відкрив основний порт у мережу (http.host), для непетлевих клієнтів діє правило мережевого порту."""
    h = _host_name(host)
    if h in ("127.0.0.1", "localhost", "::1"):
        return True
    if _loopback(client):
        return False
    return is_private(h) or _own_name(h)


def page_csp(index: pathlib.Path, host: str = "") -> str:
    """Політика вмісту для сторінки, яку ядро роздає пристроям мережі (AH-259) — другий рубіж після екранування:
    сторінка показує текст агентів і назви з Home Assistant та роутера. Код — лише свій (вбудований скрипт
    запуску дозволено за його відбитком), з'єднання — лише зі своїм сервером, жодних рамок, форм і чужих джерел.
    Стилі в атрибутах лишаються дозволені: ними користуються сам інтерфейс і термінал."""
    import base64
    import re
    try:
        html = index.read_text(encoding="utf-8")
    except (OSError, ValueError):
        html = ""
    inline = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I)
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'" for s in inline)
    # 'self' для ws:// розуміють не всі браузери (старіший Safari) — канал подій називаємо явно.
    sockets = f" ws://{host} wss://{host}" if host and re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", host) else ""
    return "; ".join((
        "default-src 'self'",
        "script-src 'self'" + (" " + hashes if hashes else ""),
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "font-src 'self'",
        "connect-src 'self' ipc: http://ipc.localhost" + sockets,      # ipc — вікно клієнта Mozok, що показує цю сторінку
        "worker-src 'self'",      # static/sw.js: сповіщення на телефон (AH-210)
        "object-src 'none'", "base-uri 'self'", "form-action 'none'", "frame-src 'none'", "frame-ancestors 'none'",
    ))


class _PageHeaders:
    """Політика вмісту для всього, що віддає мережевий порт (решту заголовків безпеки ставить _LanGuard)."""

    def __init__(self, app, index: pathlib.Path):
        self.app, self.index = app, index
        self._made: dict[str, tuple[tuple, str]] = {}

    def _csp(self, host: str) -> str:
        try:
            st = self.index.stat()
            stamp, age = (st.st_mtime_ns, st.st_size), time.time() - st.st_mtime
        except OSError:
            stamp, age = (0, 0), 0.0
        got = self._made.get(host)
        if got is None or got[0] != stamp:
            got = (stamp, page_csp(self.index, host))
            # Сторінку оновили — відбиток скрипта інший. Щойно записаний файл не запам'ятовуємо: збірка могла
            # ще не дописати його, а час зміни на диску грубий — недописаний відбиток лишився б назавжди.
            if age > 3:
                if len(self._made) > 32:
                    self._made.clear()
                self._made[host] = got
        return got[1]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        host = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"host"), "")

        async def out(message):
            if message["type"] == "http.response.start":
                message = dict(message, headers=list(message.get("headers", [])) + [
                    (b"content-security-policy", self._csp(host).encode("latin-1"))])
            await send(message)
        await self.app(scope, receive, out)


class _LocalGuard:
    """Основний порт: запит із невідомим Host не доходить до жодного шляху, зокрема тих, що без токена."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        host = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"host"), "")
        if local_host_ok(host, (scope.get("client") or ("", 0))[0]):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
            return
        return await PlainTextResponse("403: невідома адреса сервера", status_code=403)(scope, receive, send)


class _LanGuard:
    """Мережевий порт: лише приватні адреси, свій Host, запити зі свого ж походження; без шифрування — лише якщо
    власник це дозволив (AH-187). Знайомство й сам сертифікат доступні завжди: у них немає нічого секретного."""
    OPEN = ("/api/v1/web/hello", web_tls.CA_PATH)

    def __init__(self, app, plain_ok=lambda: True):
        self.app, self.plain_ok = app, plain_ok

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers", [])}
        client = (scope.get("client") or ("", 0))[0]
        host = headers.get("host", "")
        origin = headers.get("origin")
        secure = scope.get("scheme") in ("https", "wss")
        bad = None
        if not is_private(client):
            bad = "лише з домашньої мережі"
        elif not _host_ok(host):
            bad = "невідома адреса сервера"
        elif origin is not None and (scope["type"] == "websocket" or scope.get("method") not in ("GET", "HEAD")) \
                and origin.lower() != ("https://" if secure else "http://") + host.lower():
            bad = "чуже походження запиту"
        elif not secure and scope.get("path") not in self.OPEN and not self.plain_ok():
            if scope["type"] == "http" and scope.get("method") in ("GET", "HEAD") and "text/html" in headers.get("accept", ""):
                to = f"https://{host}" + scope.get("raw_path", b"/").decode("latin-1")
                if scope.get("query_string"):
                    to += "?" + scope["query_string"].decode("latin-1")
                # 307: вибір можна змінити, браузер не має його запам'ятати
                return await PlainTextResponse("", status_code=307, headers={"location": to, "cache-control": "no-store"})(scope, receive, send)
            bad = "лише зашифроване з'єднання: https://" + host
            if scope["type"] == "http":      # відкрита сторінка за цим кодом переходить на https сама
                return await _Json({"error": bad, "code": "tls_only"}, status_code=403)(scope, receive, send)
        if bad:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 4403})
                return
            return await PlainTextResponse("403: " + bad, status_code=403)(scope, receive, send)

        async def send_wrapped(msg):
            if msg["type"] == "http.response.start":
                have = {k.lower() for k, _ in msg.setdefault("headers", [])}
                msg["headers"].extend(h for h in (
                    (b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    # повну політику сторінки ставить _PageHeaders (AH-259); це — найменше, коли сторінок немає
                    (b"content-security-policy", b"frame-ancestors 'none'; base-uri 'self'; form-action 'self'"),
                ) if h[0] not in have)
            await send(msg)
        await self.app(scope, receive, send_wrapped)
