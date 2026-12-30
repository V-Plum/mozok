"""Реєстр дій і журнал (API v1).

Дія має рівень ризику:
  safe      — виконується одразу;
  confirm   — інтерфейс питає підтвердження; агент через MCP отримає запит на схвалення;
  dangerous — підтвердження з назвою цілі.
Фізично небезпечних пристроїв (замки, ворота, клапани, сигналізація) у реєстрі немає й не буде.

Кожен запуск пишеться в журнал (state/journal.jsonl): хто, що, з якими параметрами, результат.
"""
from __future__ import annotations
import dataclasses
import json
import pathlib
import threading
import time

from . import paths
from typing import Callable

RISKS = ("safe", "confirm", "dangerous")
_JOURNAL = paths.STATE / "journal.jsonl"
_JOURNAL_KEEP = 3000


class ActionError(Exception):
    """Дія відмовилась виконуватись; текст показується користувачеві як є."""


@dataclasses.dataclass
class Action:
    id: str
    title: str
    risk: str
    summary: str                    # що станеться — показується у вікні підтвердження
    run: Callable[[dict], str]      # повертає короткий результат; ActionError → відмова
    target: str = ""                # назва цілі (для dangerous — її треба ввести)

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "risk": self.risk,
                "summary": self.summary, "target": self.target}


class Journal:
    def __init__(self, path: pathlib.Path = _JOURNAL):
        self.path = path
        self._lock = threading.Lock()

    def add(self, actor: str, action: str, ok: bool, result: str, params: dict | None = None):
        rec = {"ts": time.time(), "actor": actor, "action": action, "ok": ok,
               "result": result, "params": params or {}}
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def tail(self, limit: int = 100) -> list[dict]:
        with self._lock:
            try:
                lines = self.path.read_text(encoding="utf-8").splitlines()
            except OSError:
                return []
            if len(lines) > _JOURNAL_KEEP * 2:      # не дати файлу рости без меж
                lines = lines[-_JOURNAL_KEEP:]
                self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out[::-1]


class ActionRegistry:
    def __init__(self, journal: Journal, log):
        self.journal = journal
        self.log = log
        self._actions: dict[str, Action] = {}
        self._running: set[str] = set()
        self._lock = threading.Lock()

    def register(self, action: Action):
        if action.risk not in RISKS:
            raise ValueError(f"невідомий рівень ризику: {action.risk}")
        self._actions[action.id] = action

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(a.public(), running=a.id in self._running) for a in self._actions.values()]

    def run(self, action_id: str, actor: str, params: dict | None = None,
            confirmed: bool = False) -> dict:
        """Блокуючий запуск (кличеться з пулу потоків). Повертає запис журналу."""
        action = self._actions.get(action_id)
        if action is None:
            raise KeyError(action_id)
        params = params or {}
        if action.risk != "safe" and not confirmed:
            raise PermissionError("дія потребує підтвердження")
        with self._lock:
            if action_id in self._running:
                raise ActionError("Ця дія вже виконується.")
            self._running.add(action_id)
        try:
            result, ok = action.run(params), True
        except ActionError as e:
            result, ok = str(e), False
        except Exception as e:
            self.log.exception("дія '%s' впала", action_id)
            result, ok = f"Помилка: {e!r}", False
        finally:
            with self._lock:
                self._running.discard(action_id)
        self.log.info("дія %s (%s): %s — %s", action_id, actor, "ok" if ok else "відмова", result)
        return self.journal.add(actor, action_id, ok, result, params)
