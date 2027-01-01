"""Скасування правок ходу, коли файли належать користувачеві агентів (AH-329).

План складає й виконує той бік (turn_undo.py); ядро показує його власникові, саме рахує відбиток того, що показало, і просить виконати
рівно це. Чого той бік не сказав як слід, того не показуємо: перелік із прогалиною був би неправдою.
"""
from __future__ import annotations
import os

from .. import turn_undo
from .place import CutShort, Place, PlaceError

SHOW, APPLY = 60.0, 300.0
ROWS = 5000


def _path(v) -> str:
    if not isinstance(v, str) or not os.path.isabs(v) or len(v) > 4096 or "\x00" in v:
        raise PlaceError("Служба агентів відповіла не те.")
    return v


def _list(v) -> list:
    if not isinstance(v, list) or len(v) > ROWS:
        raise PlaceError("Служба агентів відповіла не те.")
    return v


def _why(v) -> str:
    return turn_undo.WHY.get(v if isinstance(v, str) else "", turn_undo.WHY["unknown"])


def _item(v) -> dict:
    do = v.get("do") if isinstance(v, dict) else None
    if do not in ("restore", "delete", "none"):
        raise PlaceError("Служба агентів відповіла не те.")
    out = {"path": _path(v.get("path")), "do": do}
    if do == "none":
        out["why"] = _why(v.get("why"))
    elif do == "restore":
        if not isinstance(v.get("copy"), str) or not turn_undo._COPY.match(v["copy"]):
            raise PlaceError("Служба агентів відповіла не те.")
        out.update(copy=v["copy"], gone=v.get("gone") is True)
    return out


def plan(place: Place, chat: str, since: float) -> list[dict]:
    return [_item(x) for x in _list(place.once("undo_plan", SHOW, chat=chat, since=since))]


def apply(place: Place, chat: str, since: float, confirm: str) -> dict:
    """CutShort — невідомо, що саме встигло статись (служба зникла посеред роботи чи відповіла нерозбірливо)."""
    got = place.once("undo_apply", APPLY, chat=chat, since=since, confirm=confirm)
    if isinstance(got, dict) and got.get("drift") is True:
        raise turn_undo.Drift()
    try:
        return _done(got if isinstance(got, dict) else {})
    except PlaceError as e:
        raise CutShort(str(e)) from e


def _done(got: dict) -> dict:
    return {"restored": [_path(x) for x in _list(got.get("restored"))], "deleted": [_path(x) for x in _list(got.get("deleted"))],
            "skipped": [{"path": _path(x.get("path")), "why": _why(x.get("why"))} for x in _list(got.get("skipped")) if isinstance(x, dict)],
            "kept": _path(got["kept"]) if got.get("kept") is not None else None}
