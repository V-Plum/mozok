"""Повідомлення між ядром і службою агентів (AH-321): довжина, JSON і, за потреби, відкриті файли процесу.

Лише стандартна бібліотека: модуль потрібен обом сторонам.
"""
from __future__ import annotations
import json
import os
import socket
import struct
import time

VERSION = 1
MAX_MESSAGE = 4 * 2 ** 20            # командний рядок і відповіді; дані розмови йдуть каналами, не сюди
# Оточення процесу складає служба. Від ядра вона бере лише ці змінні: решта оточення ядра агентові не належить.
ENV_ALLOWED = frozenset({"PYTHONIOENCODING", "MOZOK_AGENT", "TERM", "COLORTERM"})
# А цих зі свого оточення служба далі не передає: сокети systemd і ключі, з якими CLI пішов би повз підписку.
ENV_DROPPED = ("LISTEN_FDS", "LISTEN_PID", "LISTEN_FDNAMES", "NOTIFY_SOCKET", "INVOCATION_ID", "JOURNAL_STREAM", "MOZOK_CORE_USER",
               "MOZOK_OWNER_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY")


class WireError(OSError):
    """Інша сторона зникла або говорить не те."""


def send(sock: socket.socket, message: dict, fds: list[int] | None = None) -> None:
    raw = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_MESSAGE:
        raise WireError("Повідомлення для служби агентів завелике.")
    raw = struct.pack("!I", len(raw)) + raw
    if fds:
        sent = socket.send_fds(sock, [raw], fds)
        raw = raw[sent:]
    sock.sendall(raw)


def receive(sock: socket.socket, max_fds: int = 0, until: float | None = None) -> tuple[dict, list[int]]:
    """(повідомлення, відкриті файли). Зайвих файлів не лишається: їх закрито ще до помилки.
    until (time.monotonic) — межа на все повідомлення: інакше його можна було б надсилати по байту без кінця."""
    fds: list[int] = []
    try:
        _limit(sock, until)
        if max_fds:
            head, fds, flags, _ = socket.recv_fds(sock, 4, max_fds)
            fds = list(fds)
            for fd in fds:
                os.set_inheritable(fd, False)
            if flags & getattr(socket, "MSG_CTRUNC", 0):
                raise WireError("Служба агентів передала забагато файлів.")
        else:
            head = sock.recv(4)
        if not head:
            raise WireError("З'єднання зі службою агентів закрито.")
        size = struct.unpack("!I", head + _exact(sock, 4 - len(head), until))[0]
        if size > MAX_MESSAGE:
            raise WireError("Повідомлення служби агентів завелике.")
        message = json.loads(_exact(sock, size, until))
        if not isinstance(message, dict):
            raise WireError("Повідомлення служби агентів не розібрано.")
        return message, fds
    except BaseException as e:
        for fd in fds:
            os.close(fd)
        if isinstance(e, (ValueError, RecursionError)):
            raise WireError("Повідомлення служби агентів не розібрано.") from e
        raise


def _limit(sock: socket.socket, until: float | None) -> None:
    if until is not None:
        left = until - time.monotonic()
        if left <= 0:
            raise WireError("Служба агентів не відповіла вчасно.")
        sock.settimeout(left)


def _exact(sock: socket.socket, n: int, until: float | None = None) -> bytes:
    out = bytearray()
    while len(out) < n:
        _limit(sock, until)
        part = sock.recv(min(n - len(out), 65536))
        if not part:
            raise WireError("З'єднання зі службою агентів обірвалось.")
        out += part
    return bytes(out)
