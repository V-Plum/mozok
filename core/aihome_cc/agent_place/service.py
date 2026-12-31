"""Служба агентів на Linux (AH-321): `python -m aihome_cc.agent_place.service`, користувач mozok-agent.

Сокети відкриває systemd (`packaging/linux/mozok-agent.socket`) у теці, куди агенти писати не можуть, і передає вже
відкритими. Сама служба нікуди не під'єднується й секретів ядра не має.
"""
from __future__ import annotations
import os
import socket
import sys

from .launcher import Launcher

FIRST_FD = 3                         # перший файл, який передає systemd


def log(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def sockets() -> dict[str, socket.socket]:
    """{назва файла сокета: сокет} від systemd."""
    if os.environ.get("LISTEN_PID") != str(os.getpid()):
        return {}
    out = {}
    for fd in range(FIRST_FD, FIRST_FD + int(os.environ.get("LISTEN_FDS") or 0)):
        os.set_inheritable(fd, False)
        s = socket.socket(fileno=fd)
        out[os.path.basename(s.getsockname())] = s
    return out


def main() -> int:
    import pwd
    got = sockets()
    if "launch.sock" not in got:
        log("Служба агентів працює лише через systemd: сокета launch.sock не передано.")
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
    log("служба агентів працює")
    Launcher(core, log).serve(got["launch.sock"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
