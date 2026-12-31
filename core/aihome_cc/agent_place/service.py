"""Служба агентів на Linux (AH-321): `python -m aihome_cc.agent_place.service`, користувач mozok-agent.

Сокети відкриває systemd (`packaging/linux/mozok-agent.socket`) у теці, куди агенти писати не можуть, і передає вже
відкритими. Сама служба нікуди не під'єднується й секретів ядра не має.
"""
from __future__ import annotations
import os
import socket
import sys
import threading

from .. import systemd_sockets
from .launcher import PROGRAMS, Launcher, prepared


def log(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def sockets() -> dict[str, socket.socket]:
    """{назва файла сокета: сокет} від systemd."""
    return {os.path.basename(s.getsockname()): s for s in systemd_sockets.received() if s.family == socket.AF_UNIX}


def terminals(sock: socket.socket) -> None:
    """Хост терміналів у цій самій службі. Впав — виходимо зовсім: systemd підніме службу цілою, а не половиною."""
    import uvicorn
    from .. import ptyhost
    home = os.path.expanduser("~")
    try:
        app = ptyhost.build_app(None, prepare=lambda ask: prepared(ask, PROGRAMS, home))
        uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, lifespan="off", ws="websockets-sansio")).run(sockets=[sock])
        log("хост терміналів зупинився")
    except BaseException as e:                # noqa: BLE001 — потік не має зникнути мовчки
        log(f"хост терміналів зупинився: {e!r}")
    os._exit(1)


def main() -> int:
    import pwd
    got = sockets()
    if not {"launch.sock", "host.sock"} <= set(got):
        log("Служба агентів працює лише через systemd: сокетів launch.sock і host.sock не передано.")
        return 2
    user = os.environ.get("MOZOK_CORE_USER") or "mozok"
    try:
        core = pwd.getpwnam(user).pw_uid
    except KeyError:
        log(f"Користувача ядра «{user}» немає.")
        return 2
    if os.getuid() in (0, core):
        log("Служба агентів не працює від root чи від користувача ядра: тоді межі між ними немає.")
        return 2
    os.umask(0o077)
    threading.Thread(target=terminals, args=(got["host.sock"],), daemon=True, name="terminals").start()
    log("служба агентів працює")
    Launcher(core, log).serve(got["launch.sock"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
