"""Запуск ядра без сюрпризів (AH-261): хто тримає порт, чому ядро не піднялось, рушій, що падає сам.

  • who_holds — перед тим як щось запускати, ядро дивиться на свій порт: вільний, уже зайнятий іншим ядром Mozok
    (другий екземпляр) чи чужою програмою. У двох останніх випадках воно виходить з окремим кодом, ще нічого не
    запустивши: інакше другий екземпляр устиг би прогнати вартового й надолужити завдання вдруге;
  • note_crash / last_crash — ядро, що впало на старті (зокрема після оновлення), лишає запис «чому»: оболонка й
    вікно показують його замість безіменного «ядро не відповідає»;
  • guarded — рушій, який упав поза власною обробкою помилок, перезапускається сам і решту не тягне.
"""
from __future__ import annotations
import asyncio
import json
import pathlib
import socket
import time
import traceback
import urllib.request

EXIT_SECOND = 3           # порт уже тримає інше ядро Mozok
EXIT_PORT = 4             # порт тримає чужа програма
EXIT_RESTART = 5          # «перезапусти мене»: у Linux піднімає systemd (RestartForceExitStatus у mozok.service), а не оболонка
APP_MARK = "mozok"        # так ядро називає себе у /health
RESTART_FIRST, RESTART_MAX = 5.0, 300.0     # пауза перед повторним запуском рушія, що впав, с


def who_holds(host: str, port: int, timeout: float = 2.0) -> str:
    """Хто тримає порт: "free" — ніхто, "mozok" — ядро Mozok, "other" — будь-що інше."""
    probe = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):       # Windows: без цього bind вдався б і поверх чужого слухача
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:                                            # Linux: з'єднання, які ядро щойно закрило, ще хвилину тримали б порт
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((host, int(port)))
        return "free"
    except OSError:
        pass
    finally:
        probe.close()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # петлева адреса — без проксі
        with opener.open(f"http://{'[' + host + ']' if ':' in host else host}:{int(port)}/health", timeout=timeout) as r:
            data = json.loads(r.read(4096).decode("utf-8", "replace"))
        return "mozok" if isinstance(data, dict) and data.get("app") == APP_MARK else "other"
    except Exception:                                    # noqa: BLE001 — не відповіло як Mozok, отже не Mozok
        return "other"


def note_crash(path: pathlib.Path, exc: BaseException, version: str = "", stage: str = "start", now=time.time) -> None:
    """Запис про падіння ядра: що сталось і з якою версією. Сам ніколи не падає."""
    try:
        trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"ts": round(now()), "version": version, "stage": stage, "error": f"{type(exc).__name__}: {exc}"[:500],
                                   "trace": trace[-4000:]}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception:                                    # noqa: BLE001
        pass


def last_crash(path: pathlib.Path) -> dict | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("ts"), (int, float)) or isinstance(d.get("ts"), bool):
        return None
    return {"ts": d["ts"], "version": str(d.get("version") or "")[:40], "stage": str(d.get("stage") or "")[:20], "error": str(d.get("error") or "")[:500]}


def clear_crash(path: pathlib.Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


async def guarded(engine, stop: asyncio.Event, log, mark=None, sleep=None) -> None:
    """Тримати рушій живим: його run() упав (не в tick, який рушій ловить сам) — позначити, зачекати, запустити знову.
    Скасування й зупинка ядра проходять як є."""
    delay = RESTART_FIRST

    async def nap(sec: float):
        try:
            await asyncio.wait_for(stop.wait(), timeout=sec)
        except asyncio.TimeoutError:
            pass
    sleep = sleep or nap
    while not stop.is_set():
        began = time.monotonic()
        try:
            await engine.run(stop)
            return                                       # рушій завершився сам: зупинка ядра або йому нема чого робити
        except asyncio.CancelledError:
            raise
        except Exception as e:                           # noqa: BLE001 — один рушій не має покласти решту
            name = getattr(engine, "name", "engine")
            log.exception("рушій '%s' упав поза своїм ходом: %r; перезапуск за %d с", name, e, round(delay))
            if mark is not None:
                try:
                    mark(name, {"health": "error", "last_run": time.strftime("%Y-%m-%d %H:%M:%S"), "last_error": repr(e)[:300]})
                except Exception:                        # noqa: BLE001
                    pass
            if time.monotonic() - began > 600:           # довго працював — це не цикл падінь
                delay = RESTART_FIRST
            await sleep(delay)
            delay = min(delay * 2, RESTART_MAX)
