"""Двигун «jarvis_supervisor» — нагляд за Jarvis Mk2 у ядрі.

Tick-двигун (5хв). Реюзує наявний `jarvis_mark2_supervisor.main()` БЕЗ дублювання:
lock (захист від подвійного нагляду, як mutex колектора) + перевірка живої
`--channels`-сесії + heartbeat/зомбі-детекція (STALE_SEC=6год) + спавн у ЗГОРНУТІЙ
консолі з реальним PTY (CREATE_NEW_CONSOLE + SW_SHOWMINNOACTIVE) за потреби.

ВАЖЛИВО: спавнена Jarvis-сесія — ОКРЕМИЙ detached-процес → переживає рестарт ядра
(на cutover наявну сесію старого таска ядро просто підхоплює, без респавну).
CC-задача мусить бути Interactive (десктоп для PTY) — так і налаштовано.

Cutover: `engines.jarvis_supervisor.enabled:true` + вимкнути стару задачу
«AIHome Jarvis Mark2 Supervisor» (елевовано). Аварійна пауза Mk2 — файл
`watchdog\\jarvis_m2.KILL` (main() поважає). Телеметрія: живість сесії + вік heartbeat.
"""
from __future__ import annotations
import importlib
import os
import sys
import threading
import time

from .. import paths
from .base import Engine

_WATCHDOG_DIR = str(paths.house("watchdog"))


RECHECK_SEC = 30     # після спроби підняти сесію — позачергова перевірка, чи вона з'явилась


class JarvisSupervisorEngine(Engine):
    name = "jarvis_supervisor"

    def __init__(self, facade, log, interval_sec=300, interval_key=None):
        super().__init__(facade, log, interval_sec, interval_key=interval_key)
        self._js = None
        self._js_mtime = None
        self._launching = False

    def _load(self):
        """Імпортувати наглядач; ПЕРЕЧИТАТИ, якщо файл змінився з часу імпорту.

        Урок 15.09.2026: ядро працювало з 13.09 і тримало в пам'яті стару версію
        `launch()` (без `--settings` → плагін Telegram не вмикався → Jarvis глухий),
        хоча файл виправили 14.09. Без reload будь-яке лікування наглядача
        набирає сили лише після рестарту ядра — і про це легко забути.
        """
        if _WATCHDOG_DIR not in sys.path:
            sys.path.insert(0, _WATCHDOG_DIR)
        path = os.path.join(_WATCHDOG_DIR, "jarvis_mark2_supervisor.py")
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = None
        if self._js is None:
            self._js = importlib.import_module("jarvis_mark2_supervisor")
            self._js_mtime = mtime
        elif mtime is not None and mtime != self._js_mtime:
            self.log.info("jarvis_supervisor: файл наглядача змінився — перечитую модуль")
            self._js = importlib.reload(self._js)
            self._js_mtime = mtime
        # Jarvis у хості терміналів, без вікна консолі (AH-157). Ставиться щоразу: після reload
        # модуль наглядача чистий. Не вийде в хості — наглядач сам піде запасним шляхом (консоль).
        agents = getattr(self.facade, "agents", None)
        in_host = agents is not None and self.facade.config.get("agents.jarvis_in_host", False)
        self._js.LAUNCHER = agents.launch_jarvis if in_host else None
        return self._js

    def tick(self) -> dict:
        js = self._load()
        js.main()   # lock + перевірка сесії + heartbeat/зомбі + спавн за потреби
        pids = js.session_pids()
        age = js.hb_age()
        paused = bool(getattr(js, "KILL", None) and js.KILL.exists())
        # Сесії немає, і її щойно піднімали: процес з'являється за секунди, тож це «запускається», а не збій.
        # Позачергова перевірка за пів хвилини скаже правду; двічі поспіль «запускається» не буває.
        launching = not pids and not paused and not self._launching
        self._launching = launching
        if launching:
            t = threading.Timer(RECHECK_SEC, self.request_run)
            t.daemon = True
            t.start()
        return {
            "jarvis_alive": bool(pids),
            "launching": launching,
            "paused": paused,
            "pids": pids,
            "heartbeat_age_min": round(age / 60, 1) if age is not None else None,
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
