"""Колектор очима ядра (AH-182): той самий інтерфейс, що мав двигун усередині ядра, але збирає окремий процес.

Паузу й налаштування ядро записує у файли state\\ (як і раніше) і відразу передає процесу каналом; якщо той саме
не відповідає — прочитає їх на старті. Модуль collector.py тут потрібен лише заради сталих для сторінки «Дані».

Нагляд: процесу немає — запустити (після падінь — з наростаючою затримкою); не відповідає або його цикл завис —
зняти й запустити; працює зі старого коду — попросити завершитись і запустити новий. Процес від попереднього
ядра підхоплюється як є: перезапуск ядра збору не перериває. Зупиняється він лише зі свідомим виходом із Mozok.
"""
from __future__ import annotations
import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time

from .. import OWNER_KEY, collector_proc as proc
from .. import paths
from ..os_process import NO_WINDOW, list_processes
from ..services import BACKOFF, STABLE_SEC, ServiceSupervisor
from .collector_engine import CollectorEngine

POLL = 5
START_GRACE = 40              # с на старт: перший запуск перевіряє файли й читає модель
MISSES = 4                    # стільки опитувань поспіль без відповіді — процес завис
HUNG_SEC = 90                 # цикл процесу стоїть довше — теж
_PID = paths.STATE / "collector_proc.json"
_LOG = paths.LOGS / "jobs" / "collector.log"
_LOG_KEEP = 256 * 1024


def _terminate(pid: int) -> None:
    """Зняти процес — лише якщо це справді колектор: номер міг дістатись іншій програмі."""
    if any(p == pid and "aihome_cc.collector_proc" in cmd for p, cmd in list_processes()):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


class CollectorClient(CollectorEngine):
    def __init__(self, facade, log, call=proc.call, kill=_terminate, now=time.time):
        super().__init__(facade, log)
        self._call, self._kill, self._now = call, kill, now
        self._p: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._spawned = self._retry_at = 0.0
        self._misses = self._fails = self.crashes = self.starts = 0
        self.pid = self.started = None
        self._orphan = 0
        self._spawn_fp = None                        # код, з якого запущено нинішній процес

    # ---- керування (потік HTTP) ----
    def set_pause(self, on: bool, by: str = "") -> None:
        super().set_pause(on, by)
        self._call({"op": "pause", "on": on, "by": by})
        self._publish(self._call({"op": "status"}))

    def apply_settings(self, d: dict, save: bool = True) -> dict:
        now = super().apply_settings(d, save)
        if save and now:
            self._call({"op": "settings", "values": now})
        return now

    def reload_semantics(self) -> int | None:
        r = self._call({"op": "reload"}, 30)
        return (r or {}).get("count")

    def restart(self) -> str:
        """Дія «Перезапустити колектор»: пропущене під час перезапуску дочитається з історії Home Assistant."""
        with self._lock:
            self._stop_child()
            self._retry_at = self._fails = 0
            self._tick()
        return "Колектор перезапускається. Пропущене за цей час він дочитає з історії Home Assistant."

    # ---- нагляд ----
    def _alive(self) -> bool:
        return self._p is not None and self._p.poll() is None

    @staticmethod
    def _env() -> dict:
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        if OWNER_KEY:
            env["MOZOK_OWNER_KEY"] = OWNER_KEY      # процес колектора забирає його з оточення першим же імпортом
        return env

    def _spawn(self) -> None:
        try:
            _LOG.parent.mkdir(parents=True, exist_ok=True)
            if _LOG.exists() and _LOG.stat().st_size > 2 * _LOG_KEEP:
                _LOG.write_bytes(_LOG.read_bytes()[-_LOG_KEEP:])
            with open(_LOG, "ab") as out:
                self._p = subprocess.Popen(ServiceSupervisor._argv({"command": ["python", "-m", "aihome_cc.collector_proc"]}),
                                           cwd=str(paths.CODE), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=out,
                                           stderr=subprocess.STDOUT, env=self._env())
        except OSError as e:
            self._failed(f"не запустився: {e}")
            return
        self.starts += 1
        self._misses, self._spawned = 0, self._now()
        self._spawn_fp = proc.fingerprint()
        self._remember(self._p.pid)
        self.log.info("колектор: процес запущено (pid %s)", self._p.pid)

    def _remember(self, pid: int) -> None:
        self.pid = pid
        try:
            _PID.write_text(json.dumps({"pid": pid}), encoding="utf-8")
        except OSError:
            pass

    def _failed(self, why: str) -> None:
        self._fails += 1
        delay = BACKOFF[min(self._fails, len(BACKOFF)) - 1]
        self._retry_at = self._now() + delay
        self.log.warning("колектор: %s — наступна спроба за %s с", why, delay)
        self.facade.update_engine(self.name, {"health": "error", "last_error": f"процес колектора {why}"})

    def _stop_child(self) -> None:
        """Попросити завершитись (буфер буде записано); не послухав — зняти."""
        pid = self.pid
        asked = self._call({"op": "stop"}, 3)
        deadline = time.time() + 8
        while asked and time.time() < deadline and (self._alive() if self._p else self._call({"op": "status"}, 1)):
            time.sleep(0.2)
        if self._alive():
            self._p.kill()
            self._p.wait(timeout=5)
        elif self._p is None and pid and (not asked or time.time() >= deadline):
            self._kill(pid)
        self._p, self.pid = None, None

    def _publish(self, st: dict | None) -> None:
        if not st or not st.get("ok"):
            return
        self.started = st.get("started")
        e = dict(st.get("engine") or {})
        e["telemetry"] = {**(e.get("telemetry") or {}), "pid": st["pid"], "started": self.started, "crashes": self.crashes}
        self.facade.update_engine(self.name, {"health": e.get("health") or "starting", "last_error": e.get("last_error"), "telemetry": e["telemetry"]})

    def _tick(self) -> None:
        with self._lock:
            now = self._now()
            st = self._call({"op": "status"})
            if st and st.get("ok"):
                self._misses = 0
                if self.pid != st["pid"]:
                    self.log.info("колектор: процес уже працює (pid %s) — підхоплено", st["pid"])
                    if self._p is not None and self._p.pid != st["pid"]:
                        self._p = None
                    self._remember(st["pid"])
                fp = proc.fingerprint()
                if st.get("fp") != fp and self._spawn_fp != fp:      # щойно запущений з цього ж коду — не по колу
                    self.log.info("колектор: код оновлено — перезапускаю процес")
                    self._stop_child()
                    self._spawn()
                elif now - float(st.get("beat") or 0) > HUNG_SEC:
                    self.crashes += 1
                    self.log.warning("колектор: цикл процесу стоїть %d с — перезапускаю", now - st["beat"])
                    self._stop_child()
                    self._spawn()
                else:
                    if self._fails and self.started and now - self.started > STABLE_SEC:
                        self._fails = 0
                    self._publish(st)
                return
            if self._p is not None and not self._alive():
                code, self._p, self.pid = self._p.returncode, None, None
                if code == proc.BUSY:
                    self._busy()
                else:
                    self.crashes += 1
                    self._failed(f"завершився (код {code})")
                return
            if self._alive() or self.pid:
                self._misses += 1
                if self._misses >= MISSES and now - self._spawned > START_GRACE:
                    self.crashes += 1
                    self.log.warning("колектор: процес не відповідає — знімаю")
                    self._stop_child()
                    self._misses = 0
                    self._failed("не відповідав")
                return
            if now >= self._retry_at:
                self._spawn()

    def _busy(self) -> None:
        """Базу веде інший процес, а каналом він не відповів: свій зі старого ядра — зняти, чужий — не чіпати."""
        if self._orphan:
            self._kill(self._orphan)
            self._orphan = 0
            self._retry_at = self._now() + 2
            return
        self._failed("не стартує: базу подій уже веде інший процес поза Mozok")

    async def run(self, stop: asyncio.Event):
        self.module()
        saved = self.saved_settings()
        if saved:
            super().apply_settings(saved, save=False)
        try:                                         # хто працював до нас — на випадок, якщо він завис
            self._orphan = int(json.loads(_PID.read_text(encoding="utf-8"))["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            self._orphan = 0
        while not stop.is_set():
            try:
                await asyncio.to_thread(self._tick)
            except Exception as e:                   # noqa: BLE001 — нагляд не має зупинитись через один збій
                self.log.warning("колектор: нагляд: %r", e)
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL)
            except asyncio.TimeoutError:
                pass
        life = getattr(self.facade, "lifecycle", None)
        if getattr(life, "closing", None) == "restarting":
            self.log.info("колектор: ядро перезапускається — процес збирає далі")
            return
        await asyncio.to_thread(self._call, {"op": "stop"}, 2)
