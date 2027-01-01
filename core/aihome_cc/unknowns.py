"""Дії з невідомим підсумком — у «Вхідних», доки людина не скаже, що перевірила (AH-270).

Усе «невідомо» ядро пише в журнал рядком з ok=None (actions.py, agent_gateway.py, jobs_state.py, ha_ops.py, backups.py); звідси
ці рядки й беруться. Сам журнал гортають рідко, а тут треба подивитись, що сталося насправді.
"""
from __future__ import annotations
import json
import pathlib
import secrets
import threading

from . import jobs_state, paths

FILE = paths.STATE / "unknown.json"
KEEP = 30
NOT_MINE = ("profile.",)                  # там None означає «скасовано», а не «невідомо»


class Unknowns:
    def __init__(self, log, file: pathlib.Path = FILE):
        self.log, self.file, self._lock = log, file, threading.Lock()
        try:
            rows = json.loads(file.read_text(encoding="utf-8"))
            self._rows = [r for r in rows if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("id", "action", "text")) and isinstance(r.get("ts"), (int, float))]
        except FileNotFoundError:
            self._rows = []
        except (OSError, ValueError, TypeError) as e:
            log.warning("невідомі підсумки: перелік не прочитано (%r), починаю заново", e)
            self._rows = []

    def add(self, rec: dict) -> None:
        """Рядок журналу з ok=None. Збій тут не заважає журналу."""
        action = str(rec.get("action") or "")
        if action.startswith(NOT_MINE):
            return
        with self._lock:
            self._rows = [*self._rows, {"id": secrets.token_hex(6), "ts": rec["ts"], "action": action, "text": str(rec.get("result") or "")[:600]}][-KEEP:]
            self._save()

    def rows(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._rows]

    def done(self, rid: str) -> dict | None:
        """Людина перевірила. Повертає рядок, якого вже немає, або None."""
        with self._lock:
            got = next((r for r in self._rows if r["id"] == rid), None)
            if got is not None:
                self._rows = [r for r in self._rows if r is not got]
                self._save()
            return got

    def _save(self) -> None:
        try:
            jobs_state.write(self.file, json.dumps(self._rows, ensure_ascii=False))
        except OSError as e:
            self.log.warning("невідомі підсумки: перелік не записано: %r", e)
