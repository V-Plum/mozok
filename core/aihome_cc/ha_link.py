"""Місток для інтеграції Home Assistant (AH-186): `integrations/home-assistant` на боці HA, цей модуль — на боці Mozok.

Інтеграція — звичайний під'єднаний пристрій мережевого порту: код із вікна, рівень, відкликання, TLS із сертифікатом
установки. Нового входу немає; тут лише три речі, яких сторінці не треба:

  * оголошення mDNS `_mozok._tcp`, доки порт відкритий: HA сам пропонує під'єднати Mozok;
  * канал `/api/v1/ha/events` — короткий підсумок (не весь стан сторінки) і, головне, прощання: перед завершенням ядро
    каже, чи його вимкнули свідомо, чи воно зараз повернеться. Без прощання HA вважає, що Mozok зник;
  * `/api/v1/ha/info` — хто це: сталий id установки, версія, рівень пристрою.

Що видно в підсумку, вирішує рівень пристрою (state.trim), як і на сторінці.
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import socket
import threading

from . import __version__, i18n, paths
from . import state as state_mod

SERVICE = "_mozok._tcp.local."
API = 1                   # договір з інтеграцією: старіша інтеграція нових полів не помітить, несумісна зміна — нове число
TICK, STATE_SEC, PING_SEC = 0.25, 5.0, 20.0
SHOWN = 20                # скільки проблем називаємо
ADVERT_SEC = 5.0


def install_id(home=None) -> str:
    """Сталий id цієї установки: HA впізнає її за новою адресою. З нього не дізнатись ні імені, ні шляху."""
    return hashlib.sha256(f"mozok-ha:{socket.gethostname().lower()}:{str(home or paths.DATA).lower()}".encode("utf-8")).hexdigest()[:16]


def summary(facade, level: str, lang: str = "uk") -> dict:
    """Стан Mozok коротко — для сутностей HA."""
    st = i18n.localize(state_mod.trim(state_mod.build(facade), level), lang)
    bad = [i for g in st["groups"] for i in g["items"] if i["state"] in ("warn", "crit") and not i.get("paused")]
    return {"type": "state", "state": st["state"], "problems": len(bad), "titles": [i["title"] for i in bad[:SHOWN]],
            "waiting": sum(1 for i in st["inbox"] if i["kind"] in ("approval", "ask")), "mute": st["mute"], "level": level,
            "mqtt": bool(facade.config.get("mqtt.enabled", False)), "version": __version__}


def routes(facade, session_of, lang_of) -> list:
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route, WebSocketRoute
    from starlette.websockets import WebSocketDisconnect

    async def info(r):
        sess = session_of(r)
        if sess is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse({"api": API, "id": install_id(), "name": socket.gethostname(), "version": __version__, "level": sess["level"],
                             "mqtt": bool(facade.config.get("mqtt.enabled", False))})

    async def events(ws):
        if session_of(ws) is None:
            await ws.close(code=4401)
            return
        await ws.accept()
        lang, clock = lang_of(ws), asyncio.get_running_loop().time
        gone = asyncio.create_task(_drain(ws))           # інтеграція нічого не шле: читаємо, лише щоб помітити розрив
        last, next_state, sent = None, 0.0, clock()
        try:
            while not gone.done():
                closing = getattr(facade.lifecycle, "closing", None)
                if closing:
                    await ws.send_text(json.dumps({"type": "bye", "state": closing}))
                    await ws.close(code=1001)
                    return
                if clock() >= next_state:
                    sess = session_of(ws)
                    if sess is None:                     # відкликали або доступ вимкнено
                        await ws.close(code=4401)
                        return
                    next_state = clock() + STATE_SEC
                    text = json.dumps(await run_in_threadpool(summary, facade, sess["level"], lang), ensure_ascii=False, sort_keys=True)
                    if text != last:
                        last, sent = text, clock()
                        await ws.send_text(text)
                    elif clock() - sent >= PING_SEC:
                        sent = clock()
                        await ws.send_text('{"type": "ping"}')
                await asyncio.sleep(TICK)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            gone.cancel()

    async def _drain(ws):
        try:
            while (await ws.receive()).get("type") != "websocket.disconnect":
                pass
        except (WebSocketDisconnect, RuntimeError):
            pass

    return [Route("/api/v1/ha/info", info, methods=["GET"]), WebSocketRoute("/api/v1/ha/events", events)]


class Advert:
    """Оголошення mDNS, доки мережевий порт відкритий і шифрований (інтеграція ходить лише по TLS)."""

    def __init__(self, web, log, addresses, make=None, period: float = ADVERT_SEC):
        self.web, self.log, self._addresses, self._make, self.period = web, log, addresses, make or self._zeroconf, period
        self._stop = threading.Event()
        self._zc = None
        self._thread = None
        self._shown: tuple | None = None
        self._failed = False

    @staticmethod
    def _zeroconf():
        from zeroconf import Zeroconf
        return Zeroconf()

    def _want(self) -> tuple | None:
        tls = self.web.tls
        if not (self.web.listening and tls is not None and tls.context is not None):
            return None
        ips = tuple(sorted(self._addresses()))
        return (self.web.port, ips) if ips else None

    def tick(self) -> None:
        want = self._want()
        if want == self._shown:
            return
        self._drop()
        if want is None:
            return
        from zeroconf import ServiceInfo
        name = socket.gethostname()
        try:
            self._zc = self._make()
            label = name.replace(".", "-")[:40]
            self._zc.register_service(ServiceInfo(SERVICE, f"Mozok {label} {install_id()[:4]}.{SERVICE}", port=want[0],
                                                  addresses=[socket.inet_aton(ip) for ip in want[1]], server=f"mozok-{install_id()}.local.",
                                                  properties={"id": install_id(), "name": name, "api": str(API)}))
            self._shown, self._failed = want, False
        except Exception as e:                   # noqa: BLE001 — без оголошення Mozok під'єднують за адресою
            if not self._failed:
                self.log.info("оголошення для Home Assistant не працює: %s", type(e).__name__)
            self._failed = True
            self._drop()

    def _drop(self) -> None:
        zc, self._zc, self._shown = self._zc, None, None
        if zc is not None:
            try:
                zc.close()
            except Exception:                    # noqa: BLE001
                pass

    def _loop(self) -> None:
        while not self._stop.wait(self.period):
            try:
                self.tick()
            except Exception as e:               # noqa: BLE001
                self.log.info("оголошення для Home Assistant: %r", e)
        self._drop()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="ha-advert", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.5)
