"""Точки розширення ядра (AH-248): що дім може замінити власним, а саме ядро про це нічого не знає.

Плагін дому (docs/PLUGINS.md, «Рання фаза») може дати:
  watch     — власний вартовий: модуль із функціями, яких двигун чекає від generic_watch;
  quiet     — власне «вікно тиші» (which: self | ha);
  ha        — запасний вхід у Home Assistant: адреса й токен, коли їх не задано в застосунку;
  telegram  — запасні токен бота й чат;
  secrets   — іменовані секрети, на які посилається config.yaml;
  expected  — «ці збої зараз очікувані» (наприклад, дім без електрики);
  helper    — власний наглядач помічника замість вбудованого.

Чого не дали — працює загальне. Помилка в чужій функції не зупиняє ядра: її значення просто немає.
Один екземпляр на процес: входи потрібні модулям, які не мають фасаду.
"""
from __future__ import annotations
import dataclasses
import logging
import pathlib
import threading
from typing import Callable

log = logging.getLogger("aihome_cc.extensions")


@dataclasses.dataclass
class Quiet:
    set: Callable                    # set(which, minutes); виняток — вікно не ввімкнулось
    left: Callable                   # left(which) → скільки секунд іще триває


@dataclasses.dataclass
class Helper:
    name: str
    engine: str                      # ім'я двигуна, що наглядає й віддає телеметрію
    stop: Callable                   # stop() → завершити процес, де б він не працював; підніме наглядач
    pause_file: pathlib.Path         # є файл — помічника не піднімати


class Extensions:
    def __init__(self):
        self._lock = threading.Lock()
        self.clear()

    def clear(self) -> None:
        self.watch: Callable | None = None               # watch() → модуль; сама вирішує, чи перечитати файл
        self.watch_by = ""                               # id плагіна, що дав вартового
        self.quiet: Quiet | None = None
        self.ha_url: str = ""
        self.ha_token: Callable | None = None
        self.telegram: Callable | None = None            # telegram() → (токен, чат)
        self.secrets: dict[str, Callable] = {}
        self.expected: list[Callable] = []               # expected(вартовий) → причина словами або ""
        self.helper: Helper | None = None
        self._wd = None

    # ---- вартовий ----
    def watchdog(self, fresh: bool = False):
        """Модуль вартового: власний або загальний. fresh — дати йому перечитати свій файл (питає двигун раз на прохід)."""
        from . import generic_watch
        if self.watch is None:
            return generic_watch
        with self._lock:
            if self._wd is None or fresh:
                try:
                    self._wd = self.watch() or self._wd
                except Exception as e:               # noqa: BLE001 — лишається попередній, а без нього — загальний
                    log.warning("власний вартовий не завантажився: %r", e)
            return self._wd or generic_watch

    def excuse(self, wd) -> str:
        """Чому нові збої зараз очікувані; "" — не очікувані."""
        for fn in self.expected:
            try:
                why = fn(wd)
            except Exception as e:                   # noqa: BLE001 — не знаємо, отже не вибачаємо
                log.warning("«очікувані збої»: %r", e)
                continue
            if why:
                return str(why)
        return ""

    # ---- входи ----
    @staticmethod
    def _ask(fn, default=None):
        """Без тексту винятку в журналі: у ньому міг би бути секрет."""
        if fn is None:
            return default
        try:
            return fn()
        except Exception as e:                       # noqa: BLE001
            log.warning("запасний вхід із плагіна не прочитано (%s)", type(e).__name__)
            return default

    def token(self) -> str | None:
        return self._ask(self.ha_token) or None

    def telegram_creds(self) -> tuple[str | None, str | None]:
        got = self._ask(self.telegram)
        if not isinstance(got, (tuple, list)) or len(got) != 2 or not all(got):
            return None, None
        return str(got[0]), str(got[1])

    def secret(self, name: str) -> str | None:
        v = self._ask(self.secrets.get(name))
        return str(v) if v else None


ext = Extensions()
