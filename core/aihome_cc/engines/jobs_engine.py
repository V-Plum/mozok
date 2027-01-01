"""Двигун завдань: раз на кілька секунд запускає власні завдання, яким час, і зрідка
опитує Планувальник Windows (jobs.py)."""
from __future__ import annotations
import time

from .. import jobs_state
from .base import Engine


class JobsEngine(Engine):
    name = "jobs"

    def __init__(self, facade, log, interval_sec=5):
        super().__init__(facade, log, interval_sec)

    def tick(self) -> dict:
        reg = self.facade.jobs
        reg.reload()
        reg.retry()
        for jid in reg.due(time.time()):
            try:
                reg.start(jid)
            except Exception as e:
                self.log.warning("завдання '%s' не стартувало: %r", jid, e)
        jobs_state.tell(self.facade, self.log)      # стан міг прочитатись лише зараз (AH-311)
        reg.refresh_windows()
        if reg.services is not None:           # AH-177: постійні служби під наглядом ядра
            reg.services.sync(reg.service_defs())
        if getattr(self.facade, "errands", None) is not None and getattr(self.facade, "agents_on", True):      # AH-203: доручення агентам за розкладом
            try:
                self.facade.errands.tick()
                self.facade.errands.digest.tick()
            except Exception as e:      # noqa: BLE001
                self.log.warning("доручення: %r", e)
        jobs = reg.list()
        return {"total": len(jobs), "running": sum(1 for j in jobs if j["running"]),
                "failing": sum(1 for j in jobs if j["state"] == "warn" and j["watch"])}
