"""Дії з невідомим підсумком — у «Вхідних», доки людина не скаже, що перевірила (AH-270).

Усе «невідомо» ядро пише в журнал рядком з ok=None (actions.py, agent_gateway.py, jobs_state.py, ha_ops.py, backups.py); звідси
ці рядки й беруться. Сам журнал гортають рідко, а тут треба подивитись, що сталося насправді.
"""
from __future__ import annotations
import json
import pathlib
import secrets
import threading
import time

from . import jobs_state, paths

FILE = paths.STATE / "unknown.json"
KEEP = 200
NOT_MINE = ("profile.",)                  # там None означає «скасовано», а не «невідомо»


class Unknowns:
    def __init__(self, log, file: pathlib.Path = FILE):
        self.log, self.file, self._lock = log, file, threading.Lock()
        self._rows: list[dict] = []
        self._blind = True                # файл є, але зайнятий: що в ньому, не знаємо, тож і не затираємо
        for pause in (0, 0.05, 0.2):
            time.sleep(pause)
            if self._load():
                break

    def _load(self) -> bool:
        """Прочитати перелік; те, що додалось, доки файл був зайнятий, — слідом."""
        try:
            rows = json.loads(self.file.read_text(encoding="utf-8"))
            rows = [r for r in rows if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("id", "action", "text")) and isinstance(r.get("ts"), (int, float))]
        except FileNotFoundError:
            rows = []
        except OSError as e:
            self.log.warning("невідомі підсумки: перелік зайнятий: %r", e)
            return False
        except (ValueError, TypeError) as e:
            self.log.warning("невідомі підсумки: перелік зіпсовано (%r), починаю заново", e)
            rows = []
        new, self._rows, self._blind = self._rows, [*rows, *self._rows], False
        if new:
            self._save()
        return True

    def add(self, rec: dict) -> None:
        """Рядок журналу з ok=None. Збій тут не заважає журналу."""
        action = str(rec.get("action") or "")
        if action.startswith(NOT_MINE):
            return
        with self._lock:
            if len(self._rows) >= KEEP:
                self.log.warning("невідомі підсумки: перелік повний, найдавніший рядок лишився тільки в журналі")
            self._rows = [*self._rows, {"id": secrets.token_hex(6), "ts": rec["ts"], "action": action, "text": str(rec.get("result") or "")[:600]}][-KEEP:]
            self._save()

    def rows(self) -> list[dict]:
        with self._lock:
            if self._blind:
                self._load()
            return [dict(r) for r in self._rows]

    def done(self, rid: str) -> dict | None:
        """Людина перевірила. Повертає рядок, якого вже немає, або None."""
        with self._lock:
            if self._blind:
                self._load()
            got = next((r for r in self._rows if r["id"] == rid), None)
            if got is not None:
                self._rows = [r for r in self._rows if r is not got]
                self._save()
            return got

    def _save(self) -> None:
        if self._blind and not self._load():
            return
        try:
            jobs_state.write(self.file, json.dumps(self._rows, ensure_ascii=False))
        except OSError as e:
            self.log.warning("невідомі підсумки: перелік не записано: %r", e)
