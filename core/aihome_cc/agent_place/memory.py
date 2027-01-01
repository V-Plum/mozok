"""Пам'ять агентів, що живуть окремим користувачем (AH-329): ті самі дії, що в agent_memory.AgentMemory, але виконує їх той бік.

Кошик теж там: це зручність для власника, а не захист від агента — стерти його агент може так само, як і саму пам'ять.
"""
from __future__ import annotations
import threading

from ..agent_memory import _FILE, INDEX, MAX_FILE, TYPES, Changed, MemoryError_
from . import shape as s
from .place import CutShort

READ, CHANGE = 25.0, 120.0
ROWS = 2000

PLACE = {"id": s.line(500), "cwd": s.line(1000), "count": s.number}
ITEM = {"file": s.line(200), "title": s.line(300), "description": s.line(2000), "type": s.one_of(*TYPES), "changed": s.number, "size": s.number, "listed": s.flag, "text": s.text(20000)}
GONE = {"id": s.line(40), "file": s.line(200), "title": s.line(300), "at": s.number}
BEFORE = {"at": s.number, "body": s.text(MAX_FILE), "title": s.maybe(s.line(300)), "hook": s.maybe(s.line(2000)), "description": s.line(2000)}
RECORD = {"file": s.line(200), "title": s.line(300), "hook": s.line(2000), "description": s.line(2000), "described": s.flag, "type": s.one_of(*TYPES), "body": s.text(MAX_FILE),
          "sha": s.line(64), "path": s.line(1000), "listed": s.flag}
ALL = {"place": s.maybe(s.line(500)), "skipped": s.number, "moved": s.flag, "long": s.flag}


def _row(v, shape: s.Shape) -> dict:
    got = s.row(v, shape)
    if got is None:
        raise MemoryError_(s.ODD)
    return got


def _files(v, shape: s.Shape) -> list[dict]:
    return [r for r in s.rows(v, shape, ROWS) if _FILE.match(r["file"]) and r["file"].lower() != INDEX.lower()]


def _record(v) -> dict:
    return dict(_row(v, RECORD), previous=s.row(v.get("previous"), BEFORE))


class PlaceMemory:
    def __init__(self, place, cwds):
        self._place, self._cwds, self._lock = place, cwds, threading.Lock()

    def _do(self, act: str, *args, wait: float = READ):
        try:
            got = self._place.once("memory", wait, act=act, cwds=[str(c) for c in self._cwds() if c], args=list(args))
        except CutShort as e:
            raise MemoryError_(str(e) if wait == READ else "Служба агентів не договорила: зміна могла відбутись лише частково. Оновіть сторінку й перевірте запис.") from e
        except OSError as e:
            raise MemoryError_(str(e)) from e
        got = got if isinstance(got, dict) else {}
        if "changed" in got:
            raise Changed(s.known(got["changed"]) or s.ODD)
        if "got" not in got:
            raise MemoryError_(s.known(got.get("refused")) or "Служба агентів не змогла прочитати чи записати пам'ять.")
        return got["got"]

    def _change(self, act: str, *args):
        with self._lock:                     # замок самої AgentMemory — у чужому процесі, щоразу новому: двом одночасним змінам він не завадить
            return self._do(act, *args, wait=CHANGE)

    def describe(self, place: str | None = None) -> dict:
        got = self._do("describe", place)
        return dict(_row(got, ALL), places=s.rows(got.get("places"), PLACE, ROWS), items=_files(got.get("items"), ITEM), removed=_files(got.get("removed"), GONE))

    def read(self, place: str, name: str) -> dict:
        return _record(self._do("read", place, name))

    def save(self, place: str, name: str, sha: str, body: str, description: str | None = None, title: str | None = None, hook: str | None = None) -> dict:
        return _record(self._change("save", place, name, sha, body, description, title, hook))

    def delete(self, place: str, name: str, sha: str) -> dict:
        return _row(self._change("delete", place, name, sha), {"id": s.line(40)})

    def restore(self, kid: str) -> dict:
        return _row(self._change("restore", kid), {"place": s.line(500), "file": s.line(200)})
