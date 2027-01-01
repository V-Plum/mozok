"""Зупинка сервера uvicorn за обмежений час (AH-339).

Сам uvicorn чекає без межі, доки скінчиться кожне з'єднання й кожна задача. Одна, що не скінчилась, лишала мережевий порт
закритим назавжди: заборонили HTTP — і замість https не відкривалось нічого. Тому даємо час, а решту обриваємо.
"""
from __future__ import annotations
import asyncio

GRACE = 5.0             # секунд на те, щоб сторінки й термінали закрились самі


def _what(server) -> str:
    """Хто тримав сервер — для журналу ядра: лише назви, без адрес і даних."""
    st = server.server_state
    names = [type(c).__name__ for c in st.connections]
    for t in st.tasks:
        co, at = t.get_coro(), t.get_stack(limit=1)
        names.append(getattr(co, "__qualname__", type(co).__name__) + (f" (рядок {at[0].f_lineno})" if at else ""))
    return ", ".join(names[:10]) or "з'єднання, яких сервер уже не бачить"


def _cut(server) -> None:
    server.force_exit = True
    for c in list(server.server_state.connections):
        transport = getattr(c, "transport", None) or getattr(c, "_transport", None)
        if transport is not None:
            transport.abort()
    for t in list(server.server_state.tasks):
        t.cancel()
    for s in getattr(server, "servers", []):
        if hasattr(s, "abort_clients"):          # Python 3.13+
            s.abort_clients()


async def halt(server, task, log, grace: float = GRACE) -> None:
    """Зупинити server, який веде task. Повертається завжди: щонайбільше за grace і ще кілька секунд."""
    server.should_exit = True
    await asyncio.wait({task}, timeout=grace)
    if not task.done():
        log.warning("веб-сервер не зупинився за %s с, обриваю: %s", round(grace), _what(server))
        _cut(server)
        await asyncio.wait({task}, timeout=2)
    if not task.done():
        task.cancel()
        await asyncio.wait({task}, timeout=2)
    if task.done() and not task.cancelled():
        task.exception()                         # прочитано: asyncio не нарікатиме, що помилку ніхто не побачив
