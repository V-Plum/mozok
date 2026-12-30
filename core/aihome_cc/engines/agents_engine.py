"""Двигун агентів: тримає хост терміналів живим і після його нового старту (перезавантаження
комп'ютера) відновлює вкладки власника. Jarvis веде окремий двигун jarvis_supervisor."""
from __future__ import annotations

from .base import Engine


class AgentsEngine(Engine):
    name = "agents"

    def __init__(self, facade, log, interval_sec=30):
        super().__init__(facade, log, interval_sec)

    def tick(self) -> dict:
        reg = self.facade.agents
        restored = reg.restore_after_host_start()
        d = reg.describe()
        return {"host_ok": d["host"]["ok"], "sessions": sum(1 for s in d["sessions"] if s.get("alive")),
                "tabs": sum(1 for s in d["sessions"] if s["kind"] == "tab"), "restored": restored}
