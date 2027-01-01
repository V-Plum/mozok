"""Короткий сеанс із `codex app-server`: кілька запитів JSON по stdio без розмови й без витрат ліміту (AH-346).

Довгі розмови веде chat_codex.py, відомості про вхід і моделі — codex_cli.py."""
from __future__ import annotations
import json
import queue
import threading
import time

from . import safe_json
from .codex_cli import CLIENT


class RpcError(Exception):
    """Codex відмовив або не відповів; текст — його власний, показувати людині його можна лише після перевірки на секрети."""


class Session:
    """with Session(spawn, exe) as s: s.call("config/read", {...}). spawn(argv) → процес із stdin/stdout рядками."""

    def __init__(self, spawn, exe: str, wait: float = 60.0):
        self._end = time.monotonic() + wait
        self._p = spawn([exe, "app-server"])
        self._lines: queue.Queue = queue.Queue()
        self._n = 0
        threading.Thread(target=self._read, daemon=True, name="codex-rpc").start()

    def _read(self) -> None:
        try:
            for ln in self._p.stdout:
                self._lines.put(ln)
        finally:
            self._lines.put(None)

    def __enter__(self):
        try:
            self.call("initialize", CLIENT)
            self._p.stdin.write('{"method": "initialized"}\n')
            self._p.stdin.flush()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        try:
            self._p.kill()
        except OSError:
            pass

    def call(self, method: str, params: dict):
        self._n += 1
        try:
            self._p.stdin.write(json.dumps({"method": method, "id": self._n, "params": params}) + "\n")
            self._p.stdin.flush()
        except (OSError, ValueError) as e:
            raise RpcError(f"процес завершився на {method}") from e
        while True:
            try:
                ln = self._lines.get(timeout=max(0.05, self._end - time.monotonic()))
            except queue.Empty:
                raise RpcError(f"немає відповіді на {method}") from None
            if ln is None:
                raise RpcError(f"процес завершився на {method}")
            try:
                o = safe_json.loads(ln)
            except ValueError:
                continue
            if isinstance(o, dict) and o.get("id") == self._n and "method" not in o:
                if "result" in o:
                    return o["result"]
                err = o.get("error")
                raise RpcError(str(err.get("message") if isinstance(err, dict) else err or f"відмова на {method}"))
