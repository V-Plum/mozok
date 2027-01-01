"""Зупинка веб-сервера за обмежений час (AH-339): python tests/test_http_stop.py"""
import _env      # noqa: F401
import asyncio, logging, socket, sys, time

import uvicorn
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from aihome_cc.adapters import http_stop

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)


class Log:
    def __init__(s): s.rows = []
    def warning(s, f, *a): s.rows.append(f % a)


async def hello(_r): return PlainTextResponse("ok")
async def never(_r): await asyncio.Event().wait()
async def deaf(_r):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        try: await asyncio.sleep(30)
        except asyncio.CancelledError: pass
async def live(ws):
    await ws.accept(); await asyncio.Event().wait()      # розриву не помічає

WS = "GET /live HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: eHh4eHh4eHh4eHh4eHh4eA==\r\n\r\n"


async def case(path=None, ghost=False, gone=False):
    """(за скільки зупинився, журнал, чи бачить клієнт кінець, чи порт знову вільний)"""
    log, s = Log(), socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(Starlette(routes=[Route("/", hello), Route("/never", never), Route("/deaf", deaf), WebSocketRoute("/live", live)]),
                                           log_config=None, access_log=False, lifespan="off", ws="websockets-sansio"))
    task = asyncio.create_task(server.serve(sockets=[s]))
    while not server.started: await asyncio.sleep(0.01)
    rd = wr = None
    if path:
        rd, wr = await asyncio.open_connection("127.0.0.1", port)
        wr.write((WS if path == "/live" else f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n").encode()); await asyncio.sleep(0.3)
        if gone: wr.transport.abort(); await asyncio.sleep(0.1)
    if ghost: server.server_state.connections.add(type("Ghost", (), {"shutdown": lambda s: None})())
    t0 = time.monotonic(); await http_stop.halt(server, task, log, grace=1.0); took = time.monotonic() - t0
    shut = True
    if rd is not None and not gone:
        try: await asyncio.wait_for(rd.read(), 2)
        except OSError: pass
        except asyncio.TimeoutError: shut = False
        wr.close()
    with socket.socket() as again:
        try: again.bind(("127.0.0.1", port)); free = True
        except OSError: free = False
    return took, log.rows, shut, free


async def main():
    took, rows, _, free = await case()
    check("an idle server stops at once, nothing is said", took < 1 and not rows and free)
    took, rows, shut, _ = await case("/")
    check("…and with an idle client too", took < 1 and not rows and shut)
    for name, kw, word in (("a request that never ends", dict(path="/never"), ""), ("…whose client is gone", dict(path="/never", gone=True), ""),
                           ("a live channel that does not notice the end", dict(path="/live"), ""), ("a connection that no longer exists", dict(ghost=True), "Ghost"),
                           ("a handler that ignores cancelling", dict(path="/deaf"), "")):
        took, rows, shut, free = await case(**kw)
        check(f"{name}: cut off in time, the client sees it, the port is free", 0.9 < took < 6 and len(rows) == 1 and word in rows[0] and shut and (free or sys.platform != "win32"))

logging.disable(logging.CRITICAL)
loop = asyncio.new_event_loop(); loop.run_until_complete(main())
print(f"{ok} ok, {fail} fail"); sys.stdout.flush()
import os; os._exit(bool(fail))      # глухий обробник ще живе: не чекати на нього
