"""Реєстр перевірок вартового (API v1).

Перевірка — це запис: сталий id, назва, група на огляді, префікси ключів проблем, які вона
може повернути, і текст «усе гаразд». Двигун вартового обходить реєстр, а не зашитий перелік:

  • кожна перевірка виконується окремо — збій однієї не валить решту (її стан стає «невідомо»,
    а вже відомі її проблеми лишаються, поки вона не відпрацює знову);
  • перевірку можна поставити на паузу (state/checks.json) — тоді вона не виконується, її
    проблеми знімаються без сповіщення «Відновлено»;
  • результат кожної (стан, проблеми, час, тривалість, помилка) іде в телеметрію двигуна
    й звідти — в інтерфейс та агентам.

Дім без власного вартового отримує загальні перевірки (generic_watch.py); решту додають плагіни (plugins.py).
"""
from __future__ import annotations
import dataclasses
import json
import pathlib
import threading

from . import paths
from typing import Callable

_STATE = paths.STATE / "checks.json"

GROUPS = {          # id → назва на огляді (порядок = порядок карток)
    "ha": "Home Assistant",
    "cameras": "Камери й Frigate",
    "power": "Живлення",
    "network": "Мережа",
    "radio": "Zigbee, Thread і MQTT",
    "pc": "Цей комп'ютер",
    "backups": "Бекапи",
    "own": "Власні перевірки",      # шар адаптації (AH-197)
}


@dataclasses.dataclass
class Check:
    id: str
    title: str                      # що перевіряється
    group: str
    prefixes: tuple                 # префікси ключів проблем цієї перевірки
    ok_text: str                    # рядок, коли проблем немає
    run: Callable                   # run(wd, memory: dict, authoritative: bool) -> [(key, msg)] | None
    summary: str = ""               # пояснення для людини й агента
    rows: Callable | None = None    # живі рядки огляду [{id, state, title, detail}] замість одного «усе гаразд»
    retired: Callable | None = None    # retired(key) після run() → за цією проблемою більше не стежать: зняти тихо

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "group": self.group, "summary": self.summary}


class CheckRegistry:
    def __init__(self, path: pathlib.Path = _STATE):
        self._path = path
        self._checks: dict[str, Check] = {}
        self._lock = threading.Lock()
        try:
            self._paused = set(json.loads(path.read_text(encoding="utf-8")).get("paused", []))
        except Exception:
            self._paused = set()

    def register(self, check: Check) -> None:
        if check.group not in GROUPS:
            raise ValueError(f"невідома група: {check.group}")
        self._checks[check.id] = check

    def all(self) -> list[Check]:
        return list(self._checks.values())

    def get(self, check_id: str) -> Check:
        return self._checks[check_id]

    def enabled(self, check_id: str) -> bool:
        return check_id not in self._paused

    def set_enabled(self, check_id: str, on: bool) -> None:
        if check_id not in self._checks:
            raise KeyError(check_id)
        with self._lock:
            (self._paused.discard if on else self._paused.add)(check_id)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps({"paused": sorted(self._paused)}), encoding="utf-8")

    def owner(self, key: str) -> str | None:
        """Якій перевірці належить ключ проблеми (за префіксом)."""
        for c in self._checks.values():
            if key.startswith(c.prefixes):
                return c.id
        return None
