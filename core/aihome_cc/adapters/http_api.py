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
import os
import time
import pathlib
import secrets
import socket
import threading

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import OWNER_KEY, owner as owner_mod, paths
from .. import discovery
from ..systemd_sockets import Parked, held, tcp_ports
from .. import state as state_mod
from ..facade import ServiceFacade
from .. import ha_link, web_push, web_tls
from . import (http_agents, http_approvals, http_backups, http_board, http_chats, http_data, http_home, http_mcp, http_network, http_overview, http_owner, http_read, http_roles, http_setup, http_web)
from .http_shared import shared
from .http_agents import _FromChat
from .http_stop import brief, halt, loop_errors
from .http_base import AGENT_SETUP, AGENT_WRITES, COOKIE, COOKIE_TLS, FULL_ONLY, NO_AGENTS, OPEN_READ_DAYS, ORIGINS, agent_path
from .http_guard import _LanGuard, _LocalGuard, _PageHeaders, local_host_ok, page_csp

TOKEN_FILE = paths.STATE / "api_token"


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
    g = shared(facade, token, lan, static_dir, owner, open_read, log)
    web = facade.web
    api = [route for section in (http_chats, http_roles, http_board, http_agents, http_mcp, http_approvals, http_overview, http_data,
                                 http_home, http_setup, http_network, http_backups, http_web)
           for route in section.routes(facade, g)]
    if lan:
        async def no_ui(_r):
            return PlainTextResponse("Mozok: інтерфейс не зібрано (немає теки зі сторінками).", status_code=503)
        routes = [
            *http_web.device_routes(facade, g), *http_owner.device_routes(facade, g),
            *web_push.routes(facade, g.session_of, g.lang_of), *ha_link.routes(facade, g.session_of, g.lang_of),
            *http_agents.mcp_routes(facade, g),
            *api,
            Mount("/", StaticFiles(directory=static_dir, html=True))
            if static_dir and (static_dir / "index.html").is_file() else Route("/", no_ui),
        ]
        ui = bool(static_dir and (static_dir / "index.html").is_file())
        return Starlette(routes=routes, middleware=[Middleware(_LanGuard, plain_ok=lambda: getattr(web, "plain_ok", True))] + (
            [Middleware(_PageHeaders, index=static_dir / "index.html")] if ui else []))
    routes = [
        *http_read.health_routes(facade, g), *http_agents.tool_routes(facade, g),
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
        told = ""
        failed = None      # (порт, час) останньої невдалої спроби зайняти порт
        parked = Parked()  # порт, який тримає systemd, поки доступу з мережі немає
        clock, tls_at, maker = asyncio.get_running_loop().time, 0.0, None

        async def close():
            nonlocal server, task, port, finder
            web.listening = web.near_up = False              # одразу: доки старий сервер дозакривається, вікно не каже «увімкнено»
            was, server, task, port, finder = (server, task, port, finder), None, None, None, None
            if was[3] is not None:
                try:
                    was[3].close()
                except Exception as e:             # noqa: BLE001
                    self.log.warning("пошук у мережі не закрився: %r", e)
            if was[0] is not None:
                await halt(was[0], was[1], self.log, stop)
                self.log.info("доступ із мережі: порт %s закрито", was[2][0])

        try:
            while not stop.is_set():
                pause = 1.0
                try:
                    # Заборонили HTTP або вимкнули доступ — відкриті канали теж закриваємо.
                    lan = web.enabled
                    want = (web.port, web.plain_ok, lan) if lan or (web.near and web.tls is not None) else None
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
                            try:
                                self.facade.journal.add("mozok", action, ok, text)
                            except Exception as e:      # noqa: BLE001 — журнал не має закрити порт
                                self.log.warning("шифрування: запис у журнал не вдався: %s", brief(e))
                    if task is not None and task.done():
                        self.log.error("доступ із мережі: сервер зупинився: %r", "скасовано" if task.cancelled() else task.exception())
                        await close()      # з'єднання зупиненого сервера живуть і без нього
                    if want != port:
                        if port is not None:
                            await close()
                            continue          # доки закривали, налаштування могли змінитись, а ядро — почати зупинку
                        if want is not None and not (failed and failed[0] == want
                                                     and asyncio.get_running_loop().time() - failed[1] < 30):
                            await parked.only(tcp_ports() - {self.port, want[0]})
                            socks = held(want[0])
                            try:
                                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                                if os.name != "nt":      # інакше порт, який щойно закрили, Linux тримає ще хвилину; у Windows ця позначка пустила б на порт і чужу програму
                                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                                if socks:
                                    sock.close()
                                else:
                                    sock.bind(("0.0.0.0", want[0]))
                                    socks = [sock]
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
                                    http=web_tls.doorman(tls, lets_in=web.lets_in) if tls is not None else "auto",
                                    ws="websockets-sansio", server_header=False, proxy_headers=False))
                                task = asyncio.create_task(server.serve(sockets=socks))
                                port = want
                                web.listening, web.near_up = lan, True
                                if not lan:
                                    self.log.info("порт %s приймає лише цей комп'ютер: доступ із мережі вимкнено", want[0])
                                    continue
                                self.log.info("доступ із мережі: %s://<адреса цього ПК>:%s (інтерфейс: %s)",
                                              "https" if tls is not None and tls.context else "http", want[0], self.static_dir)
                                try:
                                    finder = await discovery.start(want[0], tls=lambda: web.tls is not None and web.tls.context is not None)
                                except Exception as e:      # noqa: BLE001 — без пошуку клієнт під'єднується за адресою
                                    self.log.warning("пошук у мережі не працює: %r", e)
                    if task is None:
                        await parked.only(tcp_ports() - {self.port})
                except Exception as e:      # noqa: BLE001 — один збій не має назавжди лишити порт закритим (AH-339)
                    if brief(e) != told:            # та сама щоразу — один рядок
                        told = brief(e)
                        self.log.error("доступ із мережі: %s, пробую ще", told)
                    await close()
                    pause = 5.0
                else:
                    told = ""
                try:
                    await asyncio.wait_for(stop.wait(), timeout=pause)
                except asyncio.TimeoutError:
                    pass
        finally:
            await close()
            await parked.only(set())

    async def serve(self, stop: asyncio.Event):
        open_read = self.open_read
        loop_errors(asyncio.get_running_loop(), self.log)
        token = load_token()
        if open_read > time.time():
            self.log.info("маршрути читання стану ще приймають запити без токена до %s (перехідний період)",
                          time.strftime("%d.%m.%Y %H:%M", time.localtime(open_read)))
        if held(self.port, families=(socket.AF_INET,)) and not held(self.port, families=(socket.AF_INET6,)):
            self.log.warning("systemd не тримає портів Mozok по IPv6 (mozok-ipv6.socket): якщо IPv6 тут є, їх може зайняти інша програма")
        if owner_mod.closed(OWNER_KEY):
            self.log.info("порт %s лише для читання: зміни — з браузера власника на мережевому порту", self.port)
        elif not OWNER_KEY:
            self.log.warning("ядро запущено без оболонки Mozok: ключа власника немає, зміни приймаються за самим токеном із файлу")
        app = build_app(self.facade, token, open_read=open_read, log=self.log)
        lan_task = asyncio.create_task(self._lan_loop(stop, token))
        server = uvicorn.Server(uvicorn.Config(
            app, host=self.host, port=self.port, log_config=None, access_log=False,
            lifespan="off", ws="websockets-sansio"))
        self.log.info("HTTP-адаптер на http://%s:%s (v0 читання + /api/v1 з токеном, WebSocket)",
                      self.host, self.port)
        task = asyncio.create_task(server.serve(sockets=held(self.port) or None))
        stopper = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait({task, stopper}, return_when=asyncio.FIRST_COMPLETED)
            if task.done() and task.exception():
                self.log.error("HTTP-адаптер упав: %r", task.exception())
        finally:
            stopper.cancel()
            await asyncio.gather(halt(server, task, self.log, stop), lan_task, return_exceptions=True)
            self.log.info("HTTP-адаптер зупинено")
