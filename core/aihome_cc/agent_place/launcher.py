"""Служба агентів: запуск процесів на прохання ядра (AH-321).

Одне з'єднання — один процес. Ядро надсилає командний рядок, служба запускає його своїм користувачем і віддає ядру
кінці каналів (stdin, stdout, stderr); далі з'єднання несе лише «зупини» та код завершення. Зникло з'єднання — ядра
більше немає, і служба зупиняє процес разом з нащадками: інакше наступне ядро продовжило б ту саму розмову поруч із
покинутою.

Хто під'єднався, вирішує сокет systemd (доступ лише в користувача ядра); тут — друга перевірка того самого.
"""
from __future__ import annotations
import os
import secrets
import select
import signal
import socket
import struct
import subprocess
import threading
import time

from .. import agent_cli
from . import wire

MAX_PROCESSES = 48
RUN = "MOZOK_RUN"                    # мітка запуску в оточенні: за нею знаходимо нащадків, що відійшли у власну групу
HELLO = 10.0                         # с, за які під'єднаний має сказати, чого хоче
PROGRAMS = {"claude": agent_cli.claude_exe, "codex": agent_cli.codex_exe}      # де вони стоять, знає лише ця сторона


def base_env(extra) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in wire.ENV_DROPPED}
    for k, v in (extra or {}).items():
        if k not in wire.ENV_ALLOWED or not isinstance(v, str) or "\0" in v:
            raise ValueError(f"змінну {str(k)[:40]} передавати не можна")
        env[k] = v
    return env


def peer_uid(conn: socket.socket) -> int:
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]


def prepared(ask: dict, programs: dict, home: str) -> tuple[list[str], str, dict]:
    """Що саме запустити на прохання ядра: (argv, тека, оточення). Спільне для процесів і терміналів."""
    argv, cwd = ask.get("argv"), ask.get("cwd") or home
    if not (isinstance(argv, list) and argv and all(isinstance(a, str) and "\0" not in a for a in argv)):
        raise ValueError("argv: непорожній список рядків")
    if argv[0] in programs:
        exe = programs[argv[0]]()
        if not exe:
            raise ValueError(f"{argv[0]} не встановлено в користувача агентів.")
        argv = [exe, *argv[1:]]
    elif not os.path.isabs(argv[0]):
        raise ValueError("програма — або claude, або codex, або повний шлях")
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        raise ValueError(f"Теки {str(cwd)[:200]} немає або агентам вона недоступна.")
    return argv, cwd, base_env(ask.get("env"))


def kill_marked(mark: str) -> int:
    """Зупинити процеси з цією міткою в оточенні. Скільки знайшлось."""
    needle, found = f"{RUN}={mark}".encode(), 0
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/environ", "rb") as f:
                if needle not in f.read().split(b"\0"):
                    continue
            os.kill(int(name), signal.SIGKILL)
            found += 1
        except OSError:                       # скінчився або не наш
            continue
    return found


class Launcher:
    def __init__(self, core_uid: int, log=lambda _text: None, programs=None, home: str | None = None):
        self.core_uid, self.log = core_uid, log
        self.programs = PROGRAMS if programs is None else programs
        self.home = home or os.path.expanduser("~")
        self._slots = threading.BoundedSemaphore(MAX_PROCESSES)

    def serve(self, listener: socket.socket) -> None:
        while True:
            conn, _ = listener.accept()
            threading.Thread(target=self._one, args=(conn,), daemon=True, name="agent-launch").start()

    def _one(self, conn: socket.socket) -> None:
        with conn:
            try:
                if peer_uid(conn) != self.core_uid:
                    self.log("чужий процес спробував запустити агента: відмовлено")
                    return
                conn.settimeout(HELLO)
                ask, _ = wire.receive(conn)
                conn.settimeout(None)
                if not self._slots.acquire(blocking=False):
                    wire.send(conn, {"error": "Забагато процесів агентів водночас."})
                    return
                try:
                    self._run(conn, ask)
                finally:
                    self._slots.release()
            except OSError as e:              # ядро перезапустилось посеред розмови з нами
                self.log(f"з'єднання з ядром: {e!r}")

    def _run(self, conn: socket.socket, ask: dict) -> None:
        try:
            proc, mark = self._start(ask)
        except (OSError, ValueError, TypeError) as e:
            wire.send(conn, {"error": str(e)[:500] or type(e).__name__})
            return
        try:
            ends = [proc.stdin, proc.stdout, proc.stderr]
            try:
                wire.send(conn, {"pid": proc.pid, "version": wire.VERSION}, [f.fileno() for f in ends])
            finally:
                for f in ends:                # наші копії: інакше процес не побачив би кінця вводу
                    f.close()
            self._watch(conn, proc)
        finally:
            self._sweep(proc, mark)
        wire.send(conn, {"exit": proc.returncode})

    def _start(self, ask: dict) -> tuple[subprocess.Popen, str]:
        argv, cwd, env = prepared(ask, self.programs, self.home)
        env[RUN] = secrets.token_hex(12)
        return subprocess.Popen(argv, cwd=cwd, env=env, bufsize=0, start_new_session=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE), env[RUN]

    @staticmethod
    def _watch(conn: socket.socket, proc: subprocess.Popen) -> None:
        """Чекати на кінець процесу, прохання зупинити чи зникнення ядра — що настане раніше."""
        done = os.pidfd_open(proc.pid)
        try:
            # будь-що від ядра після запуску означає «зупини»; кінець з'єднання — теж
            select.select([conn, done], [], [])
        finally:
            os.close(done)

    @staticmethod
    def _sweep(proc: subprocess.Popen, mark: str) -> None:
        """Зупинити всю групу й нащадків, що від неї відійшли (CLI запускає команди оболонки окремо). Завершений процес ще не забрано (wait — після), тож його номер нікому іншому не дістався."""
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()
        for _ in range(20):                   # поки когось знаходимо: він міг устигнути запустити ще когось
            if not kill_marked(mark):
                break
            time.sleep(0.02)
