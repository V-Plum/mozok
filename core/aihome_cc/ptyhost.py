"""Хост терміналів (AH-157): окремий процес без вікна, що тримає сесії агентів у псевдотерміналі
(ConPTY у Windows, pty у Linux — pseudo_terminal.py).

Навіщо окремо від ядра: сесія в псевдоконсолі живе, поки живий процес, що її відкрив. Ядро
перезапускають (оновлення, розробка) — помічник і вкладки власника від цього вмирати не повинні.
Тому хост маленький, без логіки дому, і перезапускати його немає причин; ядро лише просить
його відкрити чи закрити сесію, а вікно застосунку під'єднується до нього напряму.

Запуск: `pythonw -m aihome_cc.ptyhost [порт]` (робить ядро, відчеплено). Слухає ЛИШЕ 127.0.0.1,
токен — той самий state/api_token. Стан — у пам'яті; state/ptyhost.json — лише «хто я й де».

API (усе з токеном):
  GET  /info                       версія, pid, час запуску
  GET  /sessions                   перелік
  POST /sessions                   {id?, title, argv, cwd?, env?, cols?, rows?, meta?} → сесія
  POST /sessions/{id}/input        {data}
  POST /sessions/{id}/resize       {cols, rows}
  POST /sessions/{id}/kill         зупинити процес (сесія лишається в переліку як завершена)
  POST /sessions/{id}/remove       прибрати завершену з переліку
  WS   /sessions/{id}/io           спершу хвіст виводу, далі живий потік; від клієнта —
                                   {"t":"i","d":"…"} натискання, {"t":"r","c":cols,"r":rows} розмір

Вивід TUI безперервний (анімації), тому на диск не пишеться: лише кільцевий буфер у пам'яті.
"""
from __future__ import annotations
import asyncio
import hmac
import json
import os
import pathlib
import secrets
import sys
import threading
import time

import uvicorn

from . import OWNER_KEY, owner as owner_mod, paths, pseudo_terminal
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

VERSION = 1
DEFAULT_PORT = 8791
TOKEN_FILE = paths.STATE / "api_token"
INFO_FILE = paths.STATE / "ptyhost.json"
LOG_FILE = paths.LOGS / "ptyhost.log"
ORIGINS = ["http://tauri.localhost", "tauri://localhost", "http://127.0.0.1:1420", "http://localhost:1420"]
RING_CHARS = 400_000          # хвіст виводу, який отримує вікно при під'єднанні
MAX_SESSIONS = 16


def _log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            LOG_FILE.replace(LOG_FILE.with_suffix(".log.1"))
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")
    except OSError:
        pass


class Session:
    def __init__(self, sid: str, title: str, argv: list[str], cwd: str | None, env: dict | None,
                 cols: int, rows: int, meta: dict | None, loop: asyncio.AbstractEventLoop, prepare=None):
        self.id, self.title, self.argv, self.cwd = sid, title, argv, cwd
        self.meta = meta or {}
        self.cols, self.rows = cols, rows
        self.started = time.time()
        self.ended: float | None = None
        self.exit_code: int | None = None
        self.last_output = self.started
        self._loop = loop
        self._ring: list[str] = []
        self._ring_len = 0
        self._clients: set[asyncio.Queue] = set()
        env = {"COLORTERM": "truecolor", "TERM": "xterm-256color", **{str(k): str(v) for k, v in (env or {}).items()}}
        if prepare is None:
            full_env = {**os.environ, **env}
        else:
            argv, cwd, full_env = prepare({"argv": argv, "cwd": cwd, "env": env})
        self.proc = pseudo_terminal.spawn(argv, cwd, full_env, rows, cols)
        self.pid = self.proc.pid
        threading.Thread(target=self._reader, daemon=True, name=f"pty-{sid}").start()

    # ---- потік читання (не цикл подій) ----
    def _reader(self):
        while True:
            try:
                data = self.proc.read(8192)
            except EOFError:
                break
            except Exception as e:          # noqa: BLE001 — будь-який збій читання = кінець сесії
                _log(f"сесія {self.id}: читання впало: {e!r}")
                break
            if data:
                self._loop.call_soon_threadsafe(self._on_data, data)
        code = None
        try:
            for _ in range(20):
                if not self.proc.isalive():
                    break
                time.sleep(0.1)
            code = pseudo_terminal.exit_code(self.proc)
            pseudo_terminal.done(self.proc)
        except Exception:                   # noqa: BLE001
            pass
        self._loop.call_soon_threadsafe(self._on_exit, code)

    # ---- у циклі подій ----
    def _on_data(self, data: str):
        self.last_output = time.time()
        self._ring.append(data)
        self._ring_len += len(data)
        while self._ring_len > RING_CHARS and len(self._ring) > 1:
            self._ring_len -= len(self._ring.pop(0))
        for q in list(self._clients):
            self._offer(q, ("o", data))

    def _on_exit(self, code):
        self.ended = time.time()
        self.exit_code = code
        _log(f"сесія {self.id} («{self.title}», pid {self.pid}) завершилась, код {code}")
        for q in list(self._clients):
            self._offer(q, ("x", code))

    def _offer(self, q: asyncio.Queue, item):
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:           # вікно не встигає читати — від'єднуємо, а не копимо пам'ять
            self._clients.discard(q)
            try:
                q.get_nowait()
                q.put_nowait(("drop", None))
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    def attach(self) -> tuple[str, asyncio.Queue]:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self._clients.add(q)
        return "".join(self._ring), q

    def detach(self, q: asyncio.Queue):
        self._clients.discard(q)

    @property
    def alive(self) -> bool:
        return self.ended is None

    def write(self, data: str):
        if self.alive and data:
            self.proc.write(data)

    def resize(self, cols: int, rows: int):
        cols, rows = max(20, min(int(cols), 500)), max(5, min(int(rows), 200))
        if self.alive and (cols, rows) != (self.cols, self.rows):
            self.proc.setwinsize(rows, cols)
            self.cols, self.rows = cols, rows

    def kill(self):
        if self.alive:
            try:
                self.proc.terminate(force=True)
            except Exception as e:          # noqa: BLE001
                _log(f"сесія {self.id}: зупинка не вдалась: {e!r}")

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "pid": self.pid, "alive": self.alive,
                "started": self.started, "ended": self.ended, "exit_code": self.exit_code,
                "last_output": self.last_output, "cols": self.cols, "rows": self.rows,
                "clients": len(self._clients), "meta": self.meta,
                "command": os.path.basename(self.argv[0]) if self.argv else ""}


def build_app(token: str | None, owner: str = "", prepare=None) -> Starlette:
    """owner — ключ власника (AH-253): з ним усе, крім читання, приймається лише з підписом (owner.py). Підписує
    лише ядро (воно отримало той самий ключ від оболонки); вікно застосунку ходить сюди через ядро. Токен із
    файлу сам дає тільки перелік.

    token=None — хост у службі агентів (AH-321): він слухає сокет, куди систему просили пускати лише ядро, і секретів не
    знає; prepare тоді сам знаходить програму й вирішує, з яким оточенням її запустити."""
    sessions: dict[str, Session] = {}
    started = time.time()
    verifier = owner_mod.Verifier(owner, "host")

    def authed(conn) -> bool:
        if token is None:
            return True
        got = conn.headers.get("authorization", "")
        got = got[7:] if got.lower().startswith("bearer ") else conn.query_params.get("token", "")
        return hmac.compare_digest(got.encode(), token.encode())

    def guard(handler):
        async def wrapped(request):
            if not authed(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            if request.method not in ("GET", "HEAD"):
                stamp = request.headers.get(owner_mod.HEADER)
                if not verifier.plausible(stamp) or not verifier.check(
                        stamp, request.method, owner_mod.target_of(request.scope), await request.body()):
                    return JSONResponse({"error": "owner_key", "code": "owner_key"}, status_code=403)
            return await handler(request)
        return wrapped

    async def body_of(r) -> dict:
        try:
            b = await r.json()
            return b if isinstance(b, dict) else {}
        except ValueError:
            return {}

    async def info(_r):
        return JSONResponse({"version": VERSION, "pid": os.getpid(), "started": started,
                             "sessions": len(sessions), "boot": verifier.boot, "signed": bool(verifier.key)})

    async def list_sessions(_r):
        return JSONResponse({"sessions": [s.public() for s in sessions.values()]})

    async def create(r):
        b = await body_of(r)
        argv = b.get("argv")
        if not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)):
            return JSONResponse({"error": "argv: непорожній список рядків"}, status_code=400)
        sid = str(b.get("id") or secrets.token_hex(4))
        old = sessions.get(sid)
        if old is not None and old.alive:
            return JSONResponse({"error": "сесія з таким id уже працює", "session": old.public()}, status_code=409)
        if sum(1 for s in sessions.values() if s.alive) >= MAX_SESSIONS:
            return JSONResponse({"error": "забагато сесій"}, status_code=429)
        try:
            s = Session(sid, str(b.get("title") or sid)[:60], argv, b.get("cwd") or None,
                        b.get("env") if isinstance(b.get("env"), dict) else None,
                        int(b.get("cols") or 120), int(b.get("rows") or 32),
                        b.get("meta") if isinstance(b.get("meta"), dict) else None,
                        asyncio.get_running_loop(), prepare)
        except Exception as e:              # noqa: BLE001 — немає файла, погана тека тощо
            _log(f"сесію «{b.get('title')}» не запущено: {e!r}")
            return JSONResponse({"error": f"не вдалося запустити: {e}"}, status_code=400)
        sessions[sid] = s
        _log(f"сесія {sid} («{s.title}») запущена, pid {s.pid}: {os.path.basename(argv[0])}")
        return JSONResponse(s.public())

    def find(r) -> Session | None:
        return sessions.get(r.path_params["sid"])

    async def send_input(r):
        s = find(r)
        if s is None:
            return JSONResponse({"error": "unknown session"}, status_code=404)
        s.write(str((await body_of(r)).get("data") or ""))
        return JSONResponse({"ok": True})

    async def resize(r):
        s = find(r)
        if s is None:
            return JSONResponse({"error": "unknown session"}, status_code=404)
        b = await body_of(r)
        try:
            s.resize(int(b.get("cols")), int(b.get("rows")))
        except (TypeError, ValueError):
            return JSONResponse({"error": "cols, rows"}, status_code=400)
        return JSONResponse(s.public())

    async def kill(r):
        s = find(r)
        if s is None:
            return JSONResponse({"error": "unknown session"}, status_code=404)
        s.kill()
        return JSONResponse(s.public())

    async def remove(r):
        s = find(r)
        if s is None:
            return JSONResponse({"error": "unknown session"}, status_code=404)
        if s.alive:
            return JSONResponse({"error": "сесія ще працює"}, status_code=409)
        del sessions[s.id]
        return JSONResponse({"ok": True})

    async def io(ws):
        if not authed(ws) or (ws.headers.get("origin") and ws.headers["origin"] not in ORIGINS):
            await ws.close(code=4401)
            return
        if not verifier.check(ws.query_params.get("sign"), "GET", ws.scope.get("path", "")):
            await ws.close(code=4403)          # у терміналі можна друкувати: канал лише з підписом
            return
        s = sessions.get(ws.path_params["sid"])
        if s is None:
            await ws.close(code=4404)
            return
        await ws.accept()
        tail, q = s.attach()
        try:
            await ws.send_text(json.dumps({"t": "h", "cols": s.cols, "rows": s.rows, "alive": s.alive,
                                           "exit_code": s.exit_code}))
            if tail:
                await ws.send_text(json.dumps({"t": "o", "d": tail}))

            async def pump():
                while True:
                    kind, val = await q.get()
                    if kind == "o":
                        await ws.send_text(json.dumps({"t": "o", "d": val}))
                    elif kind == "x":
                        await ws.send_text(json.dumps({"t": "x", "code": val}))
                    else:
                        await ws.close(code=4408)
                        return

            task = asyncio.create_task(pump())
            try:
                while True:
                    m = json.loads(await ws.receive_text())
                    if m.get("t") == "i":
                        s.write(str(m.get("d") or ""))
                    elif m.get("t") == "r":
                        s.resize(int(m.get("c")), int(m.get("r")))
            finally:
                task.cancel()
        except (WebSocketDisconnect, RuntimeError, ValueError, TypeError):
            pass
        finally:
            s.detach(q)

    routes = [
        Route("/info", guard(info)),
        Route("/sessions", guard(list_sessions), methods=["GET"]),
        Route("/sessions", guard(create), methods=["POST"]),
        Route("/sessions/{sid}/input", guard(send_input), methods=["POST"]),
        Route("/sessions/{sid}/resize", guard(resize), methods=["POST"]),
        Route("/sessions/{sid}/kill", guard(kill), methods=["POST"]),
        Route("/sessions/{sid}/remove", guard(remove), methods=["POST"]),
        WebSocketRoute("/sessions/{sid}/io", io),
    ]
    return Starlette(routes=routes, middleware=[Middleware(
        CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"],
        allow_headers=["authorization", "content-type", owner_mod.HEADER])])


def main(port: int = DEFAULT_PORT) -> int:
    try:
        token = TOKEN_FILE.read_text(encoding="ascii").strip()
    except OSError:
        _log("немає state/api_token — хост не запущено (спершу має стартувати ядро)")
        return 2
    INFO_FILE.write_text(json.dumps({"pid": os.getpid(), "port": port, "started": time.time(),
                                     "version": VERSION}), encoding="utf-8")
    _log(f"хост терміналів запущено: 127.0.0.1:{port}, pid {os.getpid()}")
    try:
        uvicorn.run(build_app(token, OWNER_KEY), host="127.0.0.1", port=port, log_config=None, access_log=False,
                    lifespan="off", ws="websockets-sansio")
    except BaseException as e:              # noqa: BLE001 — у журнал, бо вікна й stderr немає
        _log(f"хост терміналів зупинився: {e!r}")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PORT))
