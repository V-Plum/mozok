"""Пошук Mozok у домашній мережі (AH-185): клієнт на іншому ПК питає «хто тут?», ядро відповідає.

Один UDP-пакет запиту на порт 8788 (широкомовно) → одна коротка відповідь відправникові: назва
комп'ютера й порт інтерфейсу. Нічого секретного тут немає, а керувати без коду під'єднання не можна.
Відповідаємо лише приватним адресам і лише поки доступ із мережі ввімкнено (сокет живе разом із портом).
"""
from __future__ import annotations
import asyncio
import json
import socket

from .systemd_sockets import held
from .web_access import is_private

PORT = 8788                       # сталий: клієнт не знає, який порт інтерфейсу вибрано в налаштуваннях
PROBE = b"MOZOK-DISCOVER 1"
SHELL_API = 1                     # яку версію договору «сторінка ↔ оболонка» чекає ця сторінка


def hello(ui: str = "", tls: bool = False, plain: bool = True) -> dict:
    """Представлення сервера: те саме в UDP-відповіді й у GET /api/v1/web/hello. tls — порт приймає HTTPS, plain — і HTTP теж (AH-187)."""
    return {"product": "mozok", "name": socket.gethostname(), "shell": SHELL_API, "ui": ui, "tls": tls, "plain": plain}


class Responder(asyncio.DatagramProtocol):
    def __init__(self, port: int, tls=lambda: False):
        self.port, self.tls = port, tls
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if data.strip() != PROBE or not is_private(addr[0]):
            return
        self.transport.sendto(json.dumps({**hello(tls=self.tls()), "port": self.port}).encode(), addr)

    def error_received(self, exc):      # Windows: «порт недосяжний» від клієнта, що вже закрився
        pass


async def start(port: int, listen: int = PORT, tls=lambda: False):
    """Відкриває сокет; повертає транспорт (закрити — .close()) або кидає OSError."""
    ours = held(listen, socket.SOCK_DGRAM, (socket.AF_INET,))      # пошук — лише IPv4; порт IPv6 просто зайнятий
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: Responder(port, tls), **({"sock": ours[0]} if ours else {"local_addr": ("0.0.0.0", listen)}))
    return transport
