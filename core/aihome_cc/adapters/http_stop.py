"""Зупинка сервера uvicorn за обмежений час і помилки циклу asyncio — у журнал ядра (AH-339).

Сам uvicorn чекає без межі, доки скінчиться кожне з'єднання й кожна задача, а asyncio — доки від сервера відчепиться кожне
з'єднання. Одне, що не відчепилось, лишало мережевий порт закритим назавжди: заборонили HTTP — і замість https не
відкривалось нічого. Тому даємо час, а решту обриваємо.
"""
from __future__ import annotations
import asyncio
import pathlib
import sys
import time
import traceback

GRACE = 5.0             # секунд на те, щоб сторінки й термінали закрились самі
HURRY = 1.0             # …і скільки, коли зупиняється саме ядро: lifecycle.EXIT_BUDGET — 4,5 с на все
TAIL = 2.0              # обірвані запити дописують те, що вже почали (запис іде в окремому потоці), і рядок журналу


def _chain(co) -> str:
    """Де чекає корутина: наші функції дорогою й остання. Лише назви — без адрес і даних."""
    names, last = [], "?"
    while co is not None and len(names) < 20:
        code = getattr(co, "cr_code", None) or getattr(co, "gi_code", None) or getattr(co, "ag_code", None)
        if code is None:
            break
        last = code.co_qualname
        if "aihome_cc" in code.co_filename or not ("site-packages" in code.co_filename or code.co_filename.startswith((sys.base_prefix, "<"))):
            names.append(last.replace(".<locals>", ""))
        co = getattr(co, "cr_await", None) or getattr(co, "gi_yieldfrom", None) or getattr(co, "ag_await", None)
    return " → ".join([*names[-3:], last][-4:])


def _what(server) -> str:
    st = server.server_state
    names = [type(c).__name__ for c in st.connections] + [_chain(t.get_coro()) for t in st.tasks]
    return ", ".join(names[:10]) or "з'єднання, яких сервер уже не бачить"


def _quiet(log, fn, *a):
    """Один крок обриву: його збій не має зупинити решту."""
    try:
        return fn(*a)
    except Exception as e:                       # noqa: BLE001
        log.warning("зупинка веб-сервера: %s", brief(e))


async def _cut(server, log, stop) -> None:
    for c in list(server.server_state.connections):
        transport = getattr(c, "transport", None) or getattr(c, "_transport", None)
        if transport is not None:
            _quiet(log, transport.abort)
    for s in getattr(server, "servers", []):
        if hasattr(s, "abort_clients"):          # Python 3.13+
            _quiet(log, s.abort_clients)
    tasks = {t for t in server.server_state.tasks if not t.done()}
    end = time.monotonic() + TAIL
    while tasks and time.monotonic() < end and not all(t.done() for t in tasks):
        if stop is not None and stop.is_set():
            end = min(end, time.monotonic() + 0.5)
            stop = None
        await asyncio.wait(tasks, timeout=0.1)
    server.force_exit = True
    for t in tasks:
        t.cancel()


async def halt(server, task, log, stop: asyncio.Event | None = None, grace: float = GRACE) -> None:
    """Зупинити server, який веде task. Повертається завжди: щонайбільше за grace і ще кілька секунд; коли зупиняється
    ядро (stop) — за три. Після нього жодне з'єднання старого сервера не живе."""
    server.should_exit = True
    st, started, empty, hurry = server.server_state, time.monotonic(), None, None
    while not task.done():
        now = time.monotonic()
        if stop is not None and stop.is_set() and hurry is None:
            hurry = now
        empty = (empty or now) if not st.connections and not st.tasks else None
        # Чекати вже нікого, а сервер не скінчився: він рахує з'єднання, якого немає.
        if now - started >= grace or hurry is not None and now - hurry >= HURRY or empty is not None and now - empty >= HURRY:
            break
        await asyncio.wait({task}, timeout=0.1)
    for s in getattr(server, "servers", []):     # помер, не дійшовши до зупинки, — порт досі слухав би
        _quiet(log, s.close)
    failed = task.exception() if task.done() and not task.cancelled() else None
    if failed is not None:
        log.warning("веб-сервер зупинився з помилкою: %s", brief(failed))
    if not task.done() or st.connections or st.tasks:      # помилка посеред зупинки лишає решту з'єднань живими
        log.warning("веб-сервер не закрився сам, обриваю: %s", _quiet(log, _what, server))
        await _cut(server, log, stop)
        if not task.done():
            await asyncio.wait({task}, timeout=0.5)
        if not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=0.5)
        if task.done() and not task.cancelled():
            task.exception()                     # прочитано: asyncio не нарікатиме, що помилку ніхто не побачив


def brief(e) -> str:
    """Помилка без її тексту: у ньому буває те, що надіслав клієнт, — разом із cookie. Тип, номер і місця в коді."""
    if not isinstance(e, BaseException):
        return "без винятку"
    num = (getattr(e, "winerror", None) or e.errno) if isinstance(e, OSError) else None
    at = [f"{pathlib.PurePath(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_tb(e.__traceback__)[-4:]]
    return type(e).__name__ + (f" {num}" if num else "") + (f" ({' → '.join(at)})" if at else "")


def loop_errors(loop, log, every: float = 600.0, most: int = 20) -> None:
    """Помилки самого циклу — у журнал ядра: pythonw не має куди їх друкувати. За every секунд — кожна раз і не більше за most усіх:
    викликати їх може й чужий пристрій у мережі."""
    told: set[str] = set()
    since = time.monotonic()

    def on_error(_loop, ctx):
        nonlocal since
        if time.monotonic() - since >= every:
            told.clear()
            since = time.monotonic()
        e = ctx.get("exception")
        text = brief(e) if e is not None else str(ctx.get("message") or "")[:80]      # без винятку це слова самого asyncio
        if text not in told and len(told) < most:
            told.add(text)
            log.warning("цикл asyncio: %s", text)
    loop.set_exception_handler(on_error)
