"""Шлюзи за замовчуванням цього комп'ютера: з них починається пошук роутера — Windows і Linux (AH-316)."""
from __future__ import annotations
import os
import re
import socket
import struct
import subprocess

from .os_process import NO_WINDOW


def gateways() -> list[str]:
    try:
        if os.name == "nt":
            return of_route_print(subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, timeout=10, creationflags=NO_WINDOW).stdout.decode("ascii", "ignore"))
        with open("/proc/net/route", encoding="ascii") as f:
            return of_proc_route(f.read())
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def of_route_print(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", text, re.M)))


def of_proc_route(text: str) -> list[str]:
    """/proc/net/route: адреси — шістнадцяткові числа в порядку байтів процесора; спершу маршрут із меншою метрикою."""
    found = []
    for line in text.splitlines()[1:]:
        c = line.split()
        if len(c) > 7 and c[1] == "00000000" and c[7] == "00000000" and int(c[3], 16) & 3 == 3:      # UP | GATEWAY
            found.append((int(c[6]), socket.inet_ntoa(struct.pack("=I", int(c[2], 16)))))
    return list(dict.fromkeys(ip for _, ip in sorted(found, key=lambda x: x[0])))
