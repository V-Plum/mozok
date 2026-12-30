"""Оновлення Home Assistant (AH-158): що встановлено й що доступно — лише читання.

Джерело — сутності `update.*` у HA: ядро, ОС, Supervisor, додатки, інтеграції HACS, прошивки пристроїв.
Примітки до випуску беруться командою WebSocket `update/release_notes`. Встановлення звідси поки немає:
контрольоване оновлення (знімок → вікно тиші → бекап → оновлення → порівняння) — наступний крок.
"""
from __future__ import annotations
import threading
import time

from .home import link

SYSTEM = {"update.home_assistant_core_update": 0, "update.home_assistant_operating_system_update": 1,
          "update.home_assistant_supervisor_update": 2}
F_NOTES, F_BACKUP = 16, 8


class UpdatesError(Exception):
    """Відмова з текстом для людини."""


def fetch_states() -> list[dict]:
    return link.states(max_age=0)


def fetch_notes(entity_id: str) -> str:
    res = link.ws({"type": "update/release_notes", "entity_id": entity_id}, timeout=30)[0]
    if res is None:
        raise UpdatesError("Примітки недоступні.")
    res = res or ""
    if isinstance(res, dict):                    # HA 2026.x: {"release_notes": "...", "messages": [...]}; раніше — рядок
        res = res.get("release_notes") or ""
    return res if isinstance(res, str) else ""


def shape(states: list[dict]) -> list[dict]:
    """Сутності update.* → рядки для сторінки: спершу система, далі те, що має оновлення."""
    out = []
    for s in states:
        eid = s.get("entity_id", "")
        if not eid.startswith("update."):
            continue
        a = s.get("attributes") or {}
        feats = a.get("supported_features") or 0
        name = a.get("title") or (a.get("friendly_name") or eid)
        if not a.get("title"):                       # «Офіс: лампа Firmware» → без службового хвоста
            for tail in (" Firmware", " firmware", " Update", " update"):
                if name.endswith(tail):
                    name = name[: -len(tail)]
        kind = "system" if eid in SYSTEM else "firmware" if a.get("device_class") == "firmware" else "software"
        out.append({"id": eid, "name": name, "kind": kind,
                    "available": s.get("state") == "on", "unavailable": s.get("state") in ("unavailable", "unknown"),
                    "installed": a.get("installed_version"), "latest": a.get("latest_version"),
                    "skipped": a.get("skipped_version"), "auto": bool(a.get("auto_update")),
                    "in_progress": bool(a.get("in_progress")), "percent": a.get("update_percentage"),
                    "url": a.get("release_url") or "", "summary": (a.get("release_summary") or "")[:600],
                    "has_notes": bool(feats & F_NOTES), "backup": bool(feats & F_BACKUP)})
    out.sort(key=lambda x: (SYSTEM.get(x["id"], 9), not x["available"], {"software": 0, "firmware": 1}.get(x["kind"], 0), x["name"].lower()))
    return out


class Updates:
    def __init__(self, log, states=fetch_states, notes=fetch_notes, now=time.time):
        self.log, self._states, self._notes, self._now = log, states, notes, now
        self._lock = threading.Lock()
        self._cache: tuple[float, list[dict]] | None = None
        self._error = ""

    def describe(self, refresh: bool = False) -> dict:
        now = self._now()
        with self._lock:
            if refresh or self._cache is None or now - self._cache[0] > 60:
                try:
                    self._cache, self._error = (now, shape(self._states())), ""
                except Exception as e:           # noqa: BLE001 — HA може перезапускатись; показати останнє відоме
                    self._error = "Home Assistant не відповідає."
                    self.log.warning("оновлення: стани HA не прочитались: %r", e)
            items = self._cache[1] if self._cache else []
            return {"items": items, "available": sum(1 for x in items if x["available"]),
                    "at": self._cache[0] if self._cache else None, "error": self._error}

    def peek(self, max_age: float = 600.0) -> dict | None:
        """Останній відомий перелік без звернення до Home Assistant і без очікування (для знімка стану, AH-229).
        None — переліку немає, він застарий або його саме оновлюють; тоді оновлення запускається у фоні."""
        got = None
        if self._lock.acquire(blocking=False):
            try:
                if self._cache is not None and self._now() - self._cache[0] <= max_age:
                    got = {"items": list(self._cache[1]), "at": self._cache[0], "error": self._error}
            finally:
                self._lock.release()
            if got is None:
                threading.Thread(target=self.describe, daemon=True, name="updates-warm").start()
        return got

    def notes(self, entity_id: str) -> str:
        item = next((x for x in self.describe()["items"] if x["id"] == entity_id), None)
        if item is None:
            raise KeyError(entity_id)
        if not item["has_notes"]:
            return item["summary"]
        try:
            return self._notes(entity_id)[:60_000]
        except UpdatesError:
            raise
        except Exception as e:                   # noqa: BLE001
            self.log.warning("оновлення: примітки %s не прочитались: %r", entity_id, e)
            raise UpdatesError("Не вдалося отримати примітки: Home Assistant не відповів.") from None
