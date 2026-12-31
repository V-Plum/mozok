"""HTTP-адаптер ядра (Starlette + uvicorn у циклі ядра).

Основний порт слухає ЛИШЕ 127.0.0.1. Другий, мережевий (AH-163), вимкнено типово: він роздає
інтерфейс і той самий API v1 пристроям домашньої мережі — за сеансом пристрою (cookie), а не за
токеном оболонки; правила — у web_access.py і нижче, у _LanGuard та v1().

Два шари:
  • v0, лише читання — /status /telemetry /behavior… з токеном агентів або оболонки (AH-255); без токена
    відповідає тільки /health. Ним користується MCP-проксі (mcp_server.py); лишається для сумісності.
  • v1, з токеном (заголовок `Authorization: Bearer …` або `?token=` для WebSocket) —
    для застосунку: стан, дії, журнал, Mute і живий канал подій.

Токен — випадковий, у state/api_token; оболонка застосунку читає його з диска. Так сторінка
в чужому браузері на цьому ж ПК не може керувати ядром, навіть знаючи порт.

Файл токена читає будь-яка програма користувача, зокрема агент. Тому зміни (усе, крім читання) приймаються лише
з підписом власника (AH-253, owner.py): ключ оболонка створює в пам'яті, ядро отримує через оточення свого процесу,
а вікно підписує ним кожен запит; сам ключ мережею не йде й на диску його немає. Це закриває шлях «прочитав
токен — схвалив власний запит». Не закриває програму того самого користувача, яка читає пам'ять процесу чи
підміняє код ядра, — тут межею може бути лише окремий користувач Windows для агентів (AH-254).
"""
from __future__ import annotations
import asyncio
import math
import time
import hashlib
import hmac
import ipaddress
import json
import pathlib
import secrets
import socket
import threading

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnect

from .. import OWNER_KEY, home as home_mod, owner as owner_mod, paths
from ..home import link
from .. import agent_log, agent_memory, agent_roles, chat_text, chats as chats_mod, discovery, i18n
from .. import state as state_mod
from ..actions import ORIGIN, ActionError
from ..agent_gateway import ASKED_IN
from ..facade import ServiceFacade
from .. import ha_link, web_push, web_tls
from ..web_access import WebAccessError, is_private

TOKEN_FILE = paths.STATE / "api_token"
# Походження сторінки застосунку (Tauri на Windows / macOS+Linux) і сервера розробки.
ORIGINS = ["http://tauri.localhost", "tauri://localhost", "http://127.0.0.1:1420",
           "http://localhost:1420"]
PUSH_SEC = 2.0
PING_SEC = 10.0      # мовчати довше не можна: сторінка вважає тихе з'єднання мертвим
COOKIE = "mozok_session"
COOKIE_TLS = "__Host-mozok_session"      # ключ, виданий шифрованим каналом: браузер не віддасть його без шифрування (AH-187)
COOKIE_AGE = 90 * 86400
VIEW_ONLY = "Цей пристрій під'єднано лише для перегляду. Дозволити дії можна у вікні застосунку на самому комп'ютері."
LOCAL_ONLY = "Це доступно лише у вікні застосунку на самому комп'ютері."
AGENTS_OFF = "Агентів у цьому Mozok вимкнено (agents.enabled у налаштуваннях ядра)."
# Без агентів (agents.enabled: false): усе, що запускає Claude Code, хост терміналів чи читає їхні налаштування.
AGENT_WRITES = ("/api/v1/agents", "/api/v1/chats", "/api/v1/memory", "/api/v1/errands", "/api/v1/mentions", "/api/v1/updates/review", "/api/v1/voice/turn")
AGENT_ALL = ("/api/v1/mcp",)
AGENT_SETUP = ("assistant_plugin", "terminal", "host_start", "chat")     # кроки майстра, що запускають агента чи пишуть у його налаштування


def agent_path(path: str, method: str) -> bool:
    """Чи цей запит без агентів неможливий: зміни в розділах агентів і будь-який запит до їхніх серверів MCP."""
    under = lambda roots: any(path == r or path.startswith(r + "/") for r in roots)   # noqa: E731
    return under(AGENT_ALL) or (method not in ("GET", "HEAD") and under(AGENT_WRITES))
NO_AGENTS = "Цей пристрій не має права на розмови й термінал агентів. Дати його можна у вікні застосунку на самому комп'ютері."
class _FromChat:
    """Шлюз для розмови Mozok: той самий, але знає, з якої розмови виклик (журнал і підсумок дій, AH-238), а виклики
    доручення позначає як «без власника поруч» (AH-244)."""
    ASKED = ASKED_IN                       # спільний зі схваленням із Telegram (AH-170)

    def __init__(self, gateway, chat: str, errand: bool = False, role: str = ""):
        self._g, self._chat, self._errand, self.role = gateway, chat, errand, role      # role читає mcp_http.handle для списку інструментів

    def __getattr__(self, name):
        return getattr(self._g, name)

    def call(self, tool, args, actor):
        token = ORIGIN.set({"chat": self._chat})
        try:
            out = self._g.call(tool, args, actor, **({"errand": True} if self._errand else {}), **({"role": self.role} if self.role else {}))
        finally:
            ORIGIN.reset(token)
        if isinstance(out, dict) and out.get("status") == "approval_required" and out.get("approval_id"):
            self.ASKED.setdefault(out["approval_id"], self._chat)
            while len(self.ASKED) > 200:
                self.ASKED.pop(next(iter(self.ASKED)))
        return out


FULL_ONLY = "Для цього потрібен повний рівень пристрою. Дати його можна у вікні застосунку на самому комп'ютері."
# Рядки журналу з назвами розмов, доручень і сесій агентів: пристрій без повного рівня їх не бачить (AH-257).
AGENT_ROWS = ("failed.agent_send", "chats.", "memory.", "errand.", "errands.", "agents.", "updates.review")
LEVEL_TEXT = {"view": "лише перегляд", "act": "перегляд і дії", "full": "повний контроль, з розмовами й терміналом агентів"}
DISK_FAILED = "Зміну не вдалося записати. Спробуйте ще раз."
OWNER_ONLY = "Зміни приймаються лише з вікна Mozok: токена з файлу для цього не досить."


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


def _num(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def load_token() -> str:
    try:
        tok = TOKEN_FILE.read_text(encoding="ascii").strip()
        if len(tok) >= 32:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(32)
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(tok, encoding="ascii")
    return tok


class _Json(JSONResponse):
    raw = None

    def __init__(self, content, *a, **k):
        self.raw = content
        super().__init__(content, *a, **k)

    def render(self, content) -> bytes:
        return json.dumps(content, ensure_ascii=False).encode("utf-8")


OPEN_READ_DAYS = 7          # скільки старі споживачі ще читають стан без токена після оновлення ядра (AH-255)
_OPEN_READ_FILE = paths.STATE / "open_read_until"


def open_read_until(path: pathlib.Path | None = None, now=time.time) -> float:
    """Перехідний період маршрутів читання (AH-255): до якого часу запит без токена ще проходить (із попередженням).

    Відлік — від першого запуску ядра, яке вже вимагає токен; час лежить у файлі стану, тож перезапуски періоду не
    подовжують. Нова установка (жодного токена в теці стану ще немає) періоду не отримує: старих споживачів у неї
    нема. Тому викликати треба ДО створення токенів — це робить AppCore на самому початку.
    Усе незвичне у файлі (не число, нескінченність, дата далі ніж за тиждень) означає «закрито»."""
    path = path or _OPEN_READ_FILE
    cap = now() + OPEN_READ_DAYS * 86400
    try:
        v = float(path.read_text(encoding="ascii").strip())
        return v if math.isfinite(v) and v <= cap + 300 else 0.0      # 5 хв запасу на підведення годинника
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return 0.0                       # файл зіпсовано — закрито: відкривати дім через помилку читання не можна
    fresh = not any((path.parent / n).exists() for n in (TOKEN_FILE.name, "agent_token"))     # ядро тут ще не запускалось
    until = 0.0 if fresh else cap
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(round(until)), encoding="ascii")
    except OSError:
        return 0.0                       # не записалось — наступний запуск почав би відлік знову; краще закрито
    return until


def build_app(facade: ServiceFacade, token: str, lan: bool = False,
              static_dir: pathlib.Path | None = None, owner: str | None = None, open_read: float = 0.0, log=None) -> Starlette:
    """lan=False — основний застосунок (127.0.0.1, токен оболонки); lan=True — мережевий
    (сеанс пристрою з cookie, обмежені права, без v0 і без керування самим доступом).

    owner — ключ власника (AH-253). Токен лежить у файлі, який читає будь-яка програма користувача, зокрема агент;
    ключ живе лише в пам'яті оболонки й ядра. З ключем токен дає тільки читання: усе, що змінює стан (дії, схвалення
    запитів агентів, дозволи, під'єднання пристроїв), приймається лише з підписом цим ключем — тобто з вікна
    застосунку. Без ключа (ядро запущено без оболонки, для розробки) діє сам токен."""
    verifier = owner_mod.Verifier(OWNER_KEY if owner is None else owner, "core")
    web = facade.web

    def authed(conn) -> bool:
        got = conn.headers.get("authorization", "")
        got = got[7:] if got.lower().startswith("bearer ") else conn.query_params.get("token", "")
        return hmac.compare_digest(got.encode(), token.encode())

    async def owner_ok(request) -> bool:
        if not verifier.key:
            return True
        stamp = request.headers.get(owner_mod.HEADER)
        if not verifier.plausible(stamp):          # без схожого на підпис заголовка тіло в пам'ять не читаємо
            return False
        body = b"" if request.method in ("GET", "HEAD") else await request.body()   # тіло лишається й обробникові
        return verifier.check(stamp, request.method, owner_mod.target_of(request.scope), body)

    def owner_ok_ws(ws) -> bool:
        """Канал підписується в адресі (заголовків сторінка для WebSocket задати не може): лише шлях, без параметрів."""
        return verifier.check(ws.query_params.get("sign"), "GET", ws.scope.get("path", ""))

    def client_ip(conn) -> str:
        return conn.client.host if conn.client else ""

    def session_of(conn) -> dict | None:
        return web.auth(session_key(conn), client_ip(conn), is_tls(conn))

    def is_tls(conn) -> bool:
        return conn.url.scheme in ("https", "wss")

    def session_key(conn) -> str:
        """Ключ сеансу з cookie. У шифрованому каналі діє й давніший, виданий без шифрування: пристрій, що перейшов на
        https, лишається під'єднаним."""
        old = conn.cookies.get(COOKIE, "")
        new = conn.cookies.get(COOKIE_TLS, "") if is_tls(conn) else ""
        return new if new and (not old or web.auth(new) is not None) else old

    def give_key(resp, tok: str, secure: bool) -> None:
        resp.set_cookie(COOKIE_TLS if secure else COOKIE, tok, max_age=COOKIE_AGE, httponly=True, samesite="strict", path="/", secure=secure)

    def drop_key(resp) -> None:
        resp.delete_cookie(COOKIE_TLS, path="/", secure=True, httponly=True, samesite="strict")
        resp.delete_cookie(COOKIE, path="/")

    def deny(text: str, code: str):
        return _Json({"error": text, "code": code}, status_code=403)

    def lang_of(conn) -> str:
        return i18n.pick(conn.headers.get("accept-language"), conn.query_params.get("lang"))

    def level_of(r) -> str:
        """Рівень того, хто питає: для вікна на самій машині — повний."""
        return getattr(r.state, "level", "full")

    def state_for(r) -> dict:
        """Огляд для того, хто питає: пристрій без повного рівня отримує його без розмов агентів."""
        return state_mod.trim(state_mod.build(facade), level_of(r))

    def v1(handler, need: str = "read", unsigned: bool = False):
        """need: read — будь-який під'єднаний; act — пристрій із дозволом на дії;
        agents — пристрій із повним рівнем: розмови, доручення й термінал агентів (AH-257); agents-read — те саме для
        читання (чужі розмови «перегляду» не показуємо; для вікна це звичайне читання);
        local — лише вікно застосунку на самому комп'ютері. unsigned — обробник сам вирішує, коли потрібен
        підпис власника (лише перезапуск ядра)."""
        async def wrapped(request):
            if lan:
                sess = session_of(request)
                if sess is None:
                    return _Json({"error": "unauthorized"}, status_code=401)
                lang = lang_of(request)
                if need == "local":
                    return deny(i18n.tr(LOCAL_ONLY, lang), "local_only")
                if need in ("act", "agents") and not sess["can_act"]:
                    return deny(i18n.tr(VIEW_ONLY, lang), "view_only")
                if need in ("agents", "agents-read") and not sess["agents"]:
                    return deny(i18n.tr(NO_AGENTS, lang), "no_agents")
                request.state.actor = "web:" + sess["name"]
                request.state.level = sess["level"]
            else:
                if not authed(request):
                    return _Json({"error": "unauthorized"}, status_code=401)
                if ((need not in ("read", "agents-read") or request.method not in ("GET", "HEAD")) and not unsigned
                        and not await owner_ok(request)):
                    return deny(i18n.tr(OWNER_ONLY, lang_of(request)), "owner_key")
                request.state.actor = "ui"
            if not getattr(facade, "agents_on", True) and agent_path(request.url.path, request.method):
                return deny(i18n.tr(AGENTS_OFF, lang_of(request)), "agents_off")
            resp = await handler(request)
            lang = lang_of(request)
            if lang != "uk" and isinstance(resp, _Json) and resp.raw is not None:
                return _Json(i18n.localize(resp.raw, lang), status_code=resp.status_code)
            return resp
        return wrapped

    # ---- v0 (сумісність) ----
    # Стан дому й поведінка мешканців — лише з токеном (оболонки або агентів): без нього їх читала б будь-яка
    # програма на комп'ютері (AH-255). /health лишається відкритим: це лише «живий».
    warned: dict[str, float] = {}
    if not (isinstance(open_read, (int, float)) and math.isfinite(open_read) and open_read <= time.time() + OPEN_READ_DAYS * 86400 + 300):
        open_read = 0.0                                  # довший за тиждень чи не число — періоду немає

    def v0(handler):
        async def wrapped(request):
            if not (authed(request) or agent_authed(request)):
                if not (time.time() < open_read):        # саме так: усе, що не «ще триває», — відмова
                    return _Json({"error": "unauthorized", "hint": "Потрібен токен агентів (Authorization: Bearer …, файл state/agent_token)."},
                                 status_code=401)
                path = request.url.path                  # перехідний період: пропускаємо, але кажемо про це
                if time.time() - warned.get(path, 0) > 86400:      # раз на добу на маршрут
                    warned[path] = time.time()
                    text = (f"Запит {path} без токена: після {time.strftime('%d.%m.%Y', time.localtime(open_read))} такі запити "
                            "отримають відмову. Перезапустіть сесію агента, яка його надсилає (у неї старий сервер MCP).")
                    if log is not None:
                        log.warning(text)
                    journal = getattr(facade, "journal", None)
                    if journal is not None:
                        journal.add("ядро", "api.open_read", False, text)
            return await handler(request)
        return wrapped

    async def health(_r):
        return _Json({"status": "ok", "app": "mozok"})      # за «app» оболонка й друге ядро відрізняють Mozok від чужої програми на порту (AH-261)

    async def status(_r):
        return _Json(facade.status())

    async def telemetry(_r):
        return _Json(facade.telemetry())

    async def behavior(r):
        q = r.query_params
        return _Json(await run_in_threadpool(
            facade.query_behavior, q.get("dimension", "role"), _num(q.get("hours"), 24),
            _num(q.get("top"), 15), q.get("zone"), q.get("role")))

    async def behavior_summary(r):
        q = r.query_params
        return _Json(await run_in_threadpool(
            facade.behavior_summary, _num(q.get("hours"), 24), _num(q.get("top"), 10)))

    async def patterns(r):
        q = r.query_params
        return _Json(await run_in_threadpool(lambda: facade.behavior_patterns(
            hours=_num(q.get("hours"), 168), window_sec=_num(q.get("window_sec"), 120),
            min_support=_num(q.get("min_support"), 5), min_lift=float(q.get("min_lift", 2)),
            top=_num(q.get("top"), 25), zone=q.get("zone"), role=q.get("role"),
            exclude_automated=q.get("exclude_automated") in ("1", "true", "yes"))))

    async def patterns_report(r):
        q = r.query_params
        return _Json(await run_in_threadpool(lambda: facade.behavior_report(
            hours=_num(q.get("hours"), 336), window_sec=_num(q.get("window_sec"), 180),
            min_support=_num(q.get("min_support"), 8), min_lift=float(q.get("min_lift", 4)),
            top=_num(q.get("top"), 40))))

    # ---- v1 ----
    async def get_state(r):
        return _Json(state_for(r))

    async def get_actions(_r):
        return _Json({"actions": facade.actions.list()})

    async def run_action(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        aid = r.path_params["action_id"]      # під'єднаний пристрій із правом дій запускає те саме, що й вікно (AH-242)
        if not isinstance(body, dict):
            body = {}
        act = next((a for a in facade.actions.list() if a["id"] == aid), None)
        if act is not None and act.get("risk") == "dangerous":      # небезпечне — лише з назвою цілі, яку ввела людина; звіряє ядро
            target = act.get("target") or act.get("title") or aid
            if body.get("confirmed") is not True or body.get("confirm") not in (target, i18n.tr(target, lang_of(r))):
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        try:
            rec = await run_in_threadpool(
                facade.actions.run, aid, r.state.actor,
                body.get("params") or {}, body.get("confirmed") is True)
        except KeyError:
            return _Json({"error": "unknown action"}, status_code=404)
        except PermissionError as e:
            return _Json({"error": str(e), "needs_confirmation": True}, status_code=409)
        except ActionError as e:
            return _Json({"ok": False, "result": str(e)})
        return _Json(rec)

    async def get_journal(r):
        limit = min(_num(r.query_params.get("limit"), 100), 500)
        if level_of(r) == "full":
            return _Json({"entries": await run_in_threadpool(facade.journal.tail, limit)})
        rows = await run_in_threadpool(facade.journal.tail, 500)      # без рядків про розмови, доручення й сесії агентів
        def slim(e):                                                  # з якої розмови й запиту — не для цього пристрою; причину невдачі «лише перегляд» не бачить і в запитах
            p = {k: v for k, v in (e.get("params") or {}).items() if k not in ("chat", "approval")}
            if str(e.get("action", "")).startswith("failed.") and level_of(r) == "view":
                return dict(e, params={k: v for k, v in p.items() if k != "error"}, result=f"{p.get('title', '')} — {p.get('target', '')}")
            return dict(e, params=p)
        return _Json({"entries": [slim(e) for e in rows if not str(e.get("action", "")).startswith(AGENT_ROWS)][:limit]})      # tail віддає найновіше першим

    async def incidents_get(r):
        """Інциденти (AH-202): найновіші перші, з хронологією. Тексти — ті самі, що в перевірках огляду."""
        inc = getattr(facade, "incidents", None)
        rows = await run_in_threadpool(inc.list, min(_num(r.query_params.get("limit"), 10), 30)) if inc is not None else []
        return _Json({"items": i18n.localize(rows, lang_of(r)), "enabled": inc is not None})

    async def set_mute(r):
        body = await r.json()
        minutes = body.get("minutes")
        if minutes is not None and (not isinstance(minutes, (int, float)) or not 0 <= minutes <= 10080):
            return _Json({"error": "minutes: null, 0 або 1…10080"}, status_code=400)
        await run_in_threadpool(facade.set_mute, minutes)
        facade.journal.add(r.state.actor, "notifications.mute", True,
                           "Mute знято" if minutes is None else
                           "Mute до скасування" if minutes == 0 else f"Mute на {int(minutes)} хв")
        return _Json(state_mod.build(facade)["mute"])

    async def checks_get(_r):
        tel = facade.telemetry().get("watchdog") or {}
        res = tel.get("checks") or {}
        return _Json({"checks": [dict(c.public(), enabled=facade.checks.enabled(c.id), last=res.get(c.id))
                                 for c in facade.checks.all()]})

    async def check_set(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body.get("enabled"), bool):
            return _Json({"error": "enabled: true або false"}, status_code=400)
        cid = r.path_params["check_id"]
        try:
            title = facade.checks.get(cid).title
            await run_in_threadpool(facade.checks.set_enabled, cid, body["enabled"])
        except KeyError:
            return _Json({"error": "unknown check"}, status_code=404)
        facade.journal.add(r.state.actor, "checks.pause", True,
                           f"Перевірку «{title}» " + ("увімкнено" if body["enabled"] else "поставлено на паузу"))
        if body["enabled"]:
            facade.run_engine_now("watchdog")
        return _Json(state_for(r))

    async def jobs_get(_r):
        return _Json({"jobs": await run_in_threadpool(facade.jobs.list)})

    async def job_post(r):
        """{"run": true} — запустити зараз (confirmed для рівня confirm); {"paused": bool} — пауза."""
        from ..jobs import JobError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        jid = r.path_params["job_id"]
        job = next((j for j in facade.jobs.list() if j["id"] == jid), None)
        if job is None:
            return _Json({"error": "unknown job"}, status_code=404)
        try:
            if body.get("run"):
                if job["risk"] != "safe" and body.get("confirmed") is not True:
                    return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
                text = await run_in_threadpool(facade.jobs.run_now, jid)
                facade.journal.add(r.state.actor, "jobs.run", True, f"Запущено завдання «{job['title']}»")
            elif isinstance(body.get("paused"), bool):
                await run_in_threadpool(facade.jobs.set_paused, jid, body["paused"])
                text = "Завдання на паузі." if body["paused"] else "Завдання ввімкнено."
                facade.journal.add(r.state.actor, "jobs.pause", True, f"Завдання «{job['title']}» " +
                                   ("поставлено на паузу" if body["paused"] else "увімкнено"))
            elif body.get("mode") in ("native", "wintask"):      # AH-177: хто веде завдання — ядро чи Планувальник
                if lan:
                    return deny(i18n.tr(LOCAL_ONLY, lang_of(r)), "local_only")
                await run_in_threadpool(facade.jobs.set_mode, jid, body["mode"])
                text = "Завдання веде ядро Mozok." if body["mode"] == "native" else "Завдання веде Планувальник Windows."
                facade.journal.add(r.state.actor, "jobs.mode", True, f"Завдання «{job['title']}»: " +
                                   ("веде ядро Mozok" if body["mode"] == "native" else "веде Планувальник Windows"))
            else:
                return _Json({"error": "run, paused або mode"}, status_code=400)
        except JobError as e:
            return _Json({"ok": False, "result": str(e)})
        return _Json({"ok": True, "result": text, "jobs": await run_in_threadpool(facade.jobs.list)})

    # ---- AH-177: життєвий цикл під оболонкою Mozok і постійні служби ----
    async def activity_get(r):
        out = await run_in_threadpool(facade.lifecycle.activity)
        if level_of(r) != "full" and isinstance(out.get("busy"), list):      # що зайнято — видно, назви розмов і сесій — ні
            names = {"chat": "Розмова з агентом", "terminal": "Термінал агента"}
            out = dict(out, busy=[dict(b, title=names[b["kind"]]) if b.get("kind") in names else b for b in out["busy"]])
        return _Json(out)

    async def hold_set(r):
        """{"minutes": N} — пауза всього на N хвилин; 0 — зняти."""
        try:
            minutes = (await r.json()).get("minutes")
        except ValueError:
            minutes = None
        if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or not 0 <= minutes <= 1440:
            return _Json({"error": "minutes: 0…1440"}, status_code=400)
        await run_in_threadpool(facade.lifecycle.set_hold, minutes)
        facade.journal.add(r.state.actor, "core.hold", True,
                           f"Пауза всього на {int(minutes)} хв" if minutes else "Паузу всього знято")
        return _Json(await run_in_threadpool(facade.lifecycle.activity))

    async def boot_get(_r):
        """Мітка цього запуску ядра: вікно вкладає її в підпис, тож підпис, виданий комусь іншому на цьому
        порту (або до перезапуску), ядро не прийме. signed — чи підпис узагалі потрібен."""
        return _Json({"boot": verifier.boot, "signed": bool(verifier.key)})

    async def shutdown_post(r):
        """{"deliberate": bool} — ядро коректно завершується за ≤5 с. Лише оболонка на цьому комп'ютері."""
        try:
            deliberate = bool((await r.json()).get("deliberate"))
        except ValueError:
            deliberate = False
        # Перезапуск ядра приймається за самим токеном: те саме вміє будь-яка програма користувача, зупинивши
        # процес, а сесіям розробки потрібен чемний перезапуск після правок. Зупинити ядро зовсім — лише з підписом.
        window = await owner_ok(r)
        if deliberate and not window:
            return _Json({"error": i18n.tr(OWNER_ONLY, lang_of(r)), "code": "owner_key"}, status_code=403)
        facade.journal.add(r.state.actor if window else "token", "core.shutdown", True,
                           "Вихід із Mozok: ядро зупинено свідомо" if deliberate else
                           "Оболонка перезапускає ядро" if window else "Перезапуск ядра на запит із токеном із файлу, не з вікна")
        facade.lifecycle.shutdown(deliberate)
        return _Json({"ok": True})

    def _services():
        return {"services": [dict(j, enabled=j["kind"] == "service" and not j["paused"])
                             for j in facade.jobs.list() if j.get("mode") is not None and j["category"] == "service"]}

    async def services_get(_r):
        return _Json(await run_in_threadpool(_services))

    async def services_post(r):
        """{"id": …, "op": "start" | "stop" | "restart"} — для служб, які веде ядро."""
        from ..jobs import JobError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        sid, op = str(body.get("id") or ""), body.get("op")
        job = next((j for j in facade.jobs.list() if j["id"] == sid and j["kind"] == "service"), None)
        if job is None:
            return _Json({"error": "unknown service"}, status_code=404)
        if op not in ("start", "stop", "restart"):
            return _Json({"error": "op: start, stop або restart"}, status_code=400)
        try:
            if op == "restart":
                text = await run_in_threadpool(facade.jobs.run_now, sid)
            else:
                await run_in_threadpool(facade.jobs.set_paused, sid, op == "stop")
                text = "Службу зупинено." if op == "stop" else "Службу ввімкнено."
            facade.journal.add(r.state.actor, "services." + op, True, f"Служба «{job['title']}»: " +
                               {"start": "увімкнено", "stop": "зупинено", "restart": "перезапущено"}[op])
        except JobError as e:
            return _Json({"ok": False, "result": str(e)})
        return _Json(dict(await run_in_threadpool(_services), ok=True, result=text))

    async def job_log(r):
        try:
            text = await run_in_threadpool(facade.jobs.log_tail, r.path_params["job_id"],
                                           min(_num(r.query_params.get("lines"), 200), 1000))
        except KeyError:
            return _Json({"error": "unknown job"}, status_code=404)
        # Перекладаємо лише своє: заголовок запуску — в усіх, рядки — тільки в журналах копій. Вивід чужих скриптів лишається дослівно.
        lang, copies = lang_of(r), getattr(facade, "backups", None)
        ours = copies is not None and any(b["job"] == r.path_params["job_id"] for b in copies.targets)
        one = lambda x: i18n.tr_log(x, lang) if ours and not x.startswith("---") else i18n.tr_run(x, lang)
        return _Json({"log": "\n".join(map(one, text.split("\n"))) if text else text})

    async def telegram_get(_r):
        return _Json(await run_in_threadpool(facade.telegram.describe))

    async def telegram_set(r):
        from ..telegram import TelegramError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        tg = facade.telegram
        try:
            if body.get("reset"):
                out = await run_in_threadpool(tg.clear)
                facade.journal.add(r.state.actor, "notifications.telegram", True, "Налаштування Telegram із застосунку прибрано")
            else:
                token, chat, route = (body.get(k) or None for k in ("token", "chat_id", "route"))
                if not (token or chat or route):
                    return _Json({"error": "нічого міняти"}, status_code=400)
                out = await run_in_threadpool(tg.save, token, chat, route)
                what = [n for n, v in (("токен", token), ("чат", chat), ("маршрут", route)) if v]
                facade.journal.add(r.state.actor, "notifications.telegram", True, "Змінено: " + ", ".join(what))
        except TelegramError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(out)

    async def events(ws):
        """Живий канал: повний стан одразу й далі щоразу, коли він змінився."""
        if lan:      # походження й адресу вже перевірив _LanGuard
            if session_of(ws) is None:
                await ws.close(code=4401)
                return
        elif not authed(ws) or (ws.headers.get("origin") and ws.headers["origin"] not in ORIGINS):
            await ws.close(code=4401)
            return
        await ws.accept()
        lang = lang_of(ws)
        last, sent, level = None, 0.0, None
        clock = asyncio.get_running_loop().time
        try:
            while True:
                sess = session_of(ws) if lan else None
                if lan and sess is None:      # сеанс відкликано або доступ вимкнено
                    await ws.close(code=4401)
                    return
                if sess is not None and sess["level"] != level:      # рівень змінив власник: сторінка одразу ховає чи показує кнопки
                    level = sess["level"]
                    await ws.send_text(json.dumps({"type": "me", "level": level}))
                st = i18n.localize(state_mod.trim(state_mod.build(facade), sess["level"] if sess else "full"), lang)
                at = st.pop("at")
                key = json.dumps(st, sort_keys=True, ensure_ascii=False)
                if key != last:
                    last = key
                    await ws.send_text(json.dumps({"type": "state", "state": dict(st, at=at)},
                                                  ensure_ascii=False))
                    sent = clock()
                elif clock() - sent >= PING_SEC:
                    await ws.send_text('{"type": "ping"}')
                    sent = clock()
                try:      # клієнт нічого не шле; читання лише щоб помітити розрив
                    await asyncio.wait_for(ws.receive_text(), timeout=PUSH_SEC)
                except asyncio.TimeoutError:
                    pass
                if lan and session_of(ws) is None:      # сеанс відкликано або доступ вимкнено
                    await ws.close(code=4401)
                    return
        except (WebSocketDisconnect, RuntimeError):
            pass

    # ---- доступ із мережі: керування (лише вікно застосунку) ----
    async def web_get(_r):
        return _Json(await run_in_threadpool(web.describe))

    async def web_set(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        enabled, port = body.get("enabled"), body.get("port")
        if body.get("accept") in ("sessions", "settings", "tls"):      # «змінено не через Mozok» прочитано: лишити, як є зараз (AH-287)
            try:
                await run_in_threadpool(web.accept, body["accept"])
            except WebAccessError as e:
                return _Json({"error": str(e)}, status_code=400)
            except OSError:
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            facade.journal.add(r.state.actor, "web.unsigned", True, "Файл доступу з мережі, змінений не через Mozok, переглянуто: " +
                               {"sessions": "перелік пристроїв почато заново", "settings": "доступ лишається вимкненим",
                                "tls": "без шифрування не приймаємо"}[body["accept"]])
            return _Json(await run_in_threadpool(web.describe))
        if isinstance(body.get("plain"), bool) or body.get("renew_tls") is True:      # шифрування (AH-187)
            tls = getattr(web, "tls", None)
            if tls is None:
                return _Json({"error": "немає TLS"}, status_code=400)
            plain = body.get("plain")
            try:
                await run_in_threadpool(tls.set_plain, plain) if isinstance(plain, bool) else await run_in_threadpool(tls.ensure, True)
            except web_tls.TlsError as e:
                return _Json({"error": str(e)}, status_code=400)
            except OSError:
                return _Json({"error": DISK_FAILED}, status_code=503)
            if isinstance(plain, bool):
                facade.journal.add(r.state.actor, "web.tls", True,
                                   "Доступ із мережі: з'єднання без шифрування дозволено" if plain else "Доступ із мережі: приймаються лише зашифровані з'єднання")
            await asyncio.sleep(1.3)
            return _Json(await run_in_threadpool(web.describe))
        if not isinstance(enabled, bool) and port is None:
            return _Json({"error": "enabled або port"}, status_code=400)
        try:
            await run_in_threadpool(web.configure, enabled if isinstance(enabled, bool) else None, port)
        except WebAccessError as e:
            return _Json({"error": str(e)}, status_code=400)
        except OSError:
            return _Json({"error": DISK_FAILED}, status_code=503)
        if isinstance(enabled, bool):
            facade.journal.add(r.state.actor, "web.access", True,
                               "Доступ із мережі ввімкнено" if enabled else "Доступ із мережі вимкнено")
        if port is not None:
            facade.journal.add(r.state.actor, "web.access", True, f"Порт доступу з мережі: {port}")
        await asyncio.sleep(1.3)      # дати мережевому порту піднятись або закритись
        return _Json(await run_in_threadpool(web.describe))

    async def web_code(r):
        """{"level": "view"|"act"|"full"} — рівень пристрою, який увійде з цим кодом; без нього — той, що пропонує вікно."""
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            web.new_code(body.get("level") if isinstance(body, dict) else None)
        except WebAccessError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(web.describe))

    async def web_session(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        sid = r.path_params["session_id"]
        try:
            if body.get("revoke"):
                name = web.revoke(sid)
                facade.journal.add(r.state.actor, "web.session", True, f"Пристрій «{name}» відкликано")
            elif isinstance(body.get("level"), str):
                name = web.set_level(sid, body["level"])
                facade.journal.add(r.state.actor, "web.session", True, f"Пристрій «{name}»: " + LEVEL_TEXT[body["level"]])
            elif isinstance(body.get("can_act"), bool):      # вікно старішої версії
                name = web.set_can_act(sid, body["can_act"])
                facade.journal.add(r.state.actor, "web.session", True, f"Пристрій «{name}»: " + LEVEL_TEXT["full" if body["can_act"] else "view"])
            else:
                return _Json({"error": "revoke або level"}, status_code=400)
        except KeyError:
            return _Json({"error": "unknown session"}, status_code=404)
        except WebAccessError as e:
            return _Json({"error": str(e)}, status_code=400)
        except OSError:
            return _Json({"error": DISK_FAILED}, status_code=503)
        return _Json(await run_in_threadpool(web.describe))

    # ---- доступ із мережі: сам пристрій ----
    async def web_pair(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        lang = lang_of(r)
        try:
            tok, sess = await run_in_threadpool(
                web.pair, str(body.get("code", "")), body.get("name", ""), client_ip(r),
                r.headers.get("user-agent", ""))
        except WebAccessError as e:
            return _Json({"error": i18n.tr(str(e), lang)}, status_code=403)
        except OSError:                  # код лишається чинним: пристрій спробує ще раз
            return _Json({"error": i18n.tr(DISK_FAILED, lang)}, status_code=503)
        facade.journal.add("web:" + sess["name"], "web.session", True,
                           f"Під'єднано пристрій «{sess['name']}» ({sess['ip']}): {LEVEL_TEXT[sess['level']]}")
        resp = _Json({"name": sess["name"], "can_act": sess["can_act"], "level": sess["level"]})
        give_key(resp, tok, is_tls(r))
        return resp

    def ui_id() -> str:
        """Яку збірку інтерфейсу роздаємо: відкрита сторінка бачить, що її оновлено, і перечитується."""
        try:
            return hashlib.sha256((static_dir / "index.html").read_bytes()).hexdigest()[:12] if static_dir else ""
        except OSError:
            return ""

    async def web_hello(_r):
        tls = getattr(web, "tls", None)
        return _Json(discovery.hello(await run_in_threadpool(ui_id), tls is not None and tls.context is not None, getattr(web, "plain_ok", True)))     # без входу: лише назва комп'ютера

    async def web_ca(_r):
        """Кореневий сертифікат установки: пристрій, на який його додано, не попереджає про з'єднання."""
        tls = getattr(web, "tls", None)
        pem = tls.ca_pem() if tls is not None else None      # PEM: його приймають і телефони, і Windows, і NODE_EXTRA_CA_CERTS
        if pem is None:
            return PlainTextResponse("404", status_code=404)
        return Response(pem, media_type="application/x-x509-ca-cert", headers={"content-disposition": 'attachment; filename="mozok-ca.crt"', "cache-control": "no-store"})

    async def web_me(r):
        sess = session_of(r)
        if sess is None:
            return _Json({"error": "unauthorized"}, status_code=401)
        resp = _Json({"name": sess["name"], "can_act": sess["can_act"], "level": sess["level"], "host": socket.gethostname()})
        if is_tls(r) and not web.plain_ok and session_key(r) == r.cookies.get(COOKIE):
            # Ключ, що досі ходив мережею відкрито, могли підслухати: доки HTTP вимкнено, міняємо його на новий.
            fresh = await run_in_threadpool(web.rotate, r.cookies[COOKIE])
            if fresh:      # старий cookie лишається, доки пристрій не прийде з новим: відповідь може загубитись
                give_key(resp, fresh, True)
        elif is_tls(r) and not web.plain_ok and r.cookies.get(COOKIE) and not web.pending(sess["id"]):
            resp.delete_cookie(COOKIE, path="/")
        return resp

    async def web_logout(r):
        tok = session_key(r)
        sess = session_of(r)
        if sess is not None:
            try:
                await run_in_threadpool(web.revoke_token, tok)
            except (OSError, WebAccessError):
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            facade.journal.add("web:" + sess["name"], "web.session", True,
                               f"Пристрій «{sess['name']}» від'єднався сам")
        resp = _Json({"ok": True})
        drop_key(resp)
        return resp

    # ---- агенти (лише вікно застосунку: термінал = повний доступ до комп'ютера) ----
    async def agents_get(_r):
        return _Json(await run_in_threadpool(facade.agents.describe))

    async def agents_open(r):
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            sess = await run_in_threadpool(
                facade.agents.open, str(body.get("provider") or ""), str(body.get("title") or ""),
                str(body.get("cwd") or ""), str(body.get("command") or ""),
                str(body.get("model") or ""), str(body.get("effort") or ""), str(body.get("mode") or ""))
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=400)
        facade.journal.add(r.state.actor, "agents.open", True, f"Відкрито сесію «{sess['title']}»")
        return _Json(dict(await run_in_threadpool(facade.agents.describe), opened=sess["id"]))

    async def agent_post(r):
        from ..agents import AgentError, JARVIS_ID
        try:
            body = await r.json()
        except ValueError:
            body = {}
        sid = r.path_params["session_id"]
        ag = facade.agents
        try:
            if sid == JARVIS_ID:
                if isinstance(body.get("paused"), bool):
                    await run_in_threadpool(ag.set_jarvis_paused, body["paused"])
                    facade.journal.add(r.state.actor, "agents.jarvis", True,
                                       f"{ag.helper_name() or 'Jarvis'} зупинено (стоп-кран)" if body["paused"] else f"{ag.helper_name() or 'Jarvis'} увімкнено")
                elif body.get("restart"):
                    await run_in_threadpool(ag.stop_jarvis)
                    await asyncio.sleep(1.5)
                    facade.journal.add(r.state.actor, "agents.jarvis", True, f"{ag.helper_name() or 'Jarvis'} перезапущено")
                else:
                    return _Json({"error": "paused або restart"}, status_code=400)
                facade.run_engine_now("jarvis_supervisor" if "jarvis_supervisor" in facade._engine_objs else "assistant")
                await asyncio.sleep(2.5)
            elif body.get("close"):
                title = await run_in_threadpool(ag.close, sid)
                facade.journal.add(r.state.actor, "agents.close", True, f"Закрито сесію «{title}»")
            elif isinstance(body.get("set"), dict):
                o = body["set"]
                done = await run_in_threadpool(ag.set_options, sid, o.get("model"), o.get("effort"), o.get("mode"))
                if done:
                    facade.journal.add(r.state.actor, "agents.options", True,
                                       f"Параметри сесії «{ag._tab(sid)['title']}»: " + ", ".join(
                                           f"{k.split(':')[0]}={ag._tab(sid).get(k.split(':')[0])}" for k in done))
                return _Json(dict(await run_in_threadpool(ag.describe), changed=done))
            elif body.get("reopen"):
                sess = await run_in_threadpool(ag.reopen, sid)
                facade.journal.add(r.state.actor, "agents.open", True, f"Відкрито знову сесію «{sess['title']}»")
            else:
                return _Json({"error": "close, reopen, set, restart або paused"}, status_code=400)
        except KeyError:
            return _Json({"error": "unknown session"}, status_code=404)
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(ag.describe))

    async def agent_io(ws):
        """Термінал сесії для браузера: міст між сторінкою й хостом терміналів.

        Вікно застосунку ходить до хоста напряму; пристрій із мережі хоста не бачить (той слухає
        лише 127.0.0.1) — його канал іде через ядро, під сеансом пристрою з правом на дії.
        Рішення власника 25.12.2026: під'єднаний кодом пристрій має повний контроль.
        """
        import websockets
        if lan:
            sess = session_of(ws)
            if sess is None or not sess["agents"]:      # термінал — командний рядок комп'ютера: лише повний рівень (AH-257)
                await ws.close(code=4401 if sess is None else 4403)
                return
        elif not authed(ws) or not owner_ok_ws(ws) or (ws.headers.get("origin") and ws.headers["origin"] not in ORIGINS):
            await ws.close(code=4401)
            return
        ag = facade.agents
        sid = ws.path_params["session_id"]
        if not sid.replace("_", "").isalnum():
            await ws.close(code=4404)
            return
        up, sign = None, ""
        for fresh in (False, True):      # друга спроба — зі свіжою міткою запуску хоста (він міг перезапуститись)
            try:
                sign = await run_in_threadpool(ag.sign_host, "GET", f"/sessions/{sid}/io", b"", fresh)
                up = await websockets.connect(
                    f"ws://127.0.0.1:{ag.port}/sessions/{sid}/io?token={ag._token()}" + (f"&sign={sign}" if sign else ""),
                    max_size=None, open_timeout=5)
                break
            except Exception:      # noqa: BLE001 — хоста немає, сесії немає або підпис застарів
                if not sign:
                    break
        if up is None:
            await ws.close(code=4404)
            return
        await ws.accept()
        if lan:
            facade.journal.add("web:" + sess["name"], "agents.terminal", True, f"Термінал сесії {sid} відкрито з мережі")

        async def down():
            async for msg in up:
                await ws.send_text(msg if isinstance(msg, str) else msg.decode("utf-8", "replace"))

        async def upward():
            while True:
                await up.send(await ws.receive_text())

        async def guard():
            while True:      # сеанс відкликано, рівень знижено або доступ вимкнено — канал закрити
                await asyncio.sleep(3)
                s = session_of(ws)
                if s is None or not s["agents"]:
                    return
        tasks = [asyncio.create_task(down()), asyncio.create_task(upward())] + ([asyncio.create_task(guard())] if lan else [])
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await up.close()
            try:
                await ws.close()
            except RuntimeError:
                pass

    # ---- розмови з агентом у власній оболонці (AH-174) ----
    # довге опитування й очікування відповіді власника тримають потік — окремий пул, щоб не голодували решта запитів
    import concurrent.futures
    chat_pool = concurrent.futures.ThreadPoolExecutor(max_workers=64, thread_name_prefix="chat-wait")

    def _in_chat_pool(fn, *a):
        return asyncio.get_running_loop().run_in_executor(chat_pool, fn, *a)

    def _chat_err(e):
        return _Json({"error": str(e)}, status_code=400)

    async def errands_get(_r):
        return _Json(await run_in_threadpool(facade.errands.describe))

    async def errands_post(r):
        """{"save": {...}} | {"remove": id} | {"pause": {"id", "paused"}} | {"run": id} — доручення агентам (AH-203)."""
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        er, who = facade.errands, r.state.actor
        if not isinstance(body, dict):
            body = {}
        try:
            if isinstance(body.get("save"), dict):
                row = await run_in_threadpool(er.save, body["save"], who)
                facade.journal.add(who, "errand.save", True, f"Доручення «{row['title']}»: збережено ({er.when(row)})"
                                   + (" · дозволи без запиту скинуто, бо змінилась задача" if row.get("allow_reset") else ""))
            elif body.get("remove"):
                title = await run_in_threadpool(er.remove, str(body["remove"]))
                facade.journal.add(who, "errand.remove", True, f"Доручення «{title}»: видалено")
            elif isinstance(body.get("pause"), dict) and isinstance(body["pause"].get("paused"), bool):
                title = await run_in_threadpool(er.set_paused, str(body["pause"].get("id") or ""), body["pause"]["paused"])
                facade.journal.add(who, "errand.pause", True, f"Доручення «{title}»: " + ("на паузі" if body["pause"]["paused"] else "знято з паузи"))
            elif isinstance(body.get("forget"), dict):       # зняти сталий дозвіл доручення (AH-295)
                tool = str(body["forget"].get("tool") or "")
                title = await run_in_threadpool(er.forget, str(body["forget"].get("id") or ""), tool)
                facade.journal.add(who, "errand.allow", True, f"Доручення «{title}»: дозвіл на {tool[:60]} без запиту знято")
            elif isinstance(body.get("policy"), str):        # дозвіл у розмові доручення: на всі запуски чи на один
                value = await run_in_threadpool(er.set_policy, body["policy"])
                facade.journal.add(who, "errand.policy", True, "Доручення: дозвіл, даний у розмові, діє в усіх наступних запусках" if value == "errand"
                                   else "Доручення: дозвіл, даний у розмові, діє лише в цьому запуску; запам'ятані дозволи скинуто")
            elif body.get("run"):
                got = await run_in_threadpool(er.run_now, str(body["run"]), who)
                return _Json(dict(await run_in_threadpool(er.describe), opened=got["chat"]))
            else:
                return _Json({"error": "Невідома дія."}, status_code=400)
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(er.describe))

    async def mentions_get(r):
        """?q=текст після @ [&chat=id] — підказки згадок (AH-226): сутності дому й файли робочої теки розмови. Лише назви.
        Право «дії»: пристрій лише для перегляду агентові не пише, тож і назви файлів теки йому ні до чого."""
        from .. import mentions
        chat = facade.chats.chats.get(r.query_params.get("chat") or "") if facade.chats else None
        cwd = chat.meta.get("cwd") if chat is not None else ""
        return _Json(await run_in_threadpool(mentions.search, r.query_params.get("q") or "", cwd or ""))

    async def chats_get(_r):
        return _Json(facade.chats.describe())

    async def chats_new(r):
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            chat = await run_in_threadpool(
                facade.chats.create, str(body.get("title") or ""), str(body.get("cwd") or ""),
                str(body.get("model") or ""), str(body.get("effort") or ""), str(body.get("mode") or ""), body.get("budget"), body.get("snapshot") is True,
                provider=str(body.get("provider") or ""), role=str(body.get("role") or ""))
        except AgentError as e:
            return _chat_err(e)
        facade.journal.add(r.state.actor, "chats.open", True, f"Відкрито розмову «{chat.meta['title']}»")
        return _Json(dict(facade.chats.describe(), opened=chat.meta["id"]))

    about_lock = threading.Lock()

    async def chats_about(r):
        """«Спитати агента про це» (AH-212): {"kind": alert|group|journal, "id"} → нова розмова з довідкою від ядра й першим питанням."""
        from ..agents import AgentError
        from .. import ask_about
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        kind, ref = body.get("kind"), body.get("id")
        if not isinstance(kind, str) or not isinstance(ref, (str, int, float)) or isinstance(ref, bool):
            return _Json({"error": "Про це агента спитати не можна."}, status_code=400)

        lang = lang_of(r)

        def go():
            title, context, ask = ask_about.build(facade, kind, ref, lang)
            about = ask_about.key(kind, ref)
            with about_lock:                                      # два натискання поспіль — одна розмова
                old = next((c for c in list(facade.chats.chats.values()) if c.meta.get("about") == about), None)
                if old is not None:
                    return old, False
                chat = facade.chats.create(title, "", "", "", "manual", None, True, about=about, spare=1)
            try:
                chat.send(ask, r.state.actor, context=context)
            except Exception:
                try:
                    facade.chats.close(chat.meta["id"])          # розмова без питання нікому не потрібна
                except Exception:                                 # noqa: BLE001
                    pass
                raise
            return chat, True
        try:
            chat, new = await run_in_threadpool(go)
        except (ask_about.AboutError, AgentError) as e:
            return _chat_err(e)
        if new:
            facade.journal.add(r.state.actor, "chats.about", True, f"Відкрито розмову «{chat.meta['title']}»")
        return _Json(dict(facade.chats.describe(), opened=chat.meta["id"]))

    # ---- пам'ять агента (AH-231) ----
    def _memory_cwds() -> list[str]:
        from ..agents import DEFAULT_CWD
        out = [DEFAULT_CWD] + [c.meta.get("cwd") or "" for c in list(facade.chats.chats.values())] if facade.chats else [DEFAULT_CWD]
        try:
            out += [e.get("cwd") or "" for e in facade.errands.describe()["items"]] if getattr(facade, "errands", None) is not None else []
            out += [t.get("cwd") or "" for t in list(getattr(facade.agents, "_tabs", []))] if getattr(facade, "agents", None) is not None else []
        except Exception:                                        # noqa: BLE001 — доручення чи вкладки не читаються: пам'ять решти тек показуємо
            pass
        return out
    memory = agent_memory.AgentMemory(_memory_cwds)

    # Самі записи — JSONResponse, а не _Json: слова агента не перекладаються.
    async def agents_log(_r):
        """Підсумок дій агентів за день і тиждень (AH-238)."""
        def build():
            asked = facade.gateway.approvals.recent(100) if getattr(facade, "gateway", None) else []
            rows = facade.journal.tail(6000)[::-1]      # спершу рядки: саме це читання журнал і скорочує
            return agent_log.build(rows, list(facade.chats.chats.values()) if facade.chats else [], requests=asked, journal_since=facade.journal.since())
        return _Json(await run_in_threadpool(build))

    async def memory_get(r):
        try:
            if r.query_params.get("file"):
                return JSONResponse(await run_in_threadpool(memory.read, r.query_params.get("place") or "", r.query_params["file"]))
            return JSONResponse(await run_in_threadpool(memory.describe, r.query_params.get("place")))
        except agent_memory.MemoryError_ as e:
            return _Json({"error": str(e)}, status_code=404)

    async def memory_post(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        place, name, sha, who = str(body.get("place") or ""), str(body.get("file") or ""), str(body.get("sha") or ""), r.state.actor
        text = lambda k: body[k] if isinstance(body.get(k), str) else None
        try:
            if isinstance(body.get("body"), str):
                out = await run_in_threadpool(memory.save, place, name, sha, body["body"], text("description"), text("title"), text("hook"))
                facade.journal.add(who, "memory.edit", True, f"Пам'ять агента: виправлено запис «{out['title']}»")
                return JSONResponse(dict(await run_in_threadpool(memory.describe, place), saved=out))
            if body.get("delete") is True:
                title = (await run_in_threadpool(memory.read, place, name))["title"]
                gone = await run_in_threadpool(memory.delete, place, name, sha)
                facade.journal.add(who, "memory.delete", True, f"Пам'ять агента: видалено запис «{title}»")
                return JSONResponse(dict(await run_in_threadpool(memory.describe, place), deleted=gone["id"]))
            if isinstance(body.get("restore"), str):
                back = await run_in_threadpool(memory.restore, body["restore"])
                facade.journal.add(who, "memory.restore", True, f"Пам'ять агента: повернуто запис {back['file']}")
                return JSONResponse(await run_in_threadpool(memory.describe, back["place"]))
        except agent_memory.Changed as e:
            return _Json({"error": str(e), "changed": True}, status_code=409)
        except agent_memory.MemoryError_ as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json({"error": "Невідома дія."}, status_code=400)

    async def chats_search(r):
        """Пошук у словах людини й агента в усіх розмовах (AH-228)."""
        return _Json({"found": await run_in_threadpool(chat_text.search, list(facade.chats.chats.values()), r.query_params.get("q") or "")})

    async def chat_export(r):
        """Розмова як Markdown; секрети приховано ще тут, тож до сторінки вони не доходять (AH-228)."""
        from ..agents import AgentError
        try:
            chat = facade.chats.get(r.path_params["chat_id"])
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=404)
        lang = lang_of(r)
        return _Json(await run_in_threadpool(lambda: chat_text.to_markdown(chat, chat_text.known_secrets(facade), lang)))

    async def chat_view(r):
        from ..agents import AgentError
        try:
            chat = facade.chats.get(r.path_params["chat_id"])
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=404)
        after, rev = _num(r.query_params.get("after"), 0), r.query_params.get("rev")
        wait = min(25.0, max(0.0, float(_num(r.query_params.get("wait"), 0))))
        if wait and rev is not None:
            return _Json(await _in_chat_pool(chat.wait, int(after), int(_num(rev, -1)), wait))
        return _Json(chat.view(int(after)))

    async def chat_post(r):
        from ..agents import AgentError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        reg, cid, who = facade.chats, r.path_params["chat_id"], r.state.actor
        try:
            chat = reg.get(cid)
            if "send" in body:
                files = body.get("files") if isinstance(body.get("files"), list) else None
                await run_in_threadpool(chat.send, str(body.get("send") or ""), who, files)
            elif body.get("interrupt"):
                await run_in_threadpool(chat.interrupt, "Хід перервано власником.")
            elif isinstance(body.get("answer"), dict):
                a = body["answer"]
                mins = None if a.get("always") else chats_mod.rule_minutes(a.get("minutes"))
                was_plan = bool((chat.pending.get(str(a.get("req") or "")) or {}).get("plan"))
                rule = chat.answer(str(a.get("req") or ""), bool(a.get("allow")), str(a.get("message") or ""), who, bool(a.get("always")),
                                   a.get("answers"), mins)
                if was_plan:                # AH-223: рішення про план — у журналі дій
                    facade.journal.add(who, "chats.plan", True, f"Розмова «{chat.meta['title']}»: план агента "
                                       + ("затверджено" if a.get("allow") else "повернено на доопрацювання"))
                if rule:                    # AH-176: «завжди дозволяти» — правило в межах цієї розмови; AH-240: на час
                    facade.journal.add(who, "chats.rule", True, f"Розмова «{chat.meta['title']}»: "
                                       + (f"дозволяти {rule} без запиту {mins} хв" if mins else f"завжди дозволяти {rule}"))
            elif "seen" in body:
                await run_in_threadpool(chat.mark_seen, int(_num(body.get("seen"), 0)))
            elif isinstance(body.get("undo"), dict):            # AH-225: скасувати правки файлів від повідомлення
                seq = int(_num(body["undo"].get("seq"), 0))
                if body["undo"].get("apply") is True:
                    done = await run_in_threadpool(chat.undo, seq, who, body["undo"].get("plan"))
                    facade.journal.add(who, "chats.undo", True, f"Розмова «{chat.meta['title']}»: скасовано правки файлів — повернуто {len(done['restored'])}, "
                                       f"прибрано створених {len(done['deleted'])}, лишилось як є {len(done['skipped'])}")
                    return _Json(dict(chat.view(int(_num(body.get("after"), 0))), undone=i18n.localize(done, lang_of(r))))
                plan = await run_in_threadpool(chat.undo_plan, seq)
                return _Json(dict(chat.view(int(_num(body.get("after"), 0))), undo=i18n.localize(plan, lang_of(r))))
            elif "branch" in body:                              # AH-225: нова розмова з переказом цієї до обраного повідомлення
                new = await run_in_threadpool(reg.branch, cid, int(_num(body.get("branch"), 0)))
                facade.journal.add(who, "chats.branch", True, f"Розмова «{chat.meta['title']}»: відгалужено нову розмову")
                return _Json(dict(reg.describe(), opened=new.meta["id"]))
            elif body.get("forget"):
                if chat.forget(str(body["forget"]), who):
                    facade.journal.add(who, "chats.rule", True, f"Розмова «{chat.meta['title']}»: знято правило для {body['forget']}")
            elif body.get("close"):
                title = await run_in_threadpool(reg.close, cid)
                facade.journal.add(who, "chats.close", True, f"Закрито розмову «{title}»")
                return _Json(reg.describe())
            elif isinstance(body.get("options"), dict):
                o = body["options"]
                changed = await run_in_threadpool(reg.set_options, cid, o.get("title"), o.get("model"), o.get("effort"), o.get("mode"), o.get("budget"))
                if set(changed) - {"title"}:
                    facade.journal.add(who, "chats.options", True, f"Розмова «{chat.meta['title']}»: змінено {', '.join(changed)}")
            else:
                return _Json({"error": "Невідома дія."}, status_code=400)
        except AgentError as e:
            return _chat_err(e)
        return _Json(chat.view(int(_num(body.get("after"), 0))))

    async def chat_file(r):
        """Вкладення розмови для мініатюри в стрічці (AH-176): лише зображення, лише з теки цієї розмови."""
        from starlette.responses import FileResponse
        from ..agents import AgentError
        from ..chats import IMAGE_EXT
        try:
            path = facade.chats.get(r.path_params["chat_id"]).file_path(r.path_params["name"])
        except AgentError as e:
            return _Json({"error": str(e)}, status_code=404)
        kind = IMAGE_EXT.get(path.suffix.lower())
        if not kind:
            return _Json({"error": "Це вкладення не зображення."}, status_code=415)
        return FileResponse(path, media_type=kind, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

    async def chat_permission(r):
        """Місток дозволів (`chat_perm.py`): питає сам Claude Code, відповідає власник карткою. Ключ — лише цієї розмови."""
        if lan:
            return _Json({"error": "not found"}, status_code=404)
        chat = facade.chats.by_key(r.path_params["chat_id"], r.headers.get("x-mozok-chat-key", ""))
        if chat is None:
            return _Json({"error": "unauthorized"}, status_code=401)
        try:
            body = await r.json()
        except ValueError:
            body = {}
        return _Json(await _in_chat_pool(chat.ask, str(body.get("tool") or ""), body.get("input"), body.get("tool_id")))

    # ---- агенти через MCP: окремий токен — маршрути агентів і читання v0; схвалити ним нічого не можна ----
    def agent_authed(r) -> bool:
        from ..agent_gateway import load_agent_token
        got = r.headers.get("authorization", "")
        got = got[7:] if got.lower().startswith("bearer ") else ""
        return bool(got) and hmac.compare_digest(got.encode(), load_agent_token().encode())

    async def agent_tools(r):
        if not agent_authed(r):
            return _Json({"error": "unauthorized"}, status_code=401)
        return _Json({"tools": facade.gateway.tools()})

    async def agent_call(r):
        from ..agent_gateway import GatewayError
        if not agent_authed(r):
            return _Json({"error": "unauthorized"}, status_code=401)
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        client = "".join(ch for ch in str(body.get("client") or "агент") if ch.isprintable())[:40].strip() or "агент"
        try:
            return _Json(await run_in_threadpool(facade.gateway.call, str(body.get("tool") or ""),
                                                 body.get("args"), "mcp:" + client))
        except GatewayError as e:
            return _Json({"status": "error", "error": str(e)})

    async def agent_mcp(r):
        """Протокол MCP для агентів, яких запускає Mozok (mcp_bridge.py): той самий обробник, що й для агентів із мережі."""
        import urllib.parse
        from .. import mcp_http as mcp_mod
        if not agent_authed(r):
            return _Json({"error": "unauthorized"}, status_code=401)
        try:
            msg = await r.json()
        except ValueError:
            return _Json({"error": "bad json"}, status_code=400)
        name = urllib.parse.unquote(r.headers.get("x-mozok-client", ""))
        client = "".join(ch for ch in name if ch.isprintable())[:40].strip() or "агент"
        gateway = facade.gateway
        cid, key = r.headers.get("x-mozok-chat", ""), r.headers.get("x-mozok-chat-key", "")
        chats = getattr(facade, "chats", None)
        chat = chats.by_key(cid, key) if chats is not None and cid and key else None
        if (cid or key) and chat is None:    # назвалась розмовою, але ключ не її (ядро перезапускалось, процес лишився): не вгадуємо, чи це доручення
            return _Json({"error": "unknown chat"}, status_code=401)
        if chat is not None:
            errand = chat.is_errand()        # доручення: сталі дозволи — лише позначені для доручень (AH-244)
            gateway, client = _FromChat(facade.gateway, cid, errand, agent_roles.role_of(chat.meta)), "Доручення" if errand else client
        out = await run_in_threadpool(mcp_mod.handle, gateway, msg, "mcp:" + client)
        return _Json(out) if out is not None else Response(status_code=202)

    async def skills_get(_r):
        return _Json(await run_in_threadpool(facade.kit.describe))

    async def skills_set(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
            return _Json({"error": "enabled: true або false"}, status_code=400)
        out = await run_in_threadpool(facade.kit.set_enabled, body["enabled"])
        facade.journal.add(r.state.actor, "agents.skills", True, "Скіли для агентів " + ("увімкнено" if body["enabled"] else "вимкнено"))
        return _Json(out)

    # ---- запити на схвалення: рішення власника ----
    def approvals_for(r, decided=None) -> dict:
        """Запити на схвалення для того, хто питає: без тексту агентів для пристрою без повного рівня (і у відповіді на рішення)."""
        out, lv = facade.gateway.describe(), level_of(r)
        if lv != "full":
            out = dict(out, pending=state_mod.slim_approvals(out.get("pending"), lv), recent=state_mod.slim_approvals(out.get("recent"), lv))
        if decided is not None:
            out = dict(out, decided=state_mod.slim_approvals([decided], lv)[0])
        return out

    async def approvals_get(r):
        return _Json(await run_in_threadpool(approvals_for, r))

    async def approval_post(r):
        from ..agent_gateway import GatewayError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body.get("approve"), bool):
            return _Json({"error": "approve: true або false"}, status_code=400)
        m = body.get("minutes")
        if m is not None and (isinstance(m, bool) or not isinstance(m, int)):
            return _Json({"error": "minutes: ціле число хвилин"}, status_code=400)
        if (body.get("always") is True or m) and level_of(r) != "full":      # «завжди» й «на годину» — це вже сталий дозвіл агентам
            return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")
        if level_of(r) != "full":                  # текст одного агента іншому цей пристрій не бачить — то й не вирішує наосліп
            try:
                if (await run_in_threadpool(facade.gateway.approvals.get, r.path_params["approval_id"])).get("tool") == "agent_send":
                    return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")
            except KeyError:
                pass
        rid = r.path_params["approval_id"]

        def decide():
            token = ORIGIN.set({"approval": rid, "chat": _FromChat.ASKED.get(rid)})
            try:
                return facade.gateway.decide(rid, body["approve"], r.state.actor, body.get("always") is True, body.get("minutes"))
            finally:
                ORIGIN.reset(token)
        try:
            rec = await run_in_threadpool(decide)
        except KeyError:
            return _Json({"error": "unknown approval"}, status_code=404)
        except GatewayError as e:
            return _Json({"error": str(e)}, status_code=409)
        return _Json(await run_in_threadpool(approvals_for, r, rec))

    async def adapt_get(_r):
        return _Json(await run_in_threadpool(facade.adapt.describe))

    async def adapt_set(r):
        """{"reset": розділ|"all"} | {"rollback": id} | {"standard": bool} | {"accept": true}. Нове значення дає лише запит агента."""
        from ..adapt import AdaptError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            return _Json(await run_in_threadpool(facade.adapt.change, body if isinstance(body, dict) else {}, r.state.actor))
        except AdaptError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def approval_tg_get(_r):
        tg = getattr(facade, "tg_approve", None)
        return _Json(await run_in_threadpool(tg.describe) if tg is not None else {})

    async def approval_tg_set(r):
        """Бот для схвалень (AH-170): токен, код, затримка. Лише з вікна: хто тут власник, вирішує людина за комп'ютером."""
        from ..telegram import TelegramError
        if facade.tg_approve is None:
            return deny(i18n.tr(AGENTS_OFF, lang_of(r)), "agents_off")
        try:
            body = await r.json()
        except ValueError:
            body = {}
        try:
            return _Json(await run_in_threadpool(facade.tg_approve.set, body if isinstance(body, dict) else {}, r.state.actor, lang_of(r)))
        except TelegramError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def approval_rule_post(r):
        """Відкликати сталий дозвіл: {revoke: "<key>"}. Дати його можна лише рішенням щодо запиту."""
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if isinstance(body, dict) and isinstance(body.get("key"), str) and isinstance(body.get("errands"), bool):
            try:                                   # {key, errands}: чи діє дозвіл і в дорученнях (AH-244)
                await run_in_threadpool(facade.gateway.rule_errands, body["key"], body["errands"], r.state.actor)
            except KeyError:
                return _Json({"error": "unknown rule"}, status_code=404)
            except OSError:
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            return _Json(await run_in_threadpool(facade.gateway.describe))
        if isinstance(body, dict) and body.get("accept") is True:      # «змінено не через Mozok» прочитано: перелік лишається порожнім (AH-287)
            if lan:                                # позначка — свідчення для власника: знімає її лише він, у вікні
                return deny(i18n.tr(LOCAL_ONLY, lang_of(r)), "local_only")
            try:
                await run_in_threadpool(facade.gateway.accept_rules, r.state.actor)
            except OSError:
                return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
            return _Json(await run_in_threadpool(facade.gateway.describe))
        if not isinstance(body, dict) or not isinstance(body.get("revoke"), str):
            return _Json({"error": "revoke: ключ дозволу"}, status_code=400)
        try:
            await run_in_threadpool(facade.gateway.revoke, body["revoke"], r.state.actor)
        except KeyError:
            return _Json({"error": "unknown rule"}, status_code=404)
        except OSError:
            return _Json({"error": i18n.tr(DISK_FAILED, lang_of(r))}, status_code=503)
        return _Json(await run_in_threadpool(facade.gateway.describe))

    # ---- бекапи: стан цілей, знімки restic, відновлення в окрему теку ----
    async def backups_get(_r):
        return _Json(await run_in_threadpool(facade.backups.describe))

    async def backups_snapshots(r):
        from ..backups import BackupError
        try:
            snaps = await run_in_threadpool(facade.backups.snapshots, r.query_params.get("refresh") == "1", r.query_params.get("target"))
        except BackupError as e:
            return _Json({"error": str(e)}, status_code=502)
        return _Json({"snapshots": snaps})

    async def backups_archives(r):
        """Архіви на Home Assistant (AH-171): назва, розмір, дата. Лише перелік."""
        from ..backups import BackupError
        try:
            items = await run_in_threadpool(facade.backups.archives, r.query_params.get("refresh") == "1", r.query_params.get("target"))
        except BackupError as e:
            return _Json({"error": str(e)}, status_code=502)
        return _Json({"archives": items})

    async def backups_restore(r):
        """{"snapshot": id, "path": "docs", "confirm": id} — лише з вікна; confirm — введений id знімка."""
        from ..backups import BackupError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not isinstance(body.get("snapshot"), str) or not isinstance(body.get("path", ""), str):
            return _Json({"error": "snapshot, path"}, status_code=400)
        if body.get("confirm") != body["snapshot"]:
            return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        try:
            await run_in_threadpool(facade.backups.start_restore, body["snapshot"], body.get("path", ""), r.state.actor,
                                    str(body["target"]) if body.get("target") else None)
        except BackupError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(facade.backups.describe))

    async def backups_set(r):
        """Налаштування копій (AH-179): {"save": запис} | {"delete": id} | {"exclude": [...]} | {"probe": місце}.
        З пристрою мережі — лише повний рівень: запис копії називає теки й місце призначення, а перевірка місця
        звертається до названої адреси. Запуск і перевірка наявних копій — це завдання й дії, вони лишаються рівню «дії».
        Зміна, що послаблює захист, без "confirmed" повертає 409 з переліком наслідків."""
        from ..backup_records import RecordError
        from ..backups import BackupError, NeedsConfirmation
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if level_of(r) != "full":      # нова копія — це «ці теки — у те місце», тобто винесення файлів (AH-286): рівень «дії» лише запускає наявні
            return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")
        sure, by, bk = body.get("confirmed") is True, r.state.actor, facade.backups
        try:
            if isinstance(body.get("save"), dict):
                out = await run_in_threadpool(bk.save_record, body["save"], sure, by)
            elif isinstance(body.get("delete"), str):
                if not sure:
                    raise NeedsConfirmation(["копія більше не робитиметься; уже зроблене лишиться на місці"])
                out = await run_in_threadpool(bk.delete_record, body["delete"], by)
            elif isinstance(body.get("exclude"), list):
                out = await run_in_threadpool(bk.save_exclude, body["exclude"], sure, by)
            elif isinstance(body.get("probe"), dict):
                out = await run_in_threadpool(bk.probe_raw, body["probe"])
            else:
                return _Json({"error": "save, delete, exclude або probe"}, status_code=400)
        except NeedsConfirmation as e:
            return _Json({"error": str(e), "needs_confirmation": True, "reasons": [{"title": x} for x in e.reasons]}, status_code=409)
        except (BackupError, RecordError) as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(out)

    # ---- оновлення Home Assistant: перелік і примітки (лише читання) ----
    review_lock = threading.Lock()

    def _updates(refresh: bool = False) -> dict:
        d = facade.updates.describe(refresh)
        return facade.reviews.attach(d) if getattr(facade, "reviews", None) is not None else d

    async def updates_get(r):
        return _Json(await run_in_threadpool(_updates, r.query_params.get("refresh") == "1"))

    async def updates_review(r):
        """«Розібрати агентом» (AH-249): {"id": update.…} → розмова з довідкою про оновлення й проханням оцінити його.
        Друге натискання на тій самій версії відкриває ту саму розмову."""
        from ..agents import AgentError
        from .. import update_review as review
        try:
            body = await r.json()
        except ValueError:
            body = {}
        entity = body.get("id") if isinstance(body, dict) else None
        lang = lang_of(r)

        def go():
            item = review.find(facade, entity)
            about = review.key(item)
            have = lambda: next((c for c in list(facade.chats.chats.values()) if c.meta.get("about") == about), None)
            with review_lock:
                old = have()
            if old is not None:                                   # розмова вже є: приміток з мережі не чекаємо
                return old, False
            _, title, context, ask = review.build(facade, entity, lang, item=item)       # мережа — поза замком
            with review_lock:                                     # створення й перше повідомлення разом: друге натискання
                old = have()                                      # не отримає розмову, яку перше ще може закрити
                if old is not None:
                    return old, False
                chat = facade.chats.create(title, "", "", "", "manual", None, True, about=about, spare=1)
                try:
                    chat.send(ask, r.state.actor, context=context)
                except Exception:
                    try:
                        facade.chats.close(chat.meta["id"])      # розмова без питання нікому не потрібна
                    except Exception:                             # noqa: BLE001
                        pass
                    raise
            return chat, True
        try:
            chat, new = await run_in_threadpool(go)
        except (review.ReviewError, AgentError) as e:
            return _chat_err(e)
        if new:
            facade.journal.add(r.state.actor, "updates.review", True, f"Агентові доручено розібрати оновлення: «{chat.meta['title']}»")
        return _Json(dict(await run_in_threadpool(_updates), opened=chat.meta["id"]))

    async def updates_notes(r):
        from ..updates import UpdatesError
        try:
            text = await run_in_threadpool(facade.updates.notes, r.query_params.get("entity", ""))
        except KeyError:
            return _Json({"error": "unknown entity"}, status_code=404)
        except UpdatesError as e:
            return _Json({"error": str(e)}, status_code=502)
        return _Json({"notes": text})

    # ---- контрольовані оновлення й перезапуски Home Assistant ----
    async def ops_get(_r):
        return _Json(await run_in_threadpool(facade.ops.describe))

    async def ops_targets(r):
        from ..ha_ops import OpsError
        try:
            return _Json(await run_in_threadpool(facade.ops.targets, r.query_params.get("refresh") == "1"))
        except OpsError as e:
            return _Json({"error": str(e)}, status_code=502)

    async def ops_start(r):
        """{"update": "update.…"} або {"restart": "core|host|addon|entry|pc", "target": "…"}.
        Як питати людину, каже план (`ask`, AH-242): "none" — лагодження, починається одразу ("start": true); "click" — "confirmed": true;
        "type" — "confirm" = назва цілі, введена людиною (перезавантаження машини). Однаково у вікні й у під'єднаному
        пристрої з правом дій. Без потрібного підтвердження повертає 409 з планом — його показує діалог."""
        from ..ha_ops import OpsError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            if isinstance(body.get("update"), str):
                plan = await run_in_threadpool(facade.ops.plan_update, body["update"])
            elif isinstance(body.get("restart"), str):
                plan = await run_in_threadpool(facade.ops.plan_restart, body["restart"], str(body.get("target") or ""))
            else:
                return _Json({"error": "update або restart"}, status_code=400)
            if lan and plan["kind"] == "pc":      # для людини за іншим комп'ютером «цей» — не той, що перезавантажиться
                plan = {**plan, "title": "Перезапустити комп'ютер із Mozok", "target": "комп'ютер із Mozok", "name": "комп'ютер із Mozok"}
            ask = plan.get("ask") or ("type" if plan["risk"] == "dangerous" else "click")      # плану без поля не довіряємо на «без запитання»
            if ask == "type":
                # назву цілі людина бачить мовою інтерфейсу (AH-171) — приймається і вона, і українська
                if body.get("confirm") not in (plan["target"], i18n.tr(plan["target"], lang_of(r))):
                    return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            elif ask != "none" and body.get("confirmed") is not True:
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            elif ask == "none" and body.get("start") is not True and body.get("confirmed") is not True:
                # без явного «починай» це лише запит плану: стара сторінка проти нового ядра нічого не запустить ненароком
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            await run_in_threadpool(facade.ops.start, plan, r.state.actor)
        except OpsError as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json(await run_in_threadpool(facade.ops.describe))

    # ---- профіль дому й плагіни (AH-159) ----
    def features() -> dict:
        """Що є в цьому встановленні: сторінки й кнопки без підтримки інтерфейс не показує."""
        from .. import paths
        eng = facade._engine_objs
        return {"home": link.configured(), "supervisor": link.supervisor(), "collector": "collector" in eng, "jarvis": "jarvis_supervisor" in eng or facade.assistant.ready(), "setup": facade.setup.active(),
                "agents": bool(getattr(facade, "agents_shown", False) or getattr(facade, "agents_on", True)),     # shown — демо з вигаданим агентом (AH-284)
                "demo": bool(getattr(facade, "agents_shown", False)),      # у демо термінали й розбір приміток нічого не роблять: вікно їх не показує
                "helper": facade.agents.helper_name() if facade.agents else None,
                "model": (paths.house("house-model", "structure", "areas")).is_dir(),
                "network": bool(getattr(facade, "network", None) and facade.network.configured()),
                "backups": facade.backups is not None, "jobs": bool(facade.jobs and facade.jobs.list())}

    async def home_get(_r):
        return _Json({**await run_in_threadpool(link.describe), "features": await run_in_threadpool(features)})

    async def home_find(_r):
        return _Json({"found": await run_in_threadpool(home_mod.find)})

    async def home_connect(r):
        """{"url", "token"?} — токен приймається лише з вікна застосунку, іде в сховище Windows і назад не повертається."""
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            if body.get("forget") is True:
                await run_in_threadpool(ha_login.cancel)
                await run_in_threadpool(link.forget)
                facade.journal.add(r.state.actor, "home.connect", True, "Home Assistant від'єднано")
            else:
                await run_in_threadpool(ha_login.cancel)
                info = await run_in_threadpool(link.connect, str(body.get("url") or ""), body.get("token") if isinstance(body.get("token"), str) else None)
                facade.journal.add(r.state.actor, "home.connect", True, f"Під'єднано Home Assistant {info['version']}")
                facade.run_engine_now("watchdog")
        except home_mod.HomeError as e:
            return _Json({"error": str(e)}, status_code=400)
        return await home_get(r)

    from ..ha_login import Login

    def _logged_in(actor: str, info: dict) -> None:
        facade.journal.add(actor, "home.connect", True, f"Під'єднано Home Assistant {info['version']}")
        facade.run_engine_now("watchdog")
    ha_login = Login(link, done=_logged_in)

    async def home_login(r):
        """{"url"} — відкрити вхід у браузері цього комп'ютера; {"cancel": true} — більше не чекати. GET — як справи."""
        if r.method == "GET":
            return _Json(ha_login.status())
        body = await _body(r)
        if body.get("cancel") is True:
            await run_in_threadpool(ha_login.cancel)
            return _Json(ha_login.status())
        try:
            return _Json(await run_in_threadpool(ha_login.start, str(body.get("url") or ""), lang_of(r), r.state.actor))
        except home_mod.HomeError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def profile_post(r):
        """Перенесення на інший комп'ютер (AH-218): export — файл під паролем; open — що у файлі; import — прийняти його
        ("rules": true — разом зі сталими дозволами агентам); cancel — передумали до перезапуску."""
        from ..profile import ProfileError
        b, what = await _body(r), r.path_params["what"]
        p = facade.profile
        fn = {"export": lambda: p.export(b.get("password"), r.state.actor), "open": lambda: p.preview(b.get("data"), b.get("password")),
              "import": lambda: p.bring(b.get("data"), b.get("password"), r.state.actor, b.get("rules") is True),
              "cancel": lambda: p.cancel(r.state.actor)}.get(what)
        if fn is None:
            return _Json({"error": "not found"}, status_code=404)
        try:
            return _Json(await run_in_threadpool(fn))
        except ProfileError as e:
            return _Json({"error": str(e)}, status_code=400)

    # ---- мережа (AH-181) ----
    async def _net(fn, *a):
        from ..network import NetError
        from ..routers import RouterError
        try:
            return _Json(await run_in_threadpool(fn, *a))
        except (NetError, RouterError) as e:
            return _Json({"error": str(e)}, status_code=400)

    async def _body(r) -> dict:
        try:
            b = await r.json()
        except ValueError:
            b = {}
        return b if isinstance(b, dict) else {}

    async def network_get(_r):
        return await _net(facade.network.describe)

    async def network_client(r):
        try:
            days = max(1.0, min(float(r.query_params.get("days", 3)), 14.0))
        except ValueError:
            days = 3.0
        return await _net(facade.network.diagnose, r.query_params.get("id", ""), days)

    async def network_find(_r):
        return await _net(lambda: {"found": facade.network.find()})

    async def network_set(r):
        """{"type","url","user","password"?,"id"?} або {"forget": id}. Лише з вікна: пароль іде у сховище Windows і назад не повертається."""
        b = await _body(r)

        def go():
            if b.get("forget"):
                name = facade.network.forget(str(b["forget"]))
                facade.journal.add(r.state.actor, "net.connect", True, f"Роутер «{name}» від'єднано")
            else:
                rec = facade.network.connect(str(b.get("type") or ""), str(b.get("url") or ""), str(b.get("user") or "").strip(),
                                             b.get("password") if isinstance(b.get("password"), str) else None, str(b["id"]) if b.get("id") else None)
                facade.journal.add(r.state.actor, "net.connect", True, f"Під'єднано роутер «{rec['name']}»")
            return {**facade.network.describe(), "features": features()}
        return await _net(go)

    async def network_reconnect(r):
        b = await _body(r)

        def go():
            clean = facade.network.plan("net_client_reconnect", {"client": str(b.get("client") or "")})[0]
            return {"result": facade.network.execute("net_client_reconnect", clean, r.state.actor)}
        return await _net(go)

    async def network_ignore(r):
        """«Обриви цього пристрою — не проблема» (AH-245): {"client", "ignore": bool, "comment"}; пояснення бачать і люди, і агенти."""
        b = await _body(r)
        on, comment = b.get("ignore", True), b.get("comment", "")
        if not isinstance(on, bool):
            return _Json({"error": "Параметр «ignore» — true або false."}, status_code=400)
        if not isinstance(comment, str):
            return _Json({"error": "Пояснення має бути текстом."}, status_code=400)

        def go():
            row = facade.network.ignore(str(b.get("client") or ""), on, comment, r.state.actor)
            # саме пояснення в журнал не йде: журнал перекладається, а текст людини перекладати не можна — воно є в картці
            facade.journal.add(r.state.actor, "network.ignore", True, f"Мережа: обриви «{row['name']}» більше не вважаються проблемою" if on else f"Мережа: «{row['name']}» знову під наглядом")
            return facade.network.describe()
        return await _net(go)

    async def security_get(_r):
        """Вартовий безпеки дому (AH-204): знахідки й те, чого перевірити не вдалося. Лише читання."""
        sec = getattr(facade, "security", None)
        return _Json(await run_in_threadpool(sec.describe) if sec else {"findings": [], "gaps": [], "at": None, "new": 0, "settle_days": 0})

    async def ha_changes_get(r):
        """Зміни автоматизацій, скриптів і сцен (AH-205); ?id= — одна зміна з текстом і тим, що зробить повернення."""
        from ..ha_changes import ChangesError
        if level_of(r) == "view":                       # тексти автоматизацій — не для пристрою «лише перегляд»
            return deny(i18n.tr(VIEW_ONLY, lang_of(r)), "view_only")
        log = getattr(facade, "ha_changes", None)
        if log is None:
            return _Json({"items": [], "more": 0, "since": None, "at": None, "ready": False, "error": ""})
        try:
            if r.query_params.get("id"):
                got = await run_in_threadpool(log.detail, r.query_params["id"])
                return JSONResponse(dict(got, why=i18n.tr(got["why"], lang_of(r))))      # самі тексти автоматизацій не перекладаємо
            return _Json(await run_in_threadpool(log.describe, (r.query_params.get("q") or "")[:80]))
        except ChangesError as e:
            return _Json({"error": str(e)}, status_code=404)

    async def ha_changes_restore(r):
        """{"id", "base"}: повернути текст, яким він був до цієї зміни. Рішення людини; агентам недоступне."""
        from ..ha_changes import ChangesError
        from ..ha_tools import HaToolError
        b = await _body(r)
        try:
            text = await run_in_threadpool(facade.ha_changes.restore, str(b.get("id") or ""), str(b.get("base") or ""), r.state.actor)
        except (ChangesError, HaToolError) as e:
            return _Json({"error": str(e)}, status_code=409)
        return _Json(dict(await run_in_threadpool(facade.ha_changes.describe), result=text))

    async def device_health_get(_r):
        """Здоров'я пристроїв (AH-208): батарейки з прогнозом, хто замовк, слабкі ланки Zigbee, що купити."""
        dev = getattr(facade, "device_health", None)
        return _Json(await run_in_threadpool(dev.describe) if dev else {"batteries": [], "silent": [], "links": [], "buy": [], "muted": [], "gaps": [], "at": None})

    async def device_health_set(r):
        """{"device", "type": "2×AAA"} — які батарейки; {"device", "muted": bool} — не нагадувати про пристрій. Рішення людини."""
        from ..device_health import DeviceError
        b = await _body(r)
        try:
            return _Json(await run_in_threadpool(facade.device_health.set, str(b.get("device") or ""), r.state.actor,
                                                 b["type"] if isinstance(b.get("type"), str) else None, b["muted"] if isinstance(b.get("muted"), bool) else None))
        except DeviceError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def security_known(r):
        """«Знаю цей пристрій»: {"device": mac | "all"}. Нічого не блокує й не дозволяє — лише прибирає знахідку."""
        from ..security import SecurityError
        b = await _body(r)
        try:
            return _Json(await run_in_threadpool(facade.security.know, str(b.get("device") or ""), r.state.actor))
        except SecurityError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def network_restart(r):
        """Перезапуск точки чи комутатора: {"router","device"}; лише з вікна, після введення назви."""
        b = await _body(r)
        return await _net(lambda: {"result": facade.network.restart_device(str(b.get("router") or ""), str(b.get("device") or ""), r.state.actor)})

    # ---- голос (AH-196) ----
    async def _voice(fn, *a):
        from ..voice import VoiceError
        try:
            return _Json(await run_in_threadpool(fn, *a))
        except VoiceError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def voice_get(_r):
        return await _voice(facade.voice.describe)

    async def voice_set(r):
        return await _voice(facade.voice.save, await _body(r), not lan)

    async def voice_turn_new(r):
        """Нове звернення: тіло audio/wav (запис) або JSON {text} чи {say}. Параметр device — назва комп'ютера."""
        device = r.query_params.get("device", "")
        if r.headers.get("content-type", "").startswith("audio/"):
            if int(r.headers.get("content-length") or 0) > 4 * 2**20 + 1024:
                return _Json({"error": "Запис задовгий."}, status_code=413)
            raw = await r.body()
            return await _voice(lambda: facade.voice.submit(device, r.state.actor, audio=raw).public())
        b = await _body(r)
        kw = {"say": str(b["say"])} if "say" in b else {"text": str(b.get("text") or "")}
        return await _voice(lambda: facade.voice.submit(str(b.get("device") or device), r.state.actor, speak=b.get("speak") is not False, **kw).public())

    async def voice_turn(r):
        wait = min(25.0, max(0.0, float(_num(r.query_params.get("wait"), 0))))
        return await _voice(facade.voice.turn, r.path_params["turn_id"], r.query_params.get("state"), wait)

    async def voice_audio(r):
        from starlette.responses import Response
        from ..voice import VoiceError
        try:
            raw, kind = facade.voice.audio(r.path_params["turn_id"])
        except VoiceError as e:
            return _Json({"error": str(e)}, status_code=404)
        return Response(raw, media_type=kind, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    # ---- майстер першого запуску (AH-183) ----
    # ---- що небезпечно вмикати (AH-256): список змінює лише людина; інструмента для агентів немає ----
    async def protect_get(_r):
        return _Json(await run_in_threadpool(facade.protect.describe))

    async def protect_set(r):
        """{"protect": [id або шаблон…], "release": [запис списку…], "repair": true?} — відмітити й зняти; щоразу позначає
        перегляд. repair — явна згода почати список заново, коли його файл не читається."""
        from ..protect import ProtectError
        b = await _body(r)
        if (b.get("release") or b.get("repair")) and level_of(r) != "full":      # зняти захист чи прийняти змінений список — розширити агентам права
            return deny(i18n.tr(FULL_ONLY, lang_of(r)), "full_only")

        def go():
            was_gone = facade.protect.vanished
            res = facade.protect.save(b.get("protect", []), b.get("release", []), r.state.actor, repair=b.get("repair") is True,
                                      digest=b.get("digest") if isinstance(b.get("digest"), str) else None)
            if res.get("accepted"):
                facade.journal.add(r.state.actor, "protect.repair", True, "Список захищеного від агентів, змінений не через Mozok, переглянуто й прийнято")
            if res["repaired"]:
                facade.journal.add(r.state.actor, "protect.repair", True, "Список захищеного від агентів почато заново: старий файл зник" if was_gone else
                                   "Список захищеного від агентів почато заново: старий файл не читався"
                                   + (f", його копія — {res['kept']}" if res["kept"] else ", а потім зник"))
            if res["added"]:
                facade.journal.add(r.state.actor, "protect.add", True, "Закрито від агентів: " + ", ".join(res["added"][:20])
                                   + (f" і ще {len(res['added']) - 20}" if len(res["added"]) > 20 else ""))
            if res["removed"]:
                facade.journal.add(r.state.actor, "protect.release", True, "Знято захист від агентів: " + ", ".join(res["removed"][:20])
                                   + (f" і ще {len(res['removed']) - 20}" if len(res["removed"]) > 20 else ""))
            if not res["added"] and not res["removed"] and not res["repaired"] and not res.get("accepted"):
                facade.journal.add(r.state.actor, "protect.review", True, "Список захищеного від агентів переглянуто без змін")
            return facade.protect.describe()
        try:
            return _Json(await run_in_threadpool(go))
        except ProtectError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def setup_get(r):
        d = await run_in_threadpool(facade.setup.describe)
        if level_of(r) != "full":            # назви антивірусів, місце на диску й порти — не для пристрою з рівнем «перегляд» чи «дії»
            d = {k: v for k, v in d.items() if k != "preflight"}
        return _Json(d)

    async def setup_post(r):
        """{"action", "params"?} або {"telegram": {…}}. Лише з вікна застосунку: натискання людини — це і є згода."""
        from ..onboarding import ERRORS
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            if isinstance(body.get("telegram"), dict):
                return _Json(await run_in_threadpool(facade.setup.telegram, body["telegram"], r.state.actor))
            p = body.get("params")
            if not getattr(facade, "agents_on", True) and str(body.get("action") or "") in AGENT_SETUP:
                return deny(i18n.tr(AGENTS_OFF, lang_of(r)), "agents_off")
            text = await run_in_threadpool(facade.setup.do, str(body.get("action") or ""), p if isinstance(p, dict) else {}, r.state.actor)
        except ERRORS as e:
            return _Json({"error": str(e)}, status_code=400)
        return _Json({**await run_in_threadpool(facade.setup.describe), "result": text})

    async def plugins_get(_r):
        return _Json(await run_in_threadpool(facade.plugins.describe))

    async def plugins_reset(r):
        """{"reset": true} — почати перелік увімкнених плагінів заново, коли його файл змінено не через Mozok чи він не читається."""
        from ..plugins import PluginError
        if (await _body(r)).get("reset") is not True:
            return _Json({"error": "reset: true"}, status_code=400)
        try:
            return _Json(await run_in_threadpool(facade.plugins.reset, r.state.actor))
        except PluginError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def plugins_set(r):
        from ..plugins import PluginError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or sum(isinstance(body.get(k), bool) for k in ("enabled", "trusted")) != 1:
            return _Json({"error": "enabled: true або false (або trusted: true чи false)"}, status_code=400)
        try:
            if isinstance(body.get("trusted"), bool):
                return _Json(await run_in_threadpool(facade.plugins.set_trusted, r.path_params["plugin_id"], body["trusted"], r.state.actor))
            return _Json(await run_in_threadpool(facade.plugins.set_enabled, r.path_params["plugin_id"], body["enabled"], r.state.actor))
        except PluginError as e:
            return _Json({"error": str(e)}, status_code=400)

    # ---- дані: модель будинку, колектор, база (AH-160) ----
    def _data(fn, *a, code=502):
        async def run():
            from ..data import DataError
            try:
                return _Json(await run_in_threadpool(fn, *a))
            except DataError as e:
                return _Json({"error": str(e)}, status_code=code)
        return run()

    async def vitals_get(_r):
        return _Json(await run_in_threadpool(facade.vitals.describe))

    async def data_model(_r):
        return await _data(facade.model.describe)

    async def data_entities(r):
        q = r.query_params
        return await _data(facade.model.entities, q.get("q", ""), q.get("zone", ""), q.get("role", ""), _num(q.get("limit"), 200))

    async def data_model_check(r):
        return await _data(facade.model.check, r.state.actor)

    async def data_model_regenerate(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not (isinstance(body, dict) and body.get("confirmed")):
            return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        return await _data(facade.model.regenerate, r.state.actor)

    async def data_collector(_r):
        return await _data(facade.behavior.collector)

    async def data_collector_pause(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not isinstance(body.get("paused"), bool):
            return _Json({"error": "paused: true|false"}, status_code=400)
        if body["paused"] and not body.get("confirmed"):
            return _Json({"error": "потрібне підтвердження", "needs_confirmation": True}, status_code=409)
        return await _data(facade.behavior.set_pause, body["paused"], r.state.actor, code=400)

    async def data_store(_r):
        return await _data(facade.behavior.store)

    async def data_slice(r):
        q = r.query_params
        return await _data(facade.behavior.slice, q.get("dimension", "role"), _num(q.get("hours"), 24),
                           q.get("zone", ""), q.get("role", ""), _num(q.get("top"), 20), code=400)

    async def data_heat(r):
        return await _data(facade.behavior.heat, _num(r.query_params.get("days"), 7))

    async def data_patterns(r):
        q = r.query_params
        return await _data(facade.behavior.patterns, _num(q.get("hours"), 168), q.get("automated") != "1", q.get("refresh") == "1")

    # ---- дані, AH-172: зона з пристроями, налаштування колектора, цілість і експорт бази ----
    async def data_zone(r):
        return await _data(facade.model.zone, r.query_params.get("id", ""), code=404)

    async def data_settings_get(_r):
        return await _data(facade.behavior.settings, code=400)

    async def data_settings_set(r):
        """{"patch": {roles?, extra_domains?, retention_days?, bands?} | {"reset": true}}. Прибирання ролі чи типу —
        "confirmed": true. Скорочення терміну зберігання — небезпечне: лише з вікна і "confirm" = новий термін цифрами.
        Без підтвердження — 409 з планом (що зміниться і що колектор згодом прибере)."""
        from ..data import DataError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            plan = await run_in_threadpool(facade.behavior.plan_settings, body.get("patch"))
            if plan["risk"] == "dangerous":
                if lan:
                    return deny(i18n.tr(LOCAL_ONLY, lang_of(r)), "local_only")
                if body.get("confirm") != str(plan["retention"]["now"]):
                    return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            elif plan["risk"] == "confirm" and not body.get("confirmed"):
                return _Json({"error": "потрібне підтвердження", "needs_confirmation": True, "plan": plan}, status_code=409)
            return _Json(await run_in_threadpool(facade.behavior.set_settings, body.get("patch"), r.state.actor, True))
        except DataError as e:
            return _Json({"error": str(e)}, status_code=400)

    async def data_verify(r):
        return await _data(facade.behavior.verify, r.state.actor, code=400)

    async def data_export(r):
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        return await _data(facade.behavior.export, _num(body.get("hours"), 24), str(body.get("zone") or ""), str(body.get("role") or ""),
                           str(body.get("format") or "csv"), r.state.actor, code=400)

    # ---- MCP по HTTP для агентів з інших комп'ютерів (лише мережевий порт; токен під'єднання) ----
    async def mcp_http(r):
        from .. import mcp_http as mh
        got = r.headers.get("authorization", "")
        link = await run_in_threadpool(facade.links.check, got[7:].strip() if got.lower().startswith("bearer ") else "",
                                       r.client.host if r.client else "")
        if link is None:
            return _Json({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        if r.method != "POST":                   # потоків і сеансів немає: лише запит → відповідь
            return PlainTextResponse("", status_code=405, headers={"Allow": "POST"})
        try:
            body = json.loads(await r.body())
        except ValueError:
            return _Json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
        actor = "mcp:" + link["name"]
        if isinstance(body, list):
            if not body or len(body) > 20:
                return _Json({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, status_code=400)
            out = [x for x in [await run_in_threadpool(mh.handle, facade.gateway, m, actor) for m in body] if x is not None]
            return _Json(out) if out else PlainTextResponse("", status_code=202)
        out = await run_in_threadpool(mh.handle, facade.gateway, body, actor)
        return _Json(out) if out is not None else PlainTextResponse("", status_code=202)

    # ---- під'єднання агентів з мережі: видати й відкликати (лише вікно застосунку) ----
    def links_info() -> dict:
        w = web.describe()
        bases = [*w["urls"], w["named_url"]]
        if web.plain_ok:      # Claude Code приймає https із нашим сертифікатом лише зі змінною NODE_EXTRA_CA_CERTS; де HTTP дозволено, лишаємо його
            bases = ["http://" + u.split("://", 1)[1] for u in bases]
        return {"links": facade.links.list(), "enabled": w["enabled"],
                "urls": [u + "/mcp" for u in bases], "tls": not web.plain_ok}

    async def links_get(_r):
        return _Json(await run_in_threadpool(links_info))

    async def links_post(r):
        from ..agent_gateway import GatewayError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        lid = r.path_params.get("link_id")
        try:
            if lid:
                if body.get("revoke") is not True:
                    return _Json({"error": "revoke: true"}, status_code=400)
                rec = await run_in_threadpool(facade.links.revoke, lid)
                facade.journal.add(r.state.actor, "mcp.link", True, f"Відкликано під'єднання агента «{rec['name']}»")
                return _Json(await run_in_threadpool(links_info))
            rec, tok = await run_in_threadpool(facade.links.create, body.get("name"))
        except KeyError:
            return _Json({"error": "unknown link"}, status_code=404)
        except GatewayError as e:
            return _Json({"error": str(e)}, status_code=400)
        facade.journal.add(r.state.actor, "mcp.link", True, f"Видано під'єднання агента «{rec['name']}»")
        # Токен віддається один раз — у цій відповіді; у журнал і лог не йде.
        return _Json(dict(await run_in_threadpool(links_info), created=rec, token=tok))

    # ---- сторонні сервери MCP ----
    async def mcp_get(r):
        from ..mcp_servers import McpError
        try:
            return _Json(await run_in_threadpool(facade.mcp.list, r.query_params.get("refresh") == "1"))
        except McpError as e:
            return _Json({"error": str(e)}, status_code=502)

    async def mcp_post(r):
        from ..mcp_servers import McpError
        try:
            body = await r.json()
        except ValueError:
            body = {}
        name = r.path_params.get("name")
        mcp = facade.mcp
        try:
            if name is None:
                done = await run_in_threadpool(mcp.add, body)
                facade.journal.add(r.state.actor, "mcp.add", True, f"Додано сервер MCP «{done['name']}»")
            elif body.get("remove"):
                await run_in_threadpool(mcp.remove, name)
                facade.journal.add(r.state.actor, "mcp.remove", True, f"Вилучено сервер MCP «{name}»")
            elif body.get("login"):
                await run_in_threadpool(mcp.login, name)
                facade.journal.add(r.state.actor, "mcp.login", True, f"Вхід на сервер MCP «{name}»")
            elif body.get("logout"):
                await run_in_threadpool(mcp.logout, name)
                facade.journal.add(r.state.actor, "mcp.logout", True, f"Вихід із сервера MCP «{name}»")
            elif isinstance(body.get("update"), dict):
                done = await run_in_threadpool(mcp.update, name, body["update"])
                if done["changed"]:
                    facade.journal.add(r.state.actor, "mcp.update", True, f"Змінено сервер MCP «{name}»")
            else:
                return _Json({"error": "remove, login, logout або update"}, status_code=400)
            return _Json(await run_in_threadpool(mcp.list, not body.get("login")))
        except McpError as e:
            return _Json({"error": str(e)}, status_code=400)

    api = [
        Route("/api/v1/errands", v1(errands_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/errands", v1(errands_post, "agents"), methods=["POST"]),
        Route("/api/v1/chats", v1(chats_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/memory", v1(memory_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/memory", v1(memory_post, "agents"), methods=["POST"]),
        Route("/api/v1/mentions", v1(mentions_get, "agents"), methods=["GET"]),      # підказка потрібна лише тому, хто може писати агентові
        Route("/api/v1/chats", v1(chats_new, "agents"), methods=["POST"]),
        Route("/api/v1/chats/about", v1(chats_about, "agents"), methods=["POST"]),
        Route("/api/v1/chats/search", v1(chats_search, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}/export", v1(chat_export, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}", v1(chat_view, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}", v1(chat_post, "agents"), methods=["POST"]),
        Route("/api/v1/chats/{chat_id}/files/{name}", v1(chat_file, "agents-read"), methods=["GET"]),
        Route("/api/v1/chats/{chat_id}/permission", chat_permission, methods=["POST"]),
        Route("/api/v1/agents", v1(agents_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/agents/log", v1(agents_log, "agents-read"), methods=["GET"]),
        Route("/api/v1/agents", v1(agents_open, "agents"), methods=["POST"]),
        Route("/api/v1/agents/{session_id}", v1(agent_post, "agents"), methods=["POST"]),
        WebSocketRoute("/api/v1/agents/{session_id}/io", agent_io),
        Route("/api/v1/approvals", v1(approvals_get), methods=["GET"]),
        Route("/api/v1/approvals/rules", v1(approval_rule_post, "agents"), methods=["POST"]),      # сталий дозвіл агентам — це вже про агентів
        Route("/api/v1/adapt", v1(adapt_get, "local"), methods=["GET"]),
        Route("/api/v1/adapt", v1(adapt_set, "local"), methods=["POST"]),
        Route("/api/v1/approvals/telegram", v1(approval_tg_get, "local"), methods=["GET"]),
        Route("/api/v1/approvals/telegram", v1(approval_tg_set, "local"), methods=["POST"]),
        Route("/api/v1/approvals/{approval_id}", v1(approval_post, "act"), methods=["POST"]),
        Route("/api/v1/mcp", v1(mcp_get, "agents-read"), methods=["GET"]),
        Route("/api/v1/mcp", v1(mcp_post, "agents"), methods=["POST"]),
        Route("/api/v1/mcp/{name:path}", v1(mcp_post, "agents"), methods=["POST"]),
        Route("/api/v1/state", v1(get_state)),
        Route("/api/v1/boot", v1(boot_get)),
        Route("/api/v1/actions", v1(get_actions)),
        Route("/api/v1/actions/{action_id}/run", v1(run_action, "act"), methods=["POST"]),
        Route("/api/v1/journal", v1(get_journal)),
        Route("/api/v1/incidents", v1(incidents_get)),
        Route("/api/v1/notifications/mute", v1(set_mute, "act"), methods=["POST"]),
        Route("/api/v1/jobs", v1(jobs_get)),
        Route("/api/v1/jobs/{job_id}", v1(job_post, "act"), methods=["POST"]),
        Route("/api/v1/jobs/{job_id}/log", v1(job_log)),
        Route("/api/v1/activity", v1(activity_get), methods=["GET"]),                 # AH-177
        Route("/api/v1/hold", v1(hold_set, "act"), methods=["POST"]),
        Route("/api/v1/shutdown", v1(shutdown_post, "local", unsigned=True), methods=["POST"]),
        Route("/api/v1/services", v1(services_get), methods=["GET"]),
        Route("/api/v1/services", v1(services_post, "act"), methods=["POST"]),
        Route("/api/v1/checks", v1(checks_get)),
        Route("/api/v1/checks/{check_id}", v1(check_set, "act"), methods=["POST"]),
        Route("/api/v1/notifications/telegram", v1(telegram_get, "local"), methods=["GET"]),
        Route("/api/v1/notifications/telegram", v1(telegram_set, "local"), methods=["POST"]),
        Route("/api/v1/vitals", v1(vitals_get), methods=["GET"]),
        Route("/api/v1/data/model", v1(data_model), methods=["GET"]),
        Route("/api/v1/data/model/entities", v1(data_entities), methods=["GET"]),
        Route("/api/v1/data/model/check", v1(data_model_check, "act"), methods=["POST"]),
        Route("/api/v1/data/model/regenerate", v1(data_model_regenerate, "act"), methods=["POST"]),
        Route("/api/v1/data/collector", v1(data_collector), methods=["GET"]),
        Route("/api/v1/data/collector/pause", v1(data_collector_pause, "act"), methods=["POST"]),
        Route("/api/v1/data/store", v1(data_store), methods=["GET"]),
        Route("/api/v1/data/slice", v1(data_slice), methods=["GET"]),
        Route("/api/v1/data/patterns", v1(data_patterns), methods=["GET"]),
        Route("/api/v1/data/heat", v1(data_heat), methods=["GET"]),
        Route("/api/v1/data/model/zone", v1(data_zone), methods=["GET"]),
        Route("/api/v1/data/collector/settings", v1(data_settings_get), methods=["GET"]),
        Route("/api/v1/data/collector/settings", v1(data_settings_set, "act"), methods=["POST"]),
        Route("/api/v1/data/store/verify", v1(data_verify, "act"), methods=["POST"]),
        Route("/api/v1/data/store/export", v1(data_export, "local"), methods=["POST"]),
        Route("/api/v1/ops", v1(ops_get), methods=["GET"]),
        Route("/api/v1/ops/targets", v1(ops_targets), methods=["GET"]),
        Route("/api/v1/ops", v1(ops_start, "act"), methods=["POST"]),
        Route("/api/v1/home", v1(home_get), methods=["GET"]),
        Route("/api/v1/home/find", v1(home_find, "local"), methods=["POST"]),
        Route("/api/v1/home", v1(home_connect, "local"), methods=["POST"]),
        Route("/api/v1/profile/{what}", v1(profile_post, "local"), methods=["POST"]),
        Route("/api/v1/home/login", v1(home_login, "local"), methods=["GET", "POST"]),
        Route("/api/v1/skills", v1(skills_get), methods=["GET"]),
        Route("/api/v1/skills", v1(skills_set, "local"), methods=["POST"]),
        Route("/api/v1/protect", v1(protect_get), methods=["GET"]),
        Route("/api/v1/protect", v1(protect_set, "act"), methods=["POST"]),
        Route("/api/v1/setup", v1(setup_get), methods=["GET"]),
        Route("/api/v1/setup", v1(setup_post, "local"), methods=["POST"]),
        Route("/api/v1/network", v1(network_get), methods=["GET"]),
        Route("/api/v1/network", v1(network_set, "local"), methods=["POST"]),
        Route("/api/v1/network/client", v1(network_client), methods=["GET"]),
        Route("/api/v1/network/find", v1(network_find, "local"), methods=["POST"]),
        Route("/api/v1/network/reconnect", v1(network_reconnect, "act"), methods=["POST"]),
        Route("/api/v1/network/restart", v1(network_restart, "local"), methods=["POST"]),
        Route("/api/v1/network/ignore", v1(network_ignore, "act"), methods=["POST"]),
        Route("/api/v1/security", v1(security_get), methods=["GET"]),
        Route("/api/v1/ha/changes", v1(ha_changes_get), methods=["GET"]),
        Route("/api/v1/ha/changes/restore", v1(ha_changes_restore, "act"), methods=["POST"]),
        Route("/api/v1/devices", v1(device_health_get), methods=["GET"]),
        Route("/api/v1/devices", v1(device_health_set, "act"), methods=["POST"]),
        Route("/api/v1/security/known", v1(security_known, "act"), methods=["POST"]),
        Route("/api/v1/voice", v1(voice_get), methods=["GET"]),
        Route("/api/v1/voice", v1(voice_set, "act"), methods=["POST"]),
        Route("/api/v1/voice/turn", v1(voice_turn_new, "agents"), methods=["POST"]),      # звернення голосом — це хід агента
        Route("/api/v1/voice/turn/{turn_id}", v1(voice_turn, "agents"), methods=["GET"]),
        Route("/api/v1/voice/turn/{turn_id}/audio", v1(voice_audio, "agents"), methods=["GET"]),
        Route("/api/v1/plugins", v1(plugins_get), methods=["GET"]),
        Route("/api/v1/plugins", v1(plugins_reset, "local"), methods=["POST"]),
        Route("/api/v1/plugins/{plugin_id}", v1(plugins_set, "local"), methods=["POST"]),
        Route("/api/v1/updates", v1(updates_get), methods=["GET"]),
        Route("/api/v1/updates/notes", v1(updates_notes), methods=["GET"]),
        Route("/api/v1/updates/review", v1(updates_review, "agents"), methods=["POST"]),      # розбір приміток запускає хід агента
        Route("/api/v1/backups", v1(backups_get), methods=["GET"]),
        Route("/api/v1/backups", v1(backups_set, "act"), methods=["POST"]),
        Route("/api/v1/backups/snapshots", v1(backups_snapshots), methods=["GET"]),
        Route("/api/v1/backups/restore", v1(backups_restore, "local"), methods=["POST"]),
        Route("/api/v1/backups/archives", v1(backups_archives), methods=["GET"]),
        Route("/api/v1/agent-links", v1(links_get, "local"), methods=["GET"]),
        Route("/api/v1/agent-links", v1(links_post, "local"), methods=["POST"]),
        Route("/api/v1/agent-links/{link_id}", v1(links_post, "local"), methods=["POST"]),
        Route("/api/v1/web", v1(web_get, "local"), methods=["GET"]),
        Route("/api/v1/web", v1(web_set, "local"), methods=["POST"]),
        Route("/api/v1/web/code", v1(web_code, "local"), methods=["POST"]),
        Route("/api/v1/web/sessions/{session_id}", v1(web_session, "local"), methods=["POST"]),
        WebSocketRoute("/api/v1/events", events),
    ]
    if lan:
        async def no_ui(_r):
            return PlainTextResponse("Mozok: інтерфейс не зібрано (немає теки зі сторінками).", status_code=503)
        routes = [
            Route("/api/v1/web/pair", web_pair, methods=["POST"]),
            Route("/api/v1/web/hello", web_hello, methods=["GET"]),
            Route(web_tls.CA_PATH, web_ca, methods=["GET"]),
            Route("/api/v1/web/me", web_me),
            Route("/api/v1/web/logout", web_logout, methods=["POST"]),
            *web_push.routes(facade, session_of, lang_of), *ha_link.routes(facade, session_of, lang_of),
            Route("/mcp", mcp_http, methods=["GET", "POST", "DELETE"]),
            *api,
            Mount("/", StaticFiles(directory=static_dir, html=True))
            if static_dir and (static_dir / "index.html").is_file() else Route("/", no_ui),
        ]
        ui = bool(static_dir and (static_dir / "index.html").is_file())
        return Starlette(routes=routes, middleware=[Middleware(_LanGuard, plain_ok=lambda: getattr(web, "plain_ok", True))] + (
            [Middleware(_PageHeaders, index=static_dir / "index.html")] if ui else []))
    routes = [
        Route("/health", health), Route("/status", v0(status)), Route("/telemetry", v0(telemetry)),
        Route("/behavior", v0(behavior)), Route("/behavior/summary", v0(behavior_summary)),
        Route("/patterns", v0(patterns)), Route("/patterns/report", v0(patterns_report)),
        Route("/api/agent/tools", agent_tools), Route("/api/agent/call", agent_call, methods=["POST"]),
        Route("/api/agent/mcp", agent_mcp, methods=["POST"]),
        *api,
    ]
    return Starlette(routes=routes, middleware=[Middleware(_LocalGuard), Middleware(
        CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"],
        allow_headers=["authorization", "content-type", owner_mod.HEADER])])


class HttpApi:
    def __init__(self, facade: ServiceFacade, log, host="127.0.0.1", port=8787, static_dir=None, open_read: float = 0.0):
        self.open_read = open_read            # до якого часу маршрути читання ще приймають запит без токена (AH-255)
        self.facade = facade
        self.log = log
        self.host = host
        self.port = port
        self.static_dir = pathlib.Path(static_dir) if static_dir else None

    async def _lan_loop(self, stop: asyncio.Event, token: str):
        """Мережевий порт піднімається й закривається за налаштуванням, без перезапуску ядра."""
        web = self.facade.web
        server = task = finder = None
        port = None
        failed = None      # (порт, час) останньої невдалої спроби зайняти порт
        clock, tls_at, maker = asyncio.get_running_loop().time, 0.0, None

        async def close():
            nonlocal server, task, port, finder
            if finder is not None:
                finder.close()
                finder = None
            if server is not None:
                server.should_exit = True
                await asyncio.gather(task, return_exceptions=True)
                self.log.info("доступ із мережі: порт %s закрито", port[0])
            server = task = port = None
            web.listening = False

        try:
            while not stop.is_set():
                want = (web.port, web.plain_ok) if web.enabled else None      # заборонили HTTP — відкриті без шифрування канали теж закриваємо
                tls = web.tls
                if want is not None and tls is not None:
                    # Окремий фоновий потік: сховище паролів може мовчати довго, а ні порт із дозволеним HTTP, ні зупинка ядра
                    # на нього не чекають. Адреса комп'ютера могла змінитись, сертифікат — добігти кінця, тож питаємо знову й знову.
                    if clock() >= tls_at and (maker is None or not maker.is_alive()):
                        maker = threading.Thread(target=tls.ensure, name="web-tls", daemon=True)
                        maker.start()
                        tls_at = clock() + 15
                        for _ in range(60 if port is None else 0):      # перше відкриття: зазвичай це частки секунди
                            if not maker.is_alive():
                                break
                            await asyncio.sleep(0.05)
                    notes, tls.notes = tls.notes, []
                    for action, ok, text in notes:
                        self.facade.journal.add("mozok", action, ok, text)
                if task is not None and task.done():
                    self.log.error("доступ із мережі: сервер зупинився: %r", task.exception())
                    server = task = port = None
                    web.listening = False
                    if finder is not None:
                        finder.close()
                        finder = None
                if want != port:
                    await close()
                    if want is not None and not (failed and failed[0] == want
                                                 and asyncio.get_running_loop().time() - failed[1] < 30):
                        try:
                            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                            sock.bind(("0.0.0.0", want[0]))
                        except OSError as e:
                            sock.close()
                            failed = (want, asyncio.get_running_loop().time())
                            web.listen_error = f"Порт {want[0]} зайнятий іншою програмою."
                            self.log.warning("доступ із мережі: порт %s не відкрито: %r", want[0], e)
                        else:
                            failed = None
                            web.listen_error = ""
                            app = build_app(self.facade, token, lan=True, static_dir=self.static_dir)
                            server = uvicorn.Server(uvicorn.Config(
                                app, log_config=None, access_log=False, lifespan="off",
                                http=web_tls.doorman(tls) if tls is not None else "auto",
                                ws="websockets-sansio", server_header=False, proxy_headers=False))
                            task = asyncio.create_task(server.serve(sockets=[sock]))
                            port = want
                            web.listening = True
                            self.log.info("доступ із мережі: %s://<адреса цього ПК>:%s (інтерфейс: %s)",
                                          "https" if tls is not None and tls.context else "http", want[0], self.static_dir)
                            try:
                                finder = await discovery.start(want[0], tls=lambda: web.tls is not None and web.tls.context is not None)
                            except OSError as e:      # без пошуку клієнт під'єднується за адресою
                                self.log.warning("пошук у мережі не працює: %r", e)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
        finally:
            await close()

    async def serve(self, stop: asyncio.Event):
        open_read = self.open_read
        token = load_token()
        if open_read > time.time():
            self.log.info("маршрути читання стану ще приймають запити без токена до %s (перехідний період)",
                          time.strftime("%d.%m.%Y %H:%M", time.localtime(open_read)))
        if not OWNER_KEY:
            self.log.warning("ядро запущено без оболонки Mozok: ключа власника немає, зміни приймаються за самим токеном із файлу")
        app = build_app(self.facade, token, open_read=open_read, log=self.log)
        lan_task = asyncio.create_task(self._lan_loop(stop, token))
        server = uvicorn.Server(uvicorn.Config(
            app, host=self.host, port=self.port, log_config=None, access_log=False,
            lifespan="off", ws="websockets-sansio"))
        self.log.info("HTTP-адаптер на http://%s:%s (v0 читання + /api/v1 з токеном, WebSocket)",
                      self.host, self.port)
        task = asyncio.create_task(server.serve())
        stopper = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait({task, stopper}, return_when=asyncio.FIRST_COMPLETED)
            if task.done() and task.exception():
                self.log.error("HTTP-адаптер упав: %r", task.exception())
        finally:
            server.should_exit = True
            stopper.cancel()
            await asyncio.gather(task, lan_task, return_exceptions=True)
            self.log.info("HTTP-адаптер зупинено")
