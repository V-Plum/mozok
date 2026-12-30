"""Шина алертів — pub/sub між двигунами й адаптерами (нотифікатори, MQTT, лог).

Двигуни публікують Alert; підписники (напр. MQTT-адаптер, майбутній Telegram-
нотифікатор) реагують. Публікація може йти з executor-потоків двигунів, тому
все під локом; підписники мають бути короткими й не кидати винятків назовні.
"""
from __future__ import annotations
import dataclasses
import threading
import time
from typing import Callable

NEW = "new"
RESOLVED = "resolved"


@dataclasses.dataclass
class Alert:
    key: str                 # стабільний ідентифікатор проблеми (для дедуплікації)
    message: str
    severity: str = "warning"   # info | warning | critical
    kind: str = NEW             # new | resolved
    source: str = "core"        # двигун-джерело
    ts: float = dataclasses.field(default_factory=time.time)


class AlertBus:
    def __init__(self, log=None):
        self._subs: list[Callable[[Alert], None]] = []
        self._lock = threading.Lock()
        self._log = log

    def subscribe(self, cb: Callable[[Alert], None]) -> None:
        with self._lock:
            self._subs.append(cb)

    def publish(self, alert: Alert) -> None:
        with self._lock:
            subs = list(self._subs)
        for cb in subs:
            try:
                cb(alert)
            except Exception as e:  # підписник не має валити публікатора
                if self._log:
                    self._log.warning("alert subscriber помилка: %r", e)
