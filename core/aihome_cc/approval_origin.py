"""З якої розмови прийшов запит на дозвіл (AH-308): це записано в самому запиті, тож переживає перезапуск ядра."""
from __future__ import annotations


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
    chats = getattr(reg, "chats", None) or {}
    return [dict(r, chat_title=chats[r["chat"]].meta.get("title") or "") if r.get("chat") in chats else r for r in rows]
