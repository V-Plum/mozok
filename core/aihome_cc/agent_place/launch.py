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

from . import pipes, wire

CONNECT = 10.0                       # с на з'єднання й запуск
GRACE = 3.0                          # с, за які служба має зупинити процес, коли її просять
MAX_OUTPUT = 16 * 2 ** 20            # байтів відповіді одного разового запуску


class AgentsDown(OSError):
    """Службу агентів не знайдено або вона не відповіла."""


class RemoteProcess:
    def __init__(self, sock: socket.socket, pid: int, fds: list[int], args: list[str]):
        self.args, self.pid, self.returncode = args, pid, None
        self._sock, self._ended, self._lock = sock, threading.Event(), threading.Lock()
        try:
            self._end, self._killed = pipes.End(), False
        except OSError:                       # відкритих файлів уже забагато: не лишати за собою ще три
            for fd in fds:
                os.close(fd)
            raise
        self.stdin = pipes.Writer(fds[0], self._end, self.kill)
        self.stdout, self.stderr = (pipes.Reader(fd, self._end, self.kill) for fd in fds[1:])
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
        self._end.set()
        self._ended.set()

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if not self._ended.wait(timeout):
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode

    def _shutdown(self, how: int) -> None:
        with self._lock:
            if self.returncode is None:
                try:
                    self._sock.shutdown(how)
                except OSError:
                    pass

    def kill(self) -> None:
        """Попросити службу зупинити процес. Не чекає; не зупинила за GRACE — для ядра процесу однаково більше немає."""
        self._shutdown(socket.SHUT_WR)
        with self._lock:
            first, self._killed = not self._killed and self.returncode is None, True
        if first:
            t = threading.Timer(GRACE, self.abandon)
            t.daemon = True
            t.start()

    terminate = kill

    def abandon(self) -> None:
        """Більше не чекати ні на що: з'єднання розірвано (служба, жива, зупинить процес), канали для нас закінчились."""
        self._shutdown(socket.SHUT_RDWR)
        self._end.set(dropped=True)

    def communicate(self, data: str = "", timeout: float = 60.0) -> tuple[str, str]:
        """Як у Popen, але з межею виводу. Не встиг — процес зупинено, TimeoutExpired."""
        end = time.monotonic() + timeout
        out: list[str] = ["", ""]

        def feed():
            try:
                self.stdin.write(data or "", timeout)
            except OSError:
                pass
            self.stdin.close()

        def read(k: int, f):
            out[k] = f.read(MAX_OUTPUT)
        jobs = [threading.Thread(target=feed, daemon=True)] + [
            threading.Thread(target=read, args=(k, f), daemon=True) for k, f in enumerate((self.stdout, self.stderr))]
        for t in jobs:
            t.start()
        for t in jobs[1:]:
            t.join(max(0.0, end - time.monotonic()))
        self._ended.wait(max(0.0, end - time.monotonic()))
        if not self._ended.is_set() or any(t.is_alive() for t in jobs[1:]):
            self.abandon()
            raise subprocess.TimeoutExpired(self.args, timeout)
        return out[0], out[1]


class AgentLauncher:
    def __init__(self, path: str):
        self.path = path

    def popen(self, argv: list[str], cwd: str = "", env: dict | None = None, timeout: float | None = None) -> RemoteProcess:
        """env — лише додаткові змінні з wire.ENV_ALLOWED: оточення ядра агентові не передається."""
        extra = {str(k): str(v) for k, v in (env or {}).items()}
        if set(extra) - wire.ENV_ALLOWED:
            raise ValueError("Ця змінна оточення не для агентів: " + ", ".join(sorted(set(extra) - wire.ENV_ALLOWED)))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        fds: list[int] = []
        limit = CONNECT if timeout is None else min(CONNECT, timeout)
        until = time.monotonic() + limit
        try:
            sock.settimeout(limit)
            try:
                sock.connect(self.path)
                wire.send(sock, {"argv": list(argv), "cwd": cwd, "env": extra})
                got, fds = wire.receive(sock, 3, until)
            except OSError as e:
                raise AgentsDown("Служба агентів не відповідає.") from e
            if got.get("error"):
                raise OSError(str(got["error"])[:500])
            if len(fds) != 3 or not all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in fds) or not isinstance(got.get("pid"), int):
                raise AgentsDown("Служба агентів відповіла не те.")
            sock.settimeout(None)
            ours, fds = fds, []               # далі за них відповідає процес
            return RemoteProcess(sock, got["pid"], ours, list(argv))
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
            p.abandon()
        return p.returncode, out, err
