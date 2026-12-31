"""Ядро: запустити процес агента в його службі й тримати як звичайний (AH-321).

`RemoteProcess` має те, чим розмови користуються в `subprocess.Popen`: stdin, stdout, stderr, poll, wait, kill,
communicate. Канали справжні, тож затримок і проміжних буферів немає. Код завершення каже служба, і вірити йому можна
лише як слову: рішень на ньому ядро не будує.
"""
from __future__ import annotations
import os
import socket
import stat
import subprocess
import threading
import time

from . import wire

CONNECT = 10.0                       # с на з'єднання й запуск
MAX_LINE = 100 * 2 ** 20             # символів в одному рядку: повідомлення з десятьма знімками має пройти
MAX_OUTPUT = 16 * 2 ** 20            # символів відповіді одного разового запуску


class AgentsDown(OSError):
    """Службу агентів не знайдено або вона не відповіла."""


class _Lines:
    """Вивід процесу рядками. Рядок без кінця не має з'їсти пам'ять ядра: далі межі читання припиняється."""

    def __init__(self, f, too_long):
        self._f, self._too_long = f, too_long

    def __iter__(self):
        while True:
            try:
                line = self._f.readline(MAX_LINE)
            except (OSError, ValueError):     # канал закрито з нашого боку
                return
            if not line:
                return
            if len(line) >= MAX_LINE and not line.endswith("\n"):
                self._too_long()
                return
            yield line

    def read(self, n: int = -1) -> str:
        return self._f.read(n)

    def close(self) -> None:
        self._f.close()


class RemoteProcess:
    def __init__(self, sock: socket.socket, pid: int, fds: list[int], args: list[str]):
        self.args, self.pid, self.returncode = args, pid, None
        self._sock, self._ended, self._lock = sock, threading.Event(), threading.Lock()
        text = dict(encoding="utf-8", errors="replace")
        self.stdin = os.fdopen(fds[0], "w", buffering=1, **text)
        self.stdout, self.stderr = (_Lines(os.fdopen(fd, "r", **text), self.kill) for fd in fds[1:])
        threading.Thread(target=self._wait_exit, daemon=True, name=f"agent-{pid}").start()

    def _wait_exit(self) -> None:
        code = -9                             # служба зникла: процес зупинила вона ж або systemd
        try:
            got = wire.receive(self._sock)[0].get("exit")
            if isinstance(got, int) and not isinstance(got, bool):
                code = got
        except OSError:
            pass
        with self._lock:
            self.returncode = code
            self._sock.close()
        self._ended.set()

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if not self._ended.wait(timeout):
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode

    def kill(self) -> None:
        with self._lock:
            if self.returncode is None:
                try:
                    self._sock.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

    terminate = kill

    def close(self) -> None:
        """Зупинити й закрити канали — після разового запуску."""
        self.kill()
        for f in (self.stdin, self.stdout, self.stderr):
            try:
                f.close()
            except (OSError, ValueError):
                pass

    def communicate(self, data: str = "", timeout: float | None = None) -> tuple[str, str]:
        """Як у Popen, але з межею виводу. Не встиг — процес зупинено, TimeoutExpired."""
        end = None if timeout is None else time.monotonic() + timeout
        out: list[str] = ["", ""]

        def feed():
            try:
                self.stdin.write(data or "")
                self.stdin.close()
            except (OSError, ValueError):
                pass

        def read(k: int, f):
            try:
                out[k] = f.read(MAX_OUTPUT)
                if f.read(1):
                    self.kill()
            except (OSError, ValueError):
                pass
        jobs = [threading.Thread(target=feed, daemon=True)] + [
            threading.Thread(target=read, args=(k, f), daemon=True) for k, f in enumerate((self.stdout, self.stderr))]
        for t in jobs:
            t.start()
        for t in [*jobs[1:], self._ended]:
            left = None if end is None else max(0.0, end - time.monotonic())
            t.wait(left) if t is self._ended else t.join(left)
        if not self._ended.is_set() or any(t.is_alive() for t in jobs[1:]):
            self.kill()
            raise subprocess.TimeoutExpired(self.args, timeout)
        return out[0], out[1]


class AgentLauncher:
    def __init__(self, path: str):
        self.path = path

    def popen(self, argv: list[str], cwd: str = "", env: dict | None = None) -> RemoteProcess:
        """env — лише додаткові змінні з wire.ENV_ALLOWED: оточення ядра агентові не передається."""
        extra = {str(k): str(v) for k, v in (env or {}).items()}
        if set(extra) - wire.ENV_ALLOWED:
            raise ValueError("Ця змінна оточення не для агентів: " + ", ".join(sorted(set(extra) - wire.ENV_ALLOWED)))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        fds: list[int] = []
        try:
            sock.settimeout(CONNECT)
            try:
                sock.connect(self.path)
                wire.send(sock, {"argv": list(argv), "cwd": cwd, "env": extra})
                got, fds = wire.receive(sock, 3)
            except OSError as e:
                raise AgentsDown("Служба агентів не відповідає.") from e
            if got.get("error"):
                raise OSError(str(got["error"])[:500])
            if len(fds) != 3 or not all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in fds) or not isinstance(got.get("pid"), int):
                raise AgentsDown("Служба агентів відповіла не те.")
            sock.settimeout(None)
            return RemoteProcess(sock, got["pid"], fds, list(argv))
        except BaseException:
            sock.close()
            for fd in fds:
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise

    def run(self, argv: list[str], data: str, timeout: float, cwd: str = "", env: dict | None = None) -> tuple[int, str, str]:
        """(код, stdout, stderr) — як os_process.run_bounded, тільки в службі агентів."""
        p = self.popen(argv, cwd, env)
        try:
            out, err = p.communicate(data, timeout)
        finally:
            p.close()
        return p.returncode, out, err
