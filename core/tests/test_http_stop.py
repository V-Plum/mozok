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
wrote = []
async def slow_write(_r):      # запис іде потоком, рядок журналу — після нього
    await asyncio.to_thread(time.sleep, 1.6); wrote.append("journal"); return PlainTextResponse("ok")
async def live(ws):
    await ws.accept(); await asyncio.Event().wait()      # розриву не помічає

WS = "GET /live HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: eHh4eHh4eHh4eHh4eHh4eA==\r\n\r\n"


async def case(path=None, ghost=False, gone=False, before=None, stop=None, grace=1.0):
    """(за скільки зупинився, журнал, чи бачить клієнт кінець, чи порт знову вільний)"""
    log, s = Log(), socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(Starlette(routes=[Route("/", hello), Route("/never", never), Route("/deaf", deaf), Route("/write", slow_write), WebSocketRoute("/live", live)]),
                                           log_config=None, access_log=False, lifespan="off", ws="websockets-sansio"))
    task = asyncio.create_task(server.serve(sockets=[s]))
    while not server.started: await asyncio.sleep(0.01)
    rd = wr = None
    if path:
        rd, wr = await asyncio.open_connection("127.0.0.1", port)
        wr.write((WS if path == "/live" else f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n").encode()); await asyncio.sleep(0.3)
        if gone: wr.transport.abort(); await asyncio.sleep(0.1)
    if ghost: server.server_state.connections.add(type("Ghost", (), {"shutdown": lambda s: None})())
    if before: before(server)
    t0 = time.monotonic(); await http_stop.halt(server, task, log, stop, grace=grace); took = time.monotonic() - t0
    shut = True
    if rd is not None and not gone:
        try: await asyncio.wait_for(rd.read(), 2)
        except TimeoutError: shut = False      # першим: він теж OSError
        except OSError: pass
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
    for name, kw, word in (("a request that never ends", dict(path="/never"), "never"), ("…whose client is gone", dict(path="/never", gone=True), ""),
                           ("a live channel that does not notice the end", dict(path="/live"), "live"), ("a connection that no longer exists", dict(ghost=True), "Ghost"),
                           ("a handler that ignores cancelling", dict(path="/deaf"), "")):
        took, rows, shut, free = await case(**kw)
        check(f"{name}: cut off in time, the client sees it, the port is free", 0.9 < took < 6 and len(rows) == 1 and word in rows[0] and shut and (free or sys.platform != "win32"))

    # помилка посеред зупинки: решта каналів не має пережити сервер
    def crash(server):
        def boom(): raise RuntimeError("SECRET")
        for c in list(server.server_state.connections): c.shutdown = boom
    took, rows, shut, _ = await case("/live", before=crash)
    check("the server dies while closing: the channel is cut all the same, the reason is told", took < 6 and shut and any("RuntimeError" in r and "boom" in r for r in rows) and "SECRET" not in str(rows))
    lost = type("Lost", (), {"abort": lambda s: None})()
    # з'єднання закрилось, а від сервера не відчепилось (так буває у Windows, коли shutdown() сокета дає помилку)
    took, rows, _, free = await case("/", gone=True, before=lambda sv: [s._attach(lost) for s in sv.servers], grace=20.0)
    check("a transport that never detached: nobody waits for the whole grace", took < 6 and len(rows) == 1)
    ev = asyncio.Event(); ev.set()
    took, rows, shut, _ = await case("/deaf", stop=ev, grace=20.0)
    check("the core is stopping: no longer than its own budget", took < 3.9 and shut)
    await case("/write"); check("a write already begun still gets its line in the journal", wrote == ["journal"])
    log = Log(); log.warning = lambda f, *a, **k: log.rows.append(f % a); lp = asyncio.new_event_loop(); http_stop.loop_errors(lp, log)
    for n in range(3): lp.call_exception_handler({"message": "Exception in callback <x at 0x%x>" % n, "exception": OSError(10054, "reset")})
    lp.close(); check("errors of the loop itself get to the core's log, the same one once", len(log.rows) == 1 and "10054" in log.rows[0])
    log.rows.clear(); http_stop.loop_errors(lp := asyncio.new_event_loop(), log, most=3)
    def err(text):
        try: f"{text}: __Host-mozok_session=SECRET-{text}".encode("ascii")
        except UnicodeError as e: return e
    for w in ("укр", "мова", "інша"): lp.call_exception_handler({"message": "Fatal error on SSL protocol", "exception": err(w)})
    check("what a client sent — its key among it — is not in the log, other words are not another error", len(log.rows) == 1 and "SECRET" not in log.rows[0] and "UnicodeEncodeError" in log.rows[0])
    for k in range(9): lp.call_exception_handler({"exception": OSError(k + 1, "x")})
    lp.close(); check("a stranger cannot flood the log", len(log.rows) == 3)
    log.rows.clear(); http_stop.loop_errors(lp := asyncio.new_event_loop(), log); lp.call_exception_handler({"message": "Task was destroyed but it is pending!"}); lp.close()
    check("without an exception asyncio's own words are kept", "destroyed" in log.rows[0])
    sv = None
    def dead(server): nonlocal sv; sv = server; server.shutdown = lambda sockets=None: asyncio.sleep(0)
    _, _, _, free = await case(before=dead); check("a server that died without closing leaves the port all the same", not any(s.is_serving() for s in sv.servers) and (free or sys.platform != "win32"))

logging.disable(logging.CRITICAL)
loop = asyncio.new_event_loop(); loop.run_until_complete(main())
print(f"{ok} ok, {fail} fail"); sys.stdout.flush()
import os; os._exit(bool(fail))      # глухий обробник ще живе: не чекати на нього
