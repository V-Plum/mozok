"""Базовий клас двигуна: цикл tick → sleep, у executor-потоці, з обробкою збоїв."""
from __future__ import annotations
import asyncio
import time

from ..facade import ServiceFacade


class Engine:
    name = "engine"

    def __init__(self, facade: ServiceFacade, log, interval_sec: int = 900,
                 interval_key: str | None = None):
        self.facade = facade
        self.log = log
        self.interval_sec = int(interval_sec)
        self.interval_key = interval_key   # якщо задано — інтервал перечитується з конфіга ЖИВЦЕМ
        self._consecutive_errors = 0
        self._loop = None
        self._wake = None

    def request_run(self) -> bool:
        """Позачерговий tick (з будь-якого потоку). False — двигун ще не стартував."""
        if self._loop is None or self._wake is None:
            return False
        self._loop.call_soon_threadsafe(self._wake.set)
        return True

    def _interval(self) -> float:
        if self.interval_key:
            v = self.facade.config.get(self.interval_key)
            try:
                return max(1.0, float(v))
            except (TypeError, ValueError):
                pass
        return float(self.interval_sec)

    # Підклас реалізує СИНХРОННИЙ tick() (блокуючий I/O ок — крутимо в executor).
    # Має повернути dict телеметрії (потрапляє у facade.telemetry[name]).
    def tick(self) -> dict:
        raise NotImplementedError

    async def run(self, stop: asyncio.Event) -> None:
        loop = self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self.log.info("двигун '%s' стартував (interval=%sс)", self.name, self.interval_sec)
        while not stop.is_set():
            t0 = time.time()
            try:
                telemetry = await loop.run_in_executor(None, self.tick)
                self._consecutive_errors = 0
                self.facade.update_engine(self.name, {
                    "health": "ok",
                    "last_run": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_error": None,
                    "telemetry": telemetry or {},
                })
            except Exception as e:
                self._consecutive_errors += 1
                self.log.exception("двигун '%s' tick впав: %r", self.name, e)
                self.facade.update_engine(self.name, {
                    "health": "error",
                    "last_run": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_error": repr(e),
                })
            # сон із дрібним кроком, щоб швидко реагувати на stop
            elapsed = time.time() - t0
            remain = max(1.0, self._interval() - elapsed)
            waiters = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(self._wake.wait())]
            _, pending = await asyncio.wait(waiters, timeout=remain,
                                            return_when=asyncio.FIRST_COMPLETED)
            for w in pending:
                w.cancel()
            self._wake.clear()
        self.log.info("двигун '%s' зупинено", self.name)
