"""Сокети, які systemd відкрив для служби наперед (AH-321): служба агентів отримує так свій канал, ядро — свої порти.

Навіщо ядру: порти 8787 і 8788 звичайні, і поки ядро перезапускається або доступ із мережі вимкнено, їх зайняв би будь-хто
на цьому комп'ютері — зокрема агент, що показав би власникові підроблений Mozok. Порт, який тримає systemd, вільним не
буває. У Windows і без systemd модуль просто нічого не має, і все працює, як раніше.
"""
from __future__ import annotations
import asyncio
import os
import socket

FIRST = 3                            # перший файл, який передає systemd
_held: list[socket.socket] | None = None


def received() -> list[socket.socket]:
    """Передані сокети. Змінні оточення прибрано одразу: дочірні процеси не мають приймати їх на свій рахунок."""
    global _held
    if _held is None:
        pid, count = os.environ.pop("LISTEN_PID", ""), os.environ.pop("LISTEN_FDS", "")
        os.environ.pop("LISTEN_FDNAMES", None)
        _held = []
        if os.name != "nt" and pid == str(os.getpid()) and count.isdigit():
            for fd in range(FIRST, FIRST + int(count)):
                os.set_inheritable(fd, False)
                s = socket.socket(fileno=fd)
                if s.type == socket.SOCK_DGRAM:      # systemd дозволяє повторне зайняття, а для UDP це означає «порт спільний із ким завгодно»
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
                _held.append(s)
    return _held


def held(port: int, kind: int = socket.SOCK_STREAM, families=(socket.AF_INET, socket.AF_INET6)) -> list[socket.socket]:
    """Копії сокетів цього порту (IPv4 та IPv6): закрити копію — не звільнити порт."""
    return [s.dup() for s in received() if s.family in families and s.type == kind and s.getsockname()[1] == port]


def channel(path: str) -> socket.socket | None:
    """Канал (сокет-файл), який systemd відкрив для служби."""
    unix = getattr(socket, "AF_UNIX", None)
    return next((s.dup() for s in received() if s.family == unix and s.getsockname() == path), None)


class Parked:
    """Порти, які systemd тримає, а ядро зараз не обслуговує: кожного, хто під'єднався, відпускаємо одразу, а не лишаємо чекати."""

    def __init__(self):
        self._servers: dict[int, list] = {}

    async def only(self, ports: set[int]) -> None:
        """Рівно ці порти мають бути на стоянці."""
        for port in set(self._servers) - ports:
            for server in self._servers.pop(port):
                server.close()
        for port in ports - set(self._servers):
            self._servers[port] = [await asyncio.start_server(lambda _r, w: w.close(), sock=s) for s in held(port)]


def tcp_ports() -> set[int]:
    return {s.getsockname()[1] for s in received() if s.family != getattr(socket, "AF_UNIX", None) and s.type == socket.SOCK_STREAM}
