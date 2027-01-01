"""Виклики агентів у журналі: з якої розмови прийшов запит (AH-308; записано в самому запиті, тож переживає перезапуск
ядра) і що з розпочатого застав збій ядра (AH-270)."""
from __future__ import annotations
import contextlib


def origin_of(approvals, rid: str) -> dict:
    """Позначка для журналу (actions.ORIGIN), під якою виконується вирішений запит."""
    try:
        chat = approvals.get(rid).get("chat")
    except KeyError:
        chat = None                      # такого запиту немає: про це скаже саме рішення
    return {"approval": rid, "chat": chat or None}


def named(facade, rows: list[dict]) -> list[dict]:
    """Запити для вікна з назвою розмови: два однакові запити від двох розмов інакше не відрізнити."""
    reg = getattr(facade, "chats", None)
    find = (getattr(reg, "chats", None) or {}).get        # розмову можуть закрити просто зараз: питаємо раз
    return [dict(r, chat_title=c.meta.get("title") or "") if (c := find(r.get("chat"))) is not None else r for r in rows]


def interrupted(facade, approvals, log) -> None:
    """Дозволені запити, які застав перезапуск ядра, — у журнал, і чесно: «не розпочато» чи «невідомо»."""
    known = list(getattr(getattr(facade, "actions", None), "recovered", ()))
    for r in getattr(approvals, "interrupted", ()):
        if r["tool"] == "action_run" and r["state"] == "unknown" and (r.get("args") or {}).get("id") in known:
            continue                     # сама дія вже сказала те саме: два рядки про одне не потрібні
        try:
            facade.journal.add("ядро", "mcp.interrupted", None if r["state"] == "unknown" else False,
                               f"Запит {r['actor']}: {r['title']} — {r['target']}. {r['result']}")
        except Exception as e:           # noqa: BLE001
            log.warning("схвалення: запис про перерваний запит не потрапив у журнал: %r", e)
    if hasattr(approvals, "interrupted"):
        approvals.interrupted = []


def begun(facade, tool: str, actor: str, title: str, target: str):
    """«Почато» для виклику без картки. Дія з реєстру й завдання ставлять свою позначку самі."""
    mark = getattr(getattr(facade, "actions", None), "begun", None)
    return contextlib.nullcontext() if mark is None or tool in ("action_run", "job_run") else mark("mcp.call", actor, {"title": title, "target": target})
